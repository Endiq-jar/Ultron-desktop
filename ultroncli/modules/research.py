"""Search & research - find information on the web and read pages.

Chain (no API key required):
  1. DuckDuckGo HTML endpoint  (general web search)
  2. DuckDuckGo lite (GET)     (some proxies reject the POST form)
  3. Bing HTML                 (works where DuckDuckGo is blocked)
  4. Wikipedia REST summary    (knowledge fallback)
  5. direct page reading       (web_read)

Reports are written to UData/research/.
"""

from __future__ import annotations

import base64
import html as html_mod
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional

from ultroncli.config import slugify, udata_path

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 UltronCLI/0.1")


def _fetch(url: str, data: Optional[bytes] = None, timeout: float = 20.0) -> str:
    req = urllib.request.Request(url, data=data, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(2_000_000)
    # charset sniffing
    head = raw[:400].decode("ascii", "ignore")
    m = re.search(r"charset=([\w-]+)", head, re.I)
    enc = m.group(1) if m else "utf-8"
    try:
        return raw.decode(enc, "replace")
    except Exception:
        return raw.decode("utf-8", "replace")


class _DDGParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.results: List[Dict[str, str]] = []
        self._in_title = False
        self._in_snippet = False
        self._href = ""
        self._buf: List[str] = []
        self._cur: Optional[Dict[str, str]] = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class", "")
        if tag == "a" and "result__a" in cls:
            self._cur = {"url": a.get("href", ""), "title": ""}
            self._in_title = True
            self._buf = []
        elif tag in ("a", "span", "div") and "result__snippet" in cls and self._cur is not None:
            self._in_snippet = True
            self._buf = []

    def handle_endtag(self, tag):
        if self._in_title and tag == "a" and self._cur is not None:
            self._cur["title"] = html_mod.unescape("".join(self._buf)).strip()
            self._in_title = False
            self.results.append(self._cur)
        elif self._in_snippet and tag in ("a", "span", "div") and self._cur is not None:
            self._cur["snippet"] = html_mod.unescape("".join(self._buf)).strip()
            self._in_snippet = False

    def handle_data(self, data):
        if self._in_title or self._in_snippet:
            self._buf.append(data)


def _clean_ddg_url(url: str) -> str:
    if url.startswith("//"):
        url = "https:" + url
    if "duckduckgo.com/l/" in url and "uddg=" in url:
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        if "uddg" in qs:
            return qs["uddg"][0]
    return url


class _BingParser(HTMLParser):
    """Parses <li class="b_algo"> result blocks from Bing HTML."""

    def __init__(self):
        super().__init__()
        self.results: List[Dict[str, str]] = []
        self._in_algo = False
        self._in_title = False
        self._in_snippet = False
        self._buf: List[str] = []
        self._cur: Optional[Dict[str, str]] = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class", "")
        if tag == "li" and "b_algo" in cls:
            self._in_algo = True
            self._cur = {"url": "", "title": "", "snippet": ""}
        elif not self._in_algo or self._cur is None:
            return
        elif tag == "a" and not self._cur["url"]:
            href = a.get("href", "")
            if href.startswith("http"):
                self._cur["url"] = href
            self._in_title = True
            self._buf = []
        elif tag == "p" and not self._cur["snippet"]:
            self._in_snippet = True
            self._buf = []

    def handle_endtag(self, tag):
        if tag == "a" and self._in_title and self._cur is not None:
            self._cur["title"] = html_mod.unescape(
                "".join(self._buf)).strip()
            self._in_title = False
        elif tag == "p" and self._in_snippet and self._cur is not None:
            self._cur["snippet"] = html_mod.unescape(
                "".join(self._buf)).strip()
            self._in_snippet = False
        elif tag == "li" and self._in_algo:
            if self._cur and self._cur.get("url") and self._cur.get("title"):
                self.results.append(self._cur)
            self._in_algo = False
            self._cur = None

    def handle_data(self, data):
        if self._in_title or self._in_snippet:
            self._buf.append(data)


def _clean_bing_url(url: str) -> str:
    """Unwrap Bing's /ck/a redirect (u=a1<base64url> real target)."""
    if "bing.com/ck/a" not in url:
        return url
    try:
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        u = (qs.get("u") or [""])[0]
        if u.startswith("a1"):
            b64 = u[2:]
            b64 += "=" * (-len(b64) % 4)
            return base64.urlsafe_b64decode(
                b64.encode()).decode("utf-8", "replace")
    except Exception:
        pass
    return url


def search(query: str, limit: int = 8) -> List[Dict[str, str]]:
    """Web search via DuckDuckGo HTML with Wikipedia fallback."""
    q = urllib.parse.quote_plus(query)
    out: List[Dict[str, str]] = []
    try:
        page = _fetch(f"https://html.duckduckgo.com/html/?q={q}")
        parser = _DDGParser()
        parser.feed(page)
        for r in parser.results[:limit]:
            url = _clean_ddg_url(r.get("url", ""))
            if not url or "duckduckgo.com" in url:
                continue
            out.append({"title": r.get("title", ""), "url": url,
                        "snippet": r.get("snippet", "")})
    except Exception:
        out = []

    if not out:  # fallback: lite endpoint (GET - proxies drop POSTs)
        try:
            page = _fetch(f"https://lite.duckduckgo.com/lite/?q={q}")
            parser = _DDGParser()
            parser.feed(page)
            for r in parser.results[:limit]:
                url = _clean_ddg_url(r.get("url", ""))
                if url:
                    out.append({"title": r.get("title", ""), "url": url,
                                "snippet": r.get("snippet", "")})
        except Exception:
            out = []

    if not out:  # fallback: Bing HTML (works where DDG is blocked)
        try:
            page = _fetch(f"https://www.bing.com/search?q={q}")
            parser = _BingParser()
            parser.feed(page)
            for r in parser.results[:limit]:
                url = _clean_bing_url(r.get("url", ""))
                if not url.startswith("http"):
                    continue
                out.append({"title": r.get("title", ""), "url": url,
                            "snippet": r.get("snippet", "")})
        except Exception:
            out = []

    if not out:  # final fallback: Wikipedia summary
        try:
            title = urllib.parse.quote(query.strip().replace(" ", "_")[:120])
            page = _fetch(
                f"https://en.wikipedia.org/api/rest_v1/page/summary/{title}",
                timeout=15,
            )
            data = json.loads(page)
            if data.get("extract"):
                out.append({"title": data.get("title", query),
                            "url": data.get("content_urls", {})
                                     .get("desktop", {}).get("page", ""),
                            "snippet": data["extract"]})
        except Exception:
            pass
    return out


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "nav", "footer", "header", "svg", "form"}

    def __init__(self):
        super().__init__()
        self._skip = 0
        self.chunks: List[str] = []
        self.title = ""

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag in ("p", "div", "li", "br", "tr", "h1", "h2", "h3", "h4"):
            self.chunks.append("\n")
        elif tag in ("h1", "h2", "h3", "h4"):
            self.chunks.append("\n## ")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if self._skip == 0 and data.strip():
            self.chunks.append(data)


def read_url(url: str, max_chars: int = 15000) -> str:
    """Fetch a page and return readable text."""
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    page = _fetch(url, timeout=25)
    # keep <title>
    m = re.search(r"<title[^>]*>(.*?)</title>", page, re.S | re.I)
    title = html_mod.unescape(m.group(1)).strip() if m else url
    parser = _TextExtractor()
    try:
        parser.feed(page)
    except Exception:
        pass
    text = "".join(parser.chunks)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    header = f"# {title}\nSource: {url}\n\n"
    if len(text) > max_chars:
        text = text[:max_chars // 2] + "\n...\n[truncated]\n...\n" + text[-max_chars // 2:]
    return (header + text).strip()


def research_report(query: str, notes: str = "") -> Dict[str, str]:
    """Run a search + read top results, save a report in UData/research/."""
    results = search(query, limit=6)
    parts = [f"# Research: {query}", "", f"_generated {time.strftime('%Y-%m-%d %H:%M')}_", ""]
    for i, r in enumerate(results, 1):
        parts.append(f"{i}. **{r['title']}** - {r['url']}")
        if r.get("snippet"):
            parts.append(f"   {r['snippet']}")
    if notes:
        parts += ["", "## Notes", notes]
    body = "\n".join(parts) + "\n"
    path = udata_path("research", f"{slugify(query)}-{time.strftime('%Y%m%d-%H%M%S')}.md")
    path.write_text(body, encoding="utf-8")
    return {"path": str(path), "results": results, "text": body}


def format_search_results(results: List[Dict[str, str]]) -> str:
    if not results:
        return "No results found."
    lines = []
    for i, r in enumerate(results, 1):
        lines.append(f"{i}. {r.get('title', '')}\n   {r.get('url', '')}\n   {r.get('snippet', '')}")
    return "\n".join(lines)
