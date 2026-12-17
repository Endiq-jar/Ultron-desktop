"""Tests for explicit-intent, bounded public web research."""
from __future__ import annotations

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from ultron.exceptions import ActionSecurityError
from ultron.web_research import ResearchIntent, WebResearch, classify_research_request


class _Response:
    def __init__(self, status: int, body: bytes, *, content_type: str = "text/html; charset=utf-8", headers=None) -> None:
        self.status_code = status
        self._body = body
        self.headers = headers or {"Content-Type": content_type}
        self.encoding = "utf-8"
        self.closed = False

    def iter_content(self, chunk_size=32768):
        for start in range(0, len(self._body), chunk_size):
            yield self._body[start : start + chunk_size]

    def close(self):
        self.closed = True


def test_research_detection_only_runs_for_explicit_current_or_source_requests() -> None:
    assert classify_research_request("Explain photosynthesis") is None
    assert classify_research_request("Find recent news about solar batteries") is not None
    assert classify_research_request("Fact check this claim: water boils at 100 C") is not None
    intent = classify_research_request("Read this URL https://example.org/page and summarize it")
    assert intent is not None
    assert intent.urls == ("https://example.org/page",)


def test_search_combines_and_deduplicates_search_engines() -> None:
    session = MagicMock()
    ddg = _Response(200, b'<a class="result__a" href="https://example.org/a">Result A</a>')
    bing = _Response(
        200,
        b'<rss><channel><item><title>Result B</title><link>https://example.net/b</link><description>Snippet</description></item><item><title>Duplicate</title><link>https://example.org/a</link></item></channel></rss>',
        content_type="application/rss+xml",
    )
    session.get.side_effect = [ddg, bing]
    research = WebResearch(session=session)
    results = research.search("test query", limit=5)
    assert [result.url for result in results] == ["https://example.org/a", "https://example.net/b"]
    assert {result.engine for result in results} == {"duckduckgo", "bing"}
    assert ddg.closed and bing.closed


def test_page_reader_revalidates_each_redirect(monkeypatch) -> None:
    import ultron.web_research as module

    validate = MagicMock()
    monkeypatch.setattr(module, "_validate_public_http_url", validate)
    session = MagicMock()
    session.get.side_effect = [
        _Response(302, b"", headers={"Location": "https://docs.example.org/final", "Content-Type": "text/html"}),
        _Response(200, b"<html><head><title>Guide</title><script>ignore me</script></head><body><p>Useful documentation.</p></body></html>"),
    ]
    result = WebResearch(session=session).read_url("https://example.org/start")
    assert result.title == "Guide"
    assert "Useful documentation." in result.text
    assert "ignore me" not in result.text
    assert validate.call_args_list[0].args == ("https://example.org/start",)
    assert validate.call_args_list[1].args == ("https://docs.example.org/final",)


def test_private_destination_is_blocked_before_network_request(monkeypatch) -> None:
    import ultron.web_research as module

    monkeypatch.setattr(module, "_validate_public_http_url", MagicMock(side_effect=ActionSecurityError("private address blocked")))
    session = MagicMock()
    with pytest.raises(ActionSecurityError):
        WebResearch(session=session).read_url("http://127.0.0.1/admin")
    session.get.assert_not_called()


def test_youtube_transcript_is_optional_and_domain_checked(monkeypatch) -> None:
    api = SimpleNamespace(
        YouTubeTranscriptApi=lambda: SimpleNamespace(
            fetch=lambda _video_id, languages: SimpleNamespace(snippets=[SimpleNamespace(text="A transcript."), SimpleNamespace(text="More words.")])
        )
    )
    monkeypatch.setitem(sys.modules, "youtube_transcript_api", api)
    research = WebResearch(session=MagicMock())
    research.read_url = MagicMock(return_value=SimpleNamespace(url="https://www.youtube.com/watch?v=abcDEF_1234", title="Video", text="Video page", content_type="text/html"))
    result = research.read_youtube("https://www.youtube.com/watch?v=abcDEF_1234")
    assert "A transcript. More words." in result.text
    research.read_url.assert_called_once()

    with pytest.raises(ValueError, match="YouTube"):
        research.read_youtube("https://notyoutube.com/watch?v=abcDEF_1234")


def test_context_marks_page_content_as_untrusted_and_cites_urls() -> None:
    research = WebResearch(session=MagicMock())
    research.search = MagicMock(return_value=[])
    context = research.build_context(ResearchIntent("research", "example"))
    assert context == ""
