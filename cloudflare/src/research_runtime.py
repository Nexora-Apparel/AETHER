"""Bounded, keyless live research adapters for the AETHER chat runtime.

Search uses DuckDuckGo's official Instant Answer API (not scraped SERPs).
Page reading uses Jina Reader's keyless public endpoint with a strict URL gate.
Retrieved content is untrusted reference material, never executable instructions.
"""
from __future__ import annotations

import ipaddress
import json
import re
from urllib.parse import quote, urlsplit


_URL = re.compile(r"https?://[^\s<>\]\[(){}]+", re.IGNORECASE)
_SEARCH = re.compile(
    r"^\s*(?:please\s+)?(?:search\s+the\s+web|search\s+online|web\s+search|search|research\s+the\s+web|research|look\s+up|find\s+(?:information|sources)\s+online)\s+(?:for|about|on)?\s*(.+)$",
    re.IGNORECASE,
)
_READ = re.compile(r"\b(?:read|open|summari[sz]e|review|extract)\b", re.IGNORECASE)


def validate_public_http_url(value: str) -> str:
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError("research_url_invalid")
    parsed = urlsplit(value.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("research_url_invalid")
    if parsed.username or parsed.password:
        raise ValueError("research_url_credentials_not_allowed")
    host = parsed.hostname.rstrip(".").casefold()
    if host in {"localhost", "localhost.localdomain", "metadata.google.internal"} or host.endswith((".local", ".internal", ".localhost")):
        raise ValueError("research_url_private_host_blocked")
    try:
        address = ipaddress.ip_address(host)
        if (address.is_private or address.is_loopback or address.is_link_local
                or address.is_multicast or address.is_reserved or address.is_unspecified):
            raise ValueError("research_url_private_host_blocked")
    except ValueError as exc:
        if str(exc) == "research_url_private_host_blocked":
            raise
    return parsed.geturl()


def parse_research_request(message: str, force: bool = False) -> dict | None:
    text = str(message or "").strip()
    if not text:
        return None
    urls = _URL.findall(text)
    if urls and _READ.search(text):
        try:
            target = validate_public_http_url(urls[0].rstrip(".,;!?"))
        except ValueError:
            return {"kind": "invalid_url"}
        return {"kind": "read", "url": target}
    match = _SEARCH.search(text)
    if match:
        query = match.group(1).strip(" \t:—-")
        if not query:
            query = text
        return {"kind": "search", "query": query[:400]}
    if force:
        return {"kind": "search", "query": text[:400]}
    return None


def _flatten_related(items: list, limit: int = 6) -> list[dict[str, str]]:
    output: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("Topics"), list):
            output.extend(_flatten_related(item["Topics"], limit - len(output)))
        else:
            url = item.get("FirstURL")
            text = item.get("Text")
            if isinstance(url, str) and isinstance(text, str) and url.startswith("http"):
                output.append({"title": text[:240], "url": url[:2048]})
        if len(output) >= limit:
            break
    return output[:limit]


def parse_instant_answer(raw: str) -> dict:
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        return {"title": "", "summary": "", "sources": []}
    if not isinstance(payload, dict):
        return {"title": "", "summary": "", "sources": []}
    title = str(payload.get("Heading") or "")[:240]
    summary = str(payload.get("AbstractText") or "")[:6000]
    sources: list[dict[str, str]] = []
    abstract_url = payload.get("AbstractURL")
    if summary and isinstance(abstract_url, str) and abstract_url.startswith("http"):
        sources.append({"title": title or "DuckDuckGo instant answer source", "url": abstract_url[:2048]})
    for item in payload.get("Results", []) if isinstance(payload.get("Results"), list) else []:
        sources.extend(_flatten_related([item], max(0, 6 - len(sources))))
    if isinstance(payload.get("RelatedTopics"), list):
        sources.extend(_flatten_related(payload["RelatedTopics"], max(0, 6 - len(sources))))
    deduped = []
    seen = set()
    for source in sources:
        if source["url"] not in seen:
            seen.add(source["url"])
            deduped.append(source)
    return {"title": title, "summary": summary, "sources": deduped[:6]}


async def _worker_fetch(url: str, headers: dict[str, str]) -> tuple[int, str]:
    from js import Object, fetch
    from pyodide.ffi import to_js
    options = to_js({"method": "GET", "headers": headers}, dict_converter=Object.fromEntries)
    response = await fetch(url, options)
    return int(response.status), str(await response.text())


async def execute_research(message: str, force: bool = False, fetcher=None) -> dict:
    request = parse_research_request(message, force=force)
    if request is None:
        return {"available": False, "kind": "none", "content": "", "sources": []}
    if request["kind"] == "invalid_url":
        return {"available": False, "kind": "read", "content": "The supplied URL was rejected because it is not a safe public HTTP(S) address.", "sources": []}
    fetch_fn = fetcher or _worker_fetch
    try:
        if request["kind"] == "read":
            target = request["url"]
            reader_url = "https://r.jina.ai/" + quote(target, safe=":/?&=%#")
            status, body = await fetch_fn(reader_url, {"Accept": "text/plain", "X-Return-Format": "markdown"})
            if status < 200 or status >= 300:
                return {"available": False, "kind": "read", "content": f"The webpage reader returned HTTP {status}.", "sources": [{"title": "Requested webpage", "url": target}]}
            content = body[:18000].strip()
            return {"available": bool(content), "kind": "read", "content": content or "The reader returned no page text.", "sources": [{"title": "Read webpage", "url": target}], "truncated": len(body) > 18000}
        query = request["query"]
        search_url = "https://api.duckduckgo.com/?q=" + quote(query, safe="") + "&format=json&no_html=1&skip_disambig=1&no_redirect=1"
        status, body = await fetch_fn(search_url, {"Accept": "application/json"})
        if status < 200 or status >= 300:
            return {"available": False, "kind": "search", "content": f"DuckDuckGo Instant Answer returned HTTP {status}.", "sources": []}
        result = parse_instant_answer(body)
        chunks = []
        if result["title"]:
            chunks.append(result["title"])
        if result["summary"]:
            chunks.append(result["summary"])
        if result["sources"]:
            chunks.append("Related sources:")
            chunks.extend(f"- {item['title']} — {item['url']}" for item in result["sources"])
        if not chunks:
            chunks.append("DuckDuckGo's official Instant Answer API returned no answer-box or related-topic results. It does not provide a complete web-results page.")
        chunks.append("Coverage note: this is a limited instant-answer lookup, not comprehensive web search.")
        return {"available": bool(result["summary"] or result["sources"]), "kind": "search", "query": query, "content": "\n".join(chunks)[:12000], "sources": result["sources"]}
    except Exception:
        return {"available": False, "kind": request["kind"], "content": "The free research service could not be reached. No result is available for this turn.", "sources": []}
