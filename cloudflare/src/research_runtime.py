"""Multi-source live research for AETHER.

Public keyless sources are attempted by default. Optional API providers are
used only when their server-side secrets are configured. External content is
untrusted reference data; URL validation blocks private-network targets.
"""
from __future__ import annotations

import ipaddress
import json
import re
from urllib.parse import quote, urlsplit

_URL = re.compile(r"https?://\S+", re.I)
_SEARCH = re.compile(r"^\s*(?:please\s+)?(?:search(?:\s+the\s+web|\s+online)?|web\s+search|research(?:\s+the\s+web)?|look\s+up|find\s+(?:information|sources)\s+online)\s+(?:for|about|on)?\s*(.+)$", re.I)
_READ = re.compile(r"\b(?:read|open|summari[sz]e|review|extract)\b", re.I)
_EXPLICIT_SEARCH = re.compile(
    r"\b(?:please\s+)?(?:search(?:\s+the\s+web|\s+online)?|web\s+search|"
    r"research(?:\s+the\s+web)?|look\s+up|find\s+(?:information|sources)\s+online)\b",
    re.I,
)



_AUTO_RESEARCH = re.compile(
    r"\b(?:latest|current|today|tonight|this week|recent|newest|release|released|"
    r"news|trending|trend|best[- ]selling|market research|price|pricing|cost|"
    r"documentation|docs|version|availability|status|live|forecast|score|"
    r"compare|comparison|versus|vs|which is better|best|top|alternatives)\b",
    re.I,
)


def should_auto_research(message: str) -> bool:
    """Detect questions whose answers depend on external or current facts."""
    text = str(message or "").strip()
    return bool(text and _AUTO_RESEARCH.search(text))


def should_explicit_research(message: str) -> bool:
    """Detect explicit search requests and requests to read a supplied public URL."""
    text = str(message or "").strip()
    if not text:
        return False
    return bool(
        _EXPLICIT_SEARCH.search(text)
        or (_URL.search(text) and _READ.search(text))
    )


def research_provenance(result: dict | None) -> dict:
    """Summarize only server-observed research execution facts for model context."""
    if not isinstance(result, dict):
        return {
            "pipeline_invoked": False,
            "kind": "none",
            "usable_evidence": False,
            "source_count": 0,
            "page_read_succeeded": False,
        }
    kind = result.get("kind") if result.get("kind") in {"search", "read"} else "none"
    sources = result.get("sources")
    source_count = sum(
        1 for item in sources
        if isinstance(item, dict) and isinstance(item.get("url"), str) and item["url"].startswith("https://")
    ) if isinstance(sources, list) else 0
    usable = result.get("available") is True and isinstance(result.get("content"), str) and bool(result["content"].strip())
    return {
        "pipeline_invoked": kind != "none",
        "kind": kind,
        "usable_evidence": usable,
        "source_count": source_count,
        "page_read_succeeded": kind == "read" and usable,
    }




def validate_public_http_url(value: str) -> str:
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError("research_url_invalid")
    parsed = urlsplit(value.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("research_url_invalid")
    host = parsed.hostname.rstrip(".").casefold()
    if host in {"localhost", "localhost.localdomain", "metadata.google.internal"} or host.endswith((".local", ".internal", ".localhost")):
        raise ValueError("research_url_private_host_blocked")
    try:
        address = ipaddress.ip_address(host)
        if address.is_private or address.is_loopback or address.is_link_local or address.is_multicast or address.is_reserved or address.is_unspecified:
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
            return {"kind": "read", "url": validate_public_http_url(urls[0].rstrip(".,;!?"))}
        except ValueError:
            return {"kind": "invalid_url"}
    match = _SEARCH.search(text)
    if match:
        return {"kind": "search", "query": match.group(1).strip(" \t:—-")[:400] or text[:400]}
    return {"kind": "search", "query": text[:400]} if force else None


def _flatten_related(items: list, limit: int = 6) -> list[dict[str, str]]:
    output = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("Topics"), list):
            output.extend(_flatten_related(item["Topics"], max(0, limit-len(output))))
        elif isinstance(item.get("FirstURL"), str) and isinstance(item.get("Text"), str):
            output.append({"title": item["Text"][:240], "url": item["FirstURL"][:2048]})
        if len(output) >= limit:
            break
    return output[:limit]


def parse_jina_search_results(raw: str, limit: int = 8) -> list[dict[str, str]]:
    """Extract citation candidates from Jina Search markdown without trusting page claims."""
    if not isinstance(raw, str) or not raw.strip():
        return []
    candidates: list[dict[str, str]] = []
    seen: set[str] = set()
    for match in _MARKDOWN_LINK.finditer(raw):
        title, url = match.group(1).strip(), match.group(2).rstrip(".,;:!?")
        try:
            url = validate_public_http_url(url)
        except ValueError:
            continue
        if url not in seen:
            seen.add(url)
            candidates.append({"title": title[:240] or "Web search result", "url": url})
            if len(candidates) >= limit:
                return candidates
    for match in _RAW_URL.finditer(raw):
        url = match.group(0).rstrip(".,;:!?")
        try:
            url = validate_public_http_url(url)
        except ValueError:
            continue
        if url not in seen:
            seen.add(url)
            candidates.append({"title": "Jina Search result", "url": url})
            if len(candidates) >= limit:
                break
    return candidates


def parse_instant_answer(raw: str) -> dict:
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    title, summary, sources = str(payload.get("Heading") or "")[:240], str(payload.get("AbstractText") or "")[:6000], []
    if summary and isinstance(payload.get("AbstractURL"), str):
        sources.append({"title": title or "DuckDuckGo answer", "url": payload["AbstractURL"][:2048]})
    for key in ("Results", "RelatedTopics"):
        values = payload.get(key)
        if isinstance(values, list):
            sources.extend(_flatten_related(values, max(0, 8-len(sources))))
    seen, unique = set(), []
    for source in sources:
        if source["url"] not in seen:
            seen.add(source["url"])
            unique.append(source)
    return {"title": title, "summary": summary, "sources": unique[:8]}


_MARKDOWN_LINK = re.compile(r'(?<!!)\[([^\]\n]{1,500})\]\((https?://[^)\s]+)\)', re.I)
_RAW_URL = re.compile(r'https?://[^\s<>)\]\\]+', re.I)


def sanitize_research_citations(answer: str, research_result: dict | None) -> tuple[str, int]:
    """Keep outbound citations limited to exact URLs returned by trusted research."""
    allowed: set[str] = set()
    sources = (
        research_result.get("sources", [])
        if isinstance(research_result, dict) and research_result.get("available") is True
        else []
    )
    if isinstance(sources, list):
        for source in sources:
            if not isinstance(source, dict) or not isinstance(source.get("url"), str):
                continue
            try:
                allowed.add(validate_public_http_url(source["url"]))
            except ValueError:
                continue

    removed = 0

    def replace_markdown(match: re.Match) -> str:
        nonlocal removed
        if match.group(2) in allowed:
            return match.group(0)
        removed += 1
        return match.group(1)

    cleaned = _MARKDOWN_LINK.sub(replace_markdown, str(answer or ""))

    def replace_raw(match: re.Match) -> str:
        nonlocal removed
        url = match.group(0).rstrip(".,;:!?")
        suffix = match.group(0)[len(url):]
        if url in allowed:
            return url + suffix
        removed += 1
        return "[unverified URL omitted]" + suffix

    cleaned = _RAW_URL.sub(replace_raw, cleaned)
    return cleaned, removed


async def _worker_fetch(url: str, headers: dict[str, str]) -> tuple[int, str]:
    from js import Object, fetch
    from pyodide.ffi import to_js
    options = to_js({"method": "GET", "headers": headers}, dict_converter=Object.fromEntries)
    response = await fetch(url, options)
    return int(response.status), str(await response.text())


async def _worker_post_json(url: str, headers: dict[str, str], payload: dict) -> tuple[int, str]:
    from js import Object, fetch
    from pyodide.ffi import to_js
    options = to_js({"method": "POST", "headers": headers, "body": json.dumps(payload, ensure_ascii=False)}, dict_converter=Object.fromEntries)
    response = await fetch(url, options)
    return int(response.status), str(await response.text())


async def _safe_get(fetch_fn, url: str, headers: dict[str, str]) -> tuple[int, str]:
    return await fetch_fn(url, headers)


async def execute_research(message: str, force: bool = False, fetcher=None, *, brave_key: str | None = None, tavily_key: str | None = None, exa_key: str | None = None) -> dict:
    request = parse_research_request(message, force=force)
    if request is None:
        return {"available": False, "kind": "none", "content": "", "sources": []}
    if request["kind"] == "invalid_url":
        return {"available": False, "kind": "read", "content": "The supplied URL was rejected because it is not a safe public HTTP(S) address.", "sources": []}
    fetch_fn = fetcher or _worker_fetch
    try:
        if request["kind"] == "read":
            target = request["url"]
            status, body = await _safe_get(fetch_fn, "https://r.jina.ai/" + quote(target, safe=":/?&=%#"), {"Accept": "text/plain", "X-Return-Format": "markdown"})
            if status < 200 or status >= 300:
                return {"available": False, "kind": "read", "content": f"The webpage reader returned HTTP {status}.", "sources": [{"title": "Requested webpage", "url": target}]}
            return {"available": bool(body.strip()), "kind": "read", "content": body[:18000].strip() or "The reader returned no page text.", "sources": [{"title": "Read webpage", "url": target}], "truncated": len(body) > 18000}

        query = request["query"]
        results: list[dict[str, str]] = []
        notes: list[str] = []

        # DuckDuckGo Instant Answer: useful for concise definitions, not SERPs.
        ddg_url = "https://api.duckduckgo.com/?q=" + quote(query, safe="") + "&format=json&no_html=1&skip_disambig=1&no_redirect=1"
        status, body = await _safe_get(fetch_fn, ddg_url, {"Accept": "application/json"})
        if 200 <= status < 300:
            parsed = parse_instant_answer(body)
            if parsed["summary"]:
                notes.append("DuckDuckGo: " + parsed["summary"])
            results.extend(parsed["sources"])
        else:
            notes.append(f"DuckDuckGo Instant Answer unavailable (HTTP {status}).")

        # Wikipedia's public MediaWiki search API.
        wiki_url = "https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch=" + quote(query, safe="") + "&format=json&utf8=1&srlimit=5"
        status, body = await _safe_get(fetch_fn, wiki_url, {"Accept": "application/json", "User-Agent": "AETHER/1.0 (public research)"})
        if 200 <= status < 300:
            try:
                hits = json.loads(body).get("query", {}).get("search", [])
                for hit in hits[:5]:
                    title = str(hit.get("title") or "")[:200]
                    if title:
                        results.append({"title": "Wikipedia: " + title, "url": "https://en.wikipedia.org/wiki/" + quote(title.replace(" ", "_"), safe="()")})
            except (ValueError, TypeError, AttributeError):
                pass

        # GitHub's unauthenticated public repository search.
        github_url = "https://api.github.com/search/repositories?q=" + quote(query, safe="") + "&sort=updated&per_page=5"
        status, body = await _safe_get(fetch_fn, github_url, {"Accept": "application/vnd.github+json", "User-Agent": "AETHER-public-research"})
        if 200 <= status < 300:
            try:
                for repo in json.loads(body).get("items", [])[:5]:
                    results.append({"title": "GitHub: " + str(repo.get("full_name") or "")[:180] + " — " + str(repo.get("description") or "")[:180], "url": str(repo.get("html_url") or "")[:2048]})
            except (ValueError, TypeError, AttributeError):
                pass

        # Jina Search is a keyless neural search endpoint; keep bounded output.
        jina_url = "https://s.jina.ai/" + quote(query, safe="")
        status, body = await _safe_get(fetch_fn, jina_url, {"Accept": "text/plain", "X-Return-Format": "markdown"})
        if 200 <= status < 300 and body.strip():
            notes.append("Jina live search results (untrusted): " + body[:9000].strip())
            results.extend(parse_jina_search_results(body, limit=8))
        else:
            notes.append(f"Jina Search unavailable (HTTP {status}).")


        if tavily_key:
            try:
                status, body = await _worker_post_json("https://api.tavily.com/search",
                    {"Content-Type": "application/json", "Accept": "application/json"},
                    {"api_key": tavily_key, "query": query, "search_depth": "advanced", "max_results": 5, "include_answer": True})
                if 200 <= status < 300:
                    payload = json.loads(body)
                    if payload.get("answer"):
                        notes.append("Tavily answer: " + str(payload["answer"])[:5000])
                    for hit in payload.get("results", [])[:5]:
                        results.append({"title": str(hit.get("title") or "")[:240], "url": str(hit.get("url") or "")[:2048]})
                else:
                    notes.append(f"Tavily Search unavailable (HTTP {status}).")
            except Exception:
                notes.append("Tavily Search request failed.")
        if exa_key:
            try:
                status, body = await _worker_post_json("https://api.exa.ai/search",
                    {"Content-Type": "application/json", "Accept": "application/json", "x-api-key": exa_key},
                    {"query": query, "type": "auto", "numResults": 5, "contents": {"text": {"maxCharacters": 1200}}})
                if 200 <= status < 300:
                    for hit in json.loads(body).get("results", [])[:5]:
                        results.append({"title": str(hit.get("title") or "")[:240], "url": str(hit.get("url") or "")[:2048]})
                else:
                    notes.append(f"Exa Search unavailable (HTTP {status}).")
            except Exception:
                notes.append("Exa Search request failed.")

        if brave_key:
            brave_url = "https://api.search.brave.com/res/v1/web/search?q=" + quote(query, safe="") + "&count=5"
            status, body = await _safe_get(fetch_fn, brave_url, {"Accept": "application/json", "X-Subscription-Token": brave_key})
            if 200 <= status < 300:
                try:
                    for hit in json.loads(body).get("web", {}).get("results", [])[:5]:
                        results.append({"title": str(hit.get("title") or "")[:240], "url": str(hit.get("url") or "")[:2048]})
                except (ValueError, TypeError, AttributeError):
                    pass
            else:
                notes.append(f"Brave Search unavailable (HTTP {status}).")

        unique, seen = [], set()
        for item in results:
            url = item.get("url", "")
            if url.startswith("https://") and url not in seen:
                seen.add(url)
                unique.append(item)
        content = "\n\n".join(notes)
        if unique:
            content += "\n\nSources:\n" + "\n".join(f"- {item['title']} — {item['url']}" for item in unique[:16])
        if not content.strip():
            content = "The keyless research providers returned no usable results. No live facts have been verified."
        content += "\n\nCoverage: multiple public sources were queried; search coverage varies by provider and is not a complete commercial web index."
        has_data = bool(unique or any(note.startswith(("DuckDuckGo:", "Tavily answer:", "Jina live search results")) for note in notes))
        return {"available": has_data, "kind": "search", "query": query, "content": content[:16000], "sources": unique[:16]}
    except Exception:
        return {"available": False, "kind": request["kind"], "content": "The free research services could not be reached. No live result is available for this turn.", "sources": []}
