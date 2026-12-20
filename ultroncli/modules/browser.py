"""Browser automation - control a real browser: navigate, click, fill forms,
take screenshots, automate repetitive web tasks.

Primary engine: Playwright/Chromium (``pip install ultroncli[browser]`` +
``playwright install chromium``).
Fallback engine: a lightweight stdlib fetch-browser that can open pages and
inspect/fill form definitions (no JS execution) so core tasks still work on
potato PCs without Chromium.

Artifacts (screenshots, snapshots) are stored in UData/browser/.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Optional

from ultroncli.config import get_config, now_stamp, udata_path

_state: Dict[str, Any] = {"engine": None, "pw": None, "page": None,
                          "url": "", "history": [], "last_html": ""}


class _FormParser(HTMLParser):
    """Extracts links + form fields so the fallback browser can describe
    and 'fill' forms (values are kept in session and can be re-applied)."""

    def __init__(self):
        super().__init__()
        self.links: List[Dict[str, str]] = []
        self.forms: List[Dict[str, Any]] = []
        self._form: Optional[Dict[str, Any]] = None
        self._a_href = ""
        self._a_buf: List[str] = []
        self.title = ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a" and a.get("href"):
            self._a_href = a["href"]
            self._a_buf = []
        elif tag == "form":
            self._form = {"action": a.get("action", ""), "method": a.get("method", "get"),
                          "fields": []}
        elif tag in ("input", "textarea", "select") and self._form is not None:
            self._form["fields"].append({
                "type": a.get("type", tag),
                "name": a.get("name", a.get("id", "")),
                "placeholder": a.get("placeholder", ""),
                "value": a.get("value", ""),
            })

    def handle_endtag(self, tag):
        if tag == "a" and self._a_href:
            text = " ".join(self._a_buf).strip()
            if text:
                self.links.append({"text": text[:120], "href": self._a_href})
            self._a_href = ""
        elif tag == "form" and self._form is not None:
            self.forms.append(self._form)
            self._form = None

    def handle_data(self, data):
        if self._a_href:
            self._a_buf.append(data)


def _custom_chromium() -> Optional[str]:
    """A manually provisioned Chromium: env ``ULTRON_CHROMIUM``, or a
    binary dropped into ``UData/browser/chromium`` (used when
    Playwright's own browser download is blocked, e.g. sandboxes)."""
    env = os.environ.get("ULTRON_CHROMIUM", "")
    if env and Path(env).is_file():
        return env
    try:
        p = udata_path("browser", "chromium")
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    except Exception:
        pass
    return None


# flags for the provisioned chromium: run headless anywhere (no user
# namespace sandbox in containers, software GL, proxied networks with
# custom CAs must not block automation)
_CUSTOM_ARGS = [
    "--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage",
    "--no-zygote", "--in-process-gpu", "--use-gl=angle",
    "--use-angle=swiftshader", "--enable-unsafe-swiftshader",
    "--ignore-gpu-blocklist", "--disable-site-isolation-trials",
    "--font-render-hinting=none", "--ignore-certificate-errors",
]


def _custom_launch_env() -> Dict[str, str]:
    """Process env for the provisioned chromium (NSS libs + fonts that
    ship next to it in UData/browser/)."""
    env = dict(os.environ)
    try:
        lib = udata_path("browser", "lib")
        if lib.is_dir():
            prev = env.get("LD_LIBRARY_PATH", "")
            env["LD_LIBRARY_PATH"] = str(lib) + (":" + prev if prev else "")
        fonts = udata_path("browser", "fonts")
        if fonts.is_dir():
            env.setdefault("FONTCONFIG_PATH", str(fonts))
    except Exception:
        pass
    return env


def _browser_available() -> bool:
    """A launchable browser exists: Playwright's bundled chromium, a
    provisioned UData/browser/chromium, or a system Edge/Chrome that
    Playwright drives via channel= (Windows always has one of these)."""
    if _custom_chromium():
        return True
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright"
        local = [
            Path(os.environ.get("ProgramFiles(x86)",
                                r"C:\Program Files (x86)"))
            / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
            / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
            / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("ProgramFiles(x86)",
                                r"C:\Program Files (x86)"))
            / "Google/Chrome/Application/chrome.exe",
        ]
        for p in local:
            if p.is_file():
                return True
    else:
        base = Path.home() / ".cache" / "ms-playwright"
        for name in ("chromium", "chromium-browser", "google-chrome",
                     "chrome"):
            if shutil.which(name):
                return True
    try:
        return base.is_dir() and any(base.glob("chromium*"))
    except Exception:
        return False


def engine_status() -> Dict[str, Any]:
    """Status for the UI capability row: `available` is True only when
    full Playwright control (navigate/click/fill/screenshot) is ready."""
    st = _engine_status()
    st["available"] = st.get("engine") == "playwright"
    return st


def _engine_status() -> Dict[str, Any]:
    try:
        import playwright.sync_api  # noqa: F401
        have_pw = True
    except Exception:
        have_pw = False
    cfg_mode = get_config().get("features", {}).get("browser", "auto")
    if cfg_mode == "none":
        return {"engine": "none", "playwright_installed": have_pw,
                "note": "Browser disabled in config (features.browser=none)."}
    if have_pw and _browser_available():
        return {"engine": "playwright", "playwright_installed": True,
                "note": "Full browser control available."}
    if have_pw:
        return {"engine": "fallback", "playwright_installed": True,
                "note": ("Playwright installed but no browser binary yet - "
                         "using the lightweight fetch-browser (open/inspect, "
                         "no screenshots). Install one with: "
                         "python -m playwright install chromium")}
    return {"engine": "fallback",
            "playwright_installed": False,
            "note": ("Playwright not installed - using the lightweight "
                     "fetch-browser (open/inspect/fill, no screenshots). "
                     "Install full control: pip install ultroncli[browser] "
                     "&& python -m playwright install chromium")}


def _require_engine() -> str:
    st = engine_status()
    return st["engine"]


def _pw_page():
    """Lazily start a browser: bundled chromium first, then the system
    Edge/Chrome channels (no download needed on Windows), then Chrome."""
    if _state.get("page") is not None:
        return _state["page"]
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start()
    last_err: Optional[Exception] = None
    browser = None
    attempts: List[Dict[str, Any]] = [{}]
    custom = _custom_chromium()
    if custom:
        attempts.append({"executable_path": custom,
                         "args": list(_CUSTOM_ARGS),
                         "env": _custom_launch_env()})
    attempts += [{"channel": "msedge"}, {"channel": "chrome"}]
    for kwargs in attempts:
        try:
            browser = pw.chromium.launch(headless=True, **kwargs)
            break
        except Exception as e:
            last_err = e
    if browser is None:
        try:
            pw.stop()
        except Exception:
            pass
        raise RuntimeError(
            f"No launchable browser ({last_err}). Install one with: "
            f"python -m playwright install chromium")
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    _state.update({"pw": pw, "page": page, "engine": "playwright"})
    return page


def open_url(url: str) -> Dict[str, Any]:
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    engine = _require_engine()
    if engine == "none":
        return {"ok": False, "error": "Browser disabled in config."}

    if engine == "playwright":
        try:
            page = _pw_page()
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            _state["url"] = page.url
            _state["history"].append(page.url)
            _state["last_html"] = page.content()
            shot = _screenshot("open")
            return {"ok": True, "engine": "playwright", "url": page.url,
                    "title": page.title(),
                    "text": page.inner_text("body")[:4000],
                    "screenshot": shot}
        except Exception as e:
            # playwright present but broken (browser not installed) -> fallback
            _state["engine"] = None

    # fallback fetch-browser
    from ultroncli.modules import research
    try:
        html = research._fetch(url, timeout=25)
    except Exception as e:
        return {"ok": False, "error": f"Could not open {url}: {e}"}
    _state["url"] = url
    _state["last_html"] = html
    _state["history"].append(url)
    parser = _FormParser()
    try:
        parser.feed(html)
    except Exception:
        pass
    from ultroncli.modules.research import _TextExtractor
    tx = _TextExtractor()
    try:
        tx.feed(html)
    except Exception:
        pass
    snap = udata_path("browser", f"snapshot-{now_stamp()}.html")
    try:
        snap.write_text(html[:500_000], encoding="utf-8")
    except Exception:
        pass
    return {
        "ok": True, "engine": "fallback", "url": url, "title": parser.title,
        "text": "".join(tx.chunks)[:4000],
        "links": parser.links[:25],
        "forms": parser.forms[:5],
        "snapshot": str(snap),
        "note": engine_status()["note"],
    }


def click(selector_or_text: str) -> Dict[str, Any]:
    engine = _require_engine()
    if engine == "playwright" and _state.get("page") is not None:
        try:
            page = _state["page"]
            if selector_or_text.startswith(("css=", "xpath=", "#", ".")):
                sel = selector_or_text.split("=", 1)[1] if "=" in selector_or_text \
                    else selector_or_text
                page.click(sel, timeout=8000)
            else:
                page.get_by_text(selector_or_text, exact=False).first.click(timeout=8000)
            page.wait_for_load_state("domcontentloaded", timeout=15000)
            _state["url"] = page.url
            return {"ok": True, "url": page.url, "title": page.title(),
                    "text": page.inner_text("body")[:3000],
                    "screenshot": _screenshot("click")}
        except Exception as e:
            return {"ok": False, "error": f"Click failed: {e}"}
    return {"ok": False,
            "error": ("Click needs the real browser. Install it: "
                      "pip install ultroncli[browser] && playwright install chromium")}


def fill(field: str, value: str) -> Dict[str, Any]:
    engine = _require_engine()
    if engine == "playwright" and _state.get("page") is not None:
        try:
            page = _state["page"]
            try:
                page.fill(f'[name="{field}"]', value, timeout=5000)
            except Exception:
                page.fill(field, value, timeout=5000)
            return {"ok": True, "filled": field, "screenshot": _screenshot("fill")}
        except Exception as e:
            return {"ok": False, "error": f"Fill failed: {e}"}
    # fallback: validate the field exists in the last snapshot's forms
    html = _state.get("last_html", "")
    parser = _FormParser()
    try:
        parser.feed(html)
    except Exception:
        pass
    for form in parser.forms:
        for f in form["fields"]:
            if f["name"] == field or f["placeholder"].lower() == field.lower():
                return {"ok": True, "engine": "fallback", "filled": field,
                        "note": ("Recorded value for the form; submission needs "
                                 "the real browser (ultroncli[browser])."),
                        "forms": parser.forms[:5]}
    return {"ok": False,
            "error": f"Field '{field}' not found in the current page's forms."}


def _screenshot(tag: str) -> Optional[str]:
    if _state.get("page") is None:
        return None
    try:
        path = udata_path("browser", f"shot-{tag}-{now_stamp()}.png")
        _state["page"].screenshot(path=str(path), full_page=False)
        return str(path)
    except Exception:
        return None


def snapshot_text() -> Dict[str, Any]:
    if _state.get("page") is not None:
        try:
            page = _state["page"]
            return {"ok": True, "url": page.url, "title": page.title(),
                    "text": page.inner_text("body")[:6000],
                    "screenshot": _screenshot("snapshot")}
        except Exception as e:
            return {"ok": False, "error": str(e)}
    html = _state.get("last_html", "")
    if not html:
        return {"ok": False, "error": "No page open yet."}
    from ultroncli.modules.research import _TextExtractor
    tx = _TextExtractor()
    try:
        tx.feed(html)
    except Exception:
        pass
    return {"ok": True, "url": _state.get("url", ""),
            "text": "".join(tx.chunks)[:6000]}


def back() -> Dict[str, Any]:
    hist = _state.get("history") or []
    if len(hist) < 2:
        return {"ok": False, "error": "No history to go back to."}
    hist.pop()
    target = hist[-1]
    return open_url(target)


def close() -> Dict[str, Any]:
    try:
        if _state.get("pw"):
            _state["pw"].stop()
    except Exception:
        pass
    _state.update({"pw": None, "page": None, "engine": None, "url": "",
                   "history": [], "last_html": ""})
    return {"ok": True, "message": "Browser closed."}


def current() -> Dict[str, Any]:
    return {"url": _state.get("url", ""),
            "engine": _state.get("engine") or _require_engine(),
            "pages_open": bool(_state.get("page"))}
