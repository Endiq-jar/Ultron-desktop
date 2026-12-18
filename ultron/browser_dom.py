"""Ephemeral, read-only browser DOM inspection for public pages.

No profile, cookies, saved passwords, uploads, form submission, or arbitrary JavaScript
is supplied by ULTRON. Navigation is limited to public HTTP(S), image/media/font loads
are blocked, and following a discovered link is a separate user-approved operation.
"""
from __future__ import annotations

import asyncio
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin

from .exceptions import ActionSecurityError
from .file_io import _validate_public_http_url
from .logger import redact_secrets

MAX_DOM_TEXT_CHARS = 8_000


@dataclass(frozen=True)
class BrowserPage:
    url: str
    title: str
    text: str


def _browser_executable() -> str | None:
    candidates = ("msedge.exe", "chrome.exe", "msedge", "google-chrome", "chromium", "chromium-browser")
    for candidate in candidates:
        resolved = shutil.which(candidate)
        if resolved:
            return resolved
    roots = [os.environ.get(name, "") for name in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
    suffixes = (
        Path("Microsoft/Edge/Application/msedge.exe"),
        Path("Google/Chrome/Application/chrome.exe"),
    )
    for root in roots:
        if not root:
            continue
        for suffix in suffixes:
            executable = Path(root) / suffix
            if executable.is_file():
                return str(executable)
    return None


class BrowserDOMReader:
    """Launch a clean browser context per call and return bounded rendered body text."""

    def __init__(self, *, timeout_ms: int = 15_000) -> None:
        self.timeout_ms = max(3_000, min(int(timeout_ms), 20_000))

    def read(self, url: str, *, follow_link_text: str = "", disclosure_text: str = "") -> BrowserPage:
        target = str(url or "").strip()
        _validate_public_http_url(target)
        link = " ".join(str(follow_link_text or "").split())[:160]
        disclosure = " ".join(str(disclosure_text or "").split())[:160]
        if not target or (follow_link_text and not link) or (disclosure_text and not disclosure):
            raise ValueError("A valid public URL and a short link/disclosure label are required.")
        if link and disclosure:
            raise ValueError("Choose one browser operation per request.")
        try:
            return asyncio.run(self._read_async(target, link, disclosure))
        except RuntimeError as exc:
            if "asyncio.run() cannot be called" in str(exc):
                raise RuntimeError("Browser DOM reading needs a synchronous worker thread.") from exc
            raise

    async def _read_async(self, url: str, follow_link_text: str, disclosure_text: str) -> BrowserPage:
        try:
            from playwright.async_api import Error as PlaywrightError
            from playwright.async_api import TimeoutError as PlaywrightTimeoutError
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise RuntimeError("Install the optional Playwright package and a local Chrome/Edge/Chromium browser to use DOM reading.") from exc
        executable = _browser_executable()
        if not executable:
            raise RuntimeError("No installed Chrome, Edge, or Chromium browser was found; ULTRON will not download one automatically.")
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(
                headless=True,
                executable_path=executable,
                args=["--disable-extensions", "--no-first-run", "--disable-background-networking"],
            )
            try:
                context = await browser.new_context(
                    accept_downloads=False,
                    service_workers="block",
                    java_script_enabled=True,
                    ignore_https_errors=False,
                )
                await context.route("**/*", self._route_guard)
                page = await context.new_page()
                page.set_default_navigation_timeout(self.timeout_ms)
                page.set_default_timeout(self.timeout_ms)
                await page.goto(url, wait_until="domcontentloaded")
                if follow_link_text:
                    anchor = page.get_by_role("link", name=follow_link_text, exact=False).first
                    href = await anchor.get_attribute("href")
                    if not href:
                        raise ValueError("No matching public link with a destination was found.")
                    destination = urljoin(page.url, href)
                    _validate_public_http_url(destination)
                    await page.goto(destination, wait_until="domcontentloaded")
                elif disclosure_text:
                    disclosure = page.locator("summary").filter(has_text=disclosure_text).first
                    details = await disclosure.evaluate(
                        "el => ({insideDetails: !!el.closest('details'), insideForm: !!el.closest('form')})"
                    )
                    if not details.get("insideDetails") or details.get("insideForm"):
                        raise ValueError("Only native, non-form <details>/<summary> disclosures can be toggled.")
                    await disclosure.click()
                title = (await page.title())[:300]
                try:
                    body = await page.locator("body").inner_text(timeout=self.timeout_ms)
                except (TimeoutError, PlaywrightError, PlaywrightTimeoutError):
                    body = ""
                return BrowserPage(page.url, redact_secrets(title), redact_secrets(body)[:MAX_DOM_TEXT_CHARS])
            finally:
                await browser.close()

    @staticmethod
    async def _route_guard(route) -> None:
        request = route.request
        if request.resource_type in {"image", "media", "font"}:
            await route.abort()
            return
        try:
            _validate_public_http_url(request.url)
        except (ActionSecurityError, ValueError):
            await route.abort()
            return
        await route.continue_()
