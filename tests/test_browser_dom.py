from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

import ultron.browser_dom as browser_dom
from ultron.browser_dom import BrowserDOMReader
from ultron.exceptions import ActionSecurityError


def test_browser_dom_refuses_local_urls_before_launching_browser() -> None:
    with pytest.raises(ActionSecurityError):
        BrowserDOMReader().read("http://127.0.0.1/admin")


def test_browser_route_aborts_local_resources_and_nonessential_media(monkeypatch) -> None:
    async def exercise(url: str, resource_type: str) -> tuple[bool, bool]:
        route = SimpleNamespace(
            request=SimpleNamespace(url=url, resource_type=resource_type),
            aborted=False,
            continued=False,
        )

        async def abort():
            route.aborted = True

        async def continue_():
            route.continued = True

        route.abort = abort
        route.continue_ = continue_
        await BrowserDOMReader._route_guard(route)
        return route.aborted, route.continued

    assert asyncio.run(exercise("http://127.0.0.1/secret", "document")) == (True, False)
    monkeypatch.setattr(browser_dom, "_validate_public_http_url", lambda _url: None)
    assert asyncio.run(exercise("https://example.org/image.png", "image")) == (True, False)
    assert asyncio.run(exercise("https://example.org/page", "document")) == (False, True)
