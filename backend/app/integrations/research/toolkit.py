"""Bounded web research. Returns only sources the platform itself retrieved.
A claim may be marked verified only if it quotes one of them (see agents/specialists.py, DomainResearch)."""

import re
from html.parser import HTMLParser

import httpx

from app.agents.config import AgentConfig
from app.core.errors import DomainError
from app.core.text import clip
from app.database.session import session_scope
from app.integrations.llm import gateway
from app.integrations.llm.base import LlmError, WebSource
from app.security.crypto import decrypt
from app.security.netguard import guarded_get
from app.security.untrusted import strip_invisible
from app.services.settings import get_setting

PAGE_CHARS = 6000


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form", "template", "iframe"}
    BREAK = {"p", "br", "li", "h1", "h2", "h3", "h4", "tr", "div", "section"}

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.depth += 1
        elif tag in self.BREAK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.depth:
            self.depth -= 1

    def handle_data(self, data):
        if not self.depth:
            self.parts.append(data)


def html_text(html: str) -> str:
    parser = _Text()
    parser.feed(html)
    text = re.sub(r"[ \t]+", " ", "".join(parser.parts))
    return re.sub(r"\n\s*\n+", "\n", strip_invisible(text)).strip()


def fetch_page(url: str) -> str:
    _, content_type, body = guarded_get(url)
    if "html" not in content_type and "text/plain" not in content_type:
        return ""
    charset = re.search(r"charset=([\w-]+)", content_type)
    try:
        text = body.decode(charset.group(1) if charset else "utf-8", errors="replace")
    except LookupError:
        text = body.decode("utf-8", errors="replace")
    return clip(html_text(text) if "html" in content_type else text, PAGE_CHARS)


def _search(kind: str, url: str, key: str, query: str) -> list[WebSource]:
    with httpx.Client(timeout=20) as client:
        if kind == "tavily":
            r = client.post("https://api.tavily.com/search", headers={"Authorization": f"Bearer {key}"},
                            json={"query": query, "max_results": 5})
            rows, text = r.raise_for_status().json().get("results", []), "content"
        elif kind == "brave":
            r = client.get("https://api.search.brave.com/res/v1/web/search", params={"q": query, "count": 5},
                           headers={"X-Subscription-Token": key})
            rows, text = (r.raise_for_status().json().get("web") or {}).get("results", []), "description"
        else:
            r = client.get(url.rstrip("/") + "/search", params={"q": query, "format": "json"})
            rows, text = r.raise_for_status().json().get("results", [])[:5], "content"
    return [WebSource(x["url"], x.get("title", ""), html_text(x.get(text) or "")) for x in rows]


def research(scope: gateway.CallScope, config: AgentConfig, queries: list[str]) -> tuple[list[WebSource], list[str]]:
    """(sources, problems). Problems are shown to the user; a failed search is never silent."""
    with session_scope() as db:
        s = get_setting(db, "research")
        kind, url, key = s["provider"], s["url"], decrypt(s["api_key_encrypted"])
    if kind == "none":
        return [], ["No search provider is configured, so nothing could be verified online."]
    found: dict[str, WebSource] = {}
    problems: list[str] = []
    for query in queries[: s["max_queries"]]:
        try:
            results = gateway.web_search(scope, config, query) if kind == "model" else _search(kind, url, key, query[:300])
            for source in results:
                found.setdefault(source.url, source)
        except (httpx.HTTPError, httpx.InvalidURL, LlmError, KeyError, ValueError) as exc:
            reason = exc.message if isinstance(exc, LlmError) else type(exc).__name__
            problems.append(f"Search failed for '{clip(query, 80)}': {reason}")
    sources = list(found.values())[: s["max_queries"] * 4]
    if kind != "model":
        for source in sources[: s["max_pages"]]:
            try:
                source.text = fetch_page(source.url) or source.text
            except (httpx.HTTPError, httpx.InvalidURL, DomainError, ValueError) as exc:
                reason = exc.message if isinstance(exc, DomainError) else type(exc).__name__
                problems.append(f"Could not open {clip(source.url, 100)}: {reason}")
    return [s for s in sources if s.text.strip()], problems
