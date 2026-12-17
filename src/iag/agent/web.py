"""Web search and page reading for an agent, through whichever search service the user has.

A service is one row of ``SEARCH``: how to ask it and where its results are. ``custom``
builds such a row from the user's own description, so any JSON search API fits. Nothing here
prefers one service; the user's settings name it.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from html.parser import HTMLParser
from typing import Any

from iag.agent.tools import Tool

AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"


def _http(method: str, url: str, headers: dict[str, str], body: Any = None, *, timeout: float = 45) -> str:
    if urllib.parse.urlsplit(url).scheme not in {"http", "https"}:
        raise ValueError("Only http and https addresses can be used.")
    data = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"User-Agent": AGENT, **({"Content-Type": "application/json"} if data else {}), **headers}
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read(4_000_000).decode(response.headers.get_content_charset() or "utf-8", "replace")
    except urllib.error.HTTPError as error:
        detail = error.read(600).decode("utf-8", "replace")
        raise RuntimeError(f"{urllib.parse.urlsplit(url).netloc} answered HTTP {error.code}: {detail}") from error


def _at(value: Any, path: str) -> Any:
    for part in filter(None, path.split(".")):
        value = value.get(part) if isinstance(value, dict) else None
    return value


def _query(base: str, parameters: dict[str, Any]) -> str:
    return base + ("&" if "?" in base else "?") + urllib.parse.urlencode(parameters)


def _bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


# name -> (default address, needs a key, request builder, path to the result rows, (title, url, text) fields)
# The builder gets (address, key, query, limit) and returns (method, url, headers, body).
SEARCH: dict[str, tuple] = {
    "tavily": ("https://api.tavily.com", True,
               lambda a, k, q, n: ("POST", f"{a}/search", _bearer(k), {"query": q, "max_results": n}),
               "results", ("title", "url", "content")),
    "brave": ("https://api.search.brave.com", True,
              lambda a, k, q, n: ("GET", _query(f"{a}/res/v1/web/search", {"q": q, "count": n}),
                                  {"X-Subscription-Token": k, "Accept": "application/json"}, None),
              "web.results", ("title", "url", "description")),
    "exa": ("https://api.exa.ai", True,
            lambda a, k, q, n: ("POST", f"{a}/search", {"x-api-key": k},
                                {"query": q, "numResults": n, "contents": {"text": {"maxCharacters": 1500}}}),
            "results", ("title", "url", "text")),
    "serper": ("https://google.serper.dev", True,
               lambda a, k, q, n: ("POST", f"{a}/search", {"X-API-KEY": k}, {"q": q, "num": n}),
               "organic", ("title", "link", "snippet")),
    "serpapi": ("https://serpapi.com", True,
                lambda a, k, q, n: ("GET", _query(f"{a}/search.json", {"engine": "google", "q": q, "num": n,
                                                                        "api_key": k}), {}, None),
                "organic_results", ("title", "link", "snippet")),
    "jina": ("https://s.jina.ai", True,
             lambda a, k, q, n: ("GET", _query(f"{a}/", {"q": q}), {**_bearer(k), "Accept": "application/json"}, None),
             "data", ("title", "url", "description")),
    "firecrawl": ("https://api.firecrawl.dev", True,
                  lambda a, k, q, n: ("POST", f"{a}/v1/search", _bearer(k), {"query": q, "limit": n}),
                  "data", ("title", "url", "description")),
    "bocha": ("https://api.bochaai.com", True,
              lambda a, k, q, n: ("POST", f"{a}/v1/web-search", _bearer(k), {"query": q, "count": n, "summary": True}),
              "data.webPages.value", ("name", "url", "summary")),
    "searxng": ("", False,
                lambda a, k, q, n: ("GET", _query(f"{a}/search", {"q": q, "format": "json"}), {}, None),
                "results", ("title", "url", "content")),
}

# Services that return a page's text themselves: (request builder(address, key, url), path to the text).
READ: dict[str, tuple] = {
    "tavily": (lambda a, k, u: ("POST", f"{a}/extract", _bearer(k), {"urls": [u]}), "results.0.raw_content"),
    "exa": (lambda a, k, u: ("POST", f"{a}/contents", {"x-api-key": k}, {"urls": [u], "text": True}), "results.0.text"),
    "firecrawl": (lambda a, k, u: ("POST", f"{a}/v1/scrape", _bearer(k), {"url": u, "formats": ["markdown"]}),
                  "data.markdown"),
}


def _custom(spec: dict[str, Any]) -> tuple:
    """A search service described by the user:
    {"url", "method": "GET"|"POST", "query_field", "limit_field"?, "headers"? (may contain {api_key}),
     "extra"? (fixed parameters), "results_path", "title_field", "url_field", "text_field"}"""
    def build(address, key, query, limit):
        parameters = {**(spec.get("extra") or {}), spec.get("query_field", "q"): query}
        if spec.get("limit_field"):
            parameters[spec["limit_field"]] = limit
        headers = {name: str(value).replace("{api_key}", key or "")
                   for name, value in (spec.get("headers") or {}).items()}
        if str(spec.get("method", "GET")).upper() == "POST":
            return "POST", address, headers, parameters
        return "GET", _query(address, parameters), headers, None

    return (str(spec.get("url") or ""), False, build, str(spec.get("results_path") or "results"),
            (spec.get("title_field", "title"), spec.get("url_field", "url"), spec.get("text_field", "content")))


def _service(config: dict[str, Any]) -> tuple[str, str, tuple]:
    name = str(config.get("provider") or "")
    row = _custom(config.get("custom") or {}) if name == "custom" else SEARCH.get(name)
    if row is None:
        raise ValueError(f"Unknown search service {name!r}. Known: {sorted([*SEARCH, 'custom'])}.")
    address = str(config.get("base_url") or row[0]).rstrip("/")
    key = str(config.get("api_key") or "")
    if not address:
        raise ValueError(f"The search service {name!r} needs its address (base_url).")
    if row[1] and not key:
        raise ValueError(f"The search service {name!r} needs an API key.")
    return address, key, row


def configured(config: dict[str, Any] | None) -> bool:
    try:
        return bool(config) and bool(_service(config))
    except ValueError:
        return False


def search(config: dict[str, Any], query: str, *, limit: int = 6) -> dict[str, Any]:
    address, key, (_, _, build, rows_path, (title, url, text)) = _service(config)
    data = json.loads(_http(*build(address, key, query, limit)))
    rows = _at(data, rows_path) if rows_path else data
    return {"query": query, "results": [
        {"title": row.get(title), "url": row.get(url), "content": str(row.get(text) or "")[:2000]}
        for row in (rows or [])[:limit] if isinstance(row, dict)]}


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "form", "iframe"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag in {"p", "br", "li", "tr", "h1", "h2", "h3", "h4", "div"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def _plain(page: str) -> str:
    parser = _Text()
    parser.feed(page)
    return re.sub(r"\n\s*\n+", "\n\n", re.sub(r"[ \t\r\f\v]+", " ", "".join(parser.parts))).strip()


def read(config: dict[str, Any], url: str, *, start: int = 0, max_chars: int = 12_000) -> dict[str, Any]:
    """The page as text: from the search service when it offers that, else fetched directly,
    and through a reader proxy when the site only serves browsers."""
    address, key, _ = _service(config)
    name = str(config.get("provider"))
    if name in READ:
        build, path = READ[name]
        value: Any = json.loads(_http(*build(address, key, url), timeout=90))
        for part in path.split("."):
            value = (value[int(part)] if isinstance(value, list) and part.isdigit() and int(part) < len(value)
                     else value.get(part) if isinstance(value, dict) else None)
        text = str(value or "")
    else:
        try:
            text = _plain(_http("GET", url, {"Accept-Language": "en,zh;q=0.8"}))
        except (RuntimeError, OSError):
            text = ""
        if len(text) < 500:  # blocked, or a page that needs a browser to render
            reader = str(config.get("reader_url") or "https://r.jina.ai").rstrip("/")
            text = _http("GET", f"{reader}/{url}", _bearer(key) if name == "jina" else {}, timeout=90)
    return {"url": url, "total_chars": len(text), "start": start, "text": text[start:start + max_chars]}


def web_tools(config: Callable[[], dict[str, Any] | None]) -> list[Tool]:
    """``config`` returns the user's search settings: {"provider", "api_key"?, "base_url"?, "custom"?,
    "reader_url"?}. The tools exist once a service is fully configured."""
    if not configured(config()):
        return []
    return [
        Tool("web_search",
             "Search the web. Returns titles, addresses and extracts of the best pages.",
             {"type": "object", "properties": {"query": {"type": "string"},
                                               "limit": {"type": "integer", "minimum": 1, "maximum": 10}},
              "required": ["query"], "additionalProperties": False},
             lambda arguments, call: search(config(), str(arguments["query"]),
                                            limit=int(arguments.get("limit") or 6))),
        Tool("read_web_page",
             "Read one web page as text. Long pages come in parts: pass start to continue.",
             {"type": "object", "properties": {"url": {"type": "string"},
                                               "start": {"type": "integer", "minimum": 0}},
              "required": ["url"], "additionalProperties": False},
             lambda arguments, call: read(config(), str(arguments["url"]), start=int(arguments.get("start") or 0))),
    ]
