"""Multi-source live research for AETHER.

Public keyless sources are attempted by default. Optional API providers are
used only when their server-side secrets are configured. External content is
untrusted reference data; URL validation blocks private-network targets.
"""
from __future__ import annotations

import html
import ipaddress
import json
import re
from urllib.parse import parse_qs, quote, unquote, urlsplit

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
    """Detect external/current factual requests while leaving arithmetic offline."""
    text = str(message or "").strip()
    if not text:
        return False
    if re.fullmatch(r"(?:what is\s+)?[\d\s()+*/%.,=-]+[?!.]?", text, re.I):
        return False
    factual = re.search(
        r"\b(?:what is|who is|where is|when is|when did|who won|how does|how to|"
        r"tutorial|guide|current events|breaking news|exchange rate|weather|"
        r"election|president of|population of|history of)\b",
        text, re.I,
    )
    return bool(_AUTO_RESEARCH.search(text) or factual)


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
    candidate_sources = result.get("candidate_sources")
    candidate_source_count = sum(
        1 for item in candidate_sources
        if isinstance(item, dict) and isinstance(item.get("url"), str) and item["url"].startswith("https://")
    ) if isinstance(candidate_sources, list) else source_count
    evidence_read_count = result.get("evidence_read_count", 0)
    if not isinstance(evidence_read_count, int) or evidence_read_count < 0:
        evidence_read_count = 0
    # Search-result URLs are candidates, not evidence. Only successfully
    # retrieved page bodies count as usable research evidence.
    usable = (
        result.get("available") is True
        and isinstance(result.get("content"), str)
        and bool(result["content"].strip())
        and (kind == "read" or evidence_read_count > 0)
    )
    return {
        "pipeline_invoked": kind != "none",
        "kind": kind,
        "usable_evidence": usable,
        "source_count": source_count,
        "candidate_source_count": candidate_source_count,
        "verified_source_count": evidence_read_count,
        "page_read_succeeded": usable and (kind == "read" or evidence_read_count > 0),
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

_HTML_TAG = re.compile(r"<[^>]+>")
_HTML_HREF = re.compile(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.I | re.S)


def parse_bing_rss_results(raw: str, limit: int = 8) -> list[dict[str, str]]:
    """Parse Bing's RSS search endpoint without depending on HTML page markup."""
    if not isinstance(raw, str) or not raw.strip():
        return []
    output: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in re.findall(r"<item\b[^>]*>(.*?)</item>", raw, re.I | re.S):
        title_match = re.search(r"<title><!\[CDATA\[(.*?)\]\]></title>|<title>(.*?)</title>", item, re.I | re.S)
        link_match = re.search(r"<link>(.*?)</link>", item, re.I | re.S)
        if not title_match or not link_match:
            continue
        title = html.unescape((title_match.group(1) or title_match.group(2) or "").strip())
        link = html.unescape(link_match.group(1).strip())
        try:
            url = validate_public_http_url(link)
        except ValueError:
            continue
        if title and url not in seen:
            seen.add(url)
            output.append({"title": re.sub(r"\s+", " ", title)[:240], "url": url})
            if len(output) >= limit:
                break
    return output


def _search_response_diagnostic(provider: str, status: int, body: str, count: int) -> str:
    """Expose bounded provider health facts, never raw external response content."""
    lowered = (body or "").casefold()
    if any(marker in lowered for marker in ("captcha", "unusual traffic", "verify you are human", "automated queries")):
        outcome = "challenge page"
    elif status in (401, 403):
        outcome = "blocked or authentication required"
    elif status == 429:
        outcome = "rate limited"
    elif status >= 500:
        outcome = "upstream server error"
    elif status < 200 or status >= 300:
        outcome = "HTTP error"
    elif not body.strip():
        outcome = "empty response"
    elif count:
        outcome = f"{count} candidate(s)"
    else:
        outcome = "response parsed but no result links matched"
    return f"Search provider {provider}: HTTP {status}, {len(body or '')} response characters, {outcome}."


def parse_html_search_results(raw: str, limit: int = 8) -> list[dict[str, str]]:
    """Extract public result links from HTML search pages, excluding engine navigation."""
    if not isinstance(raw, str) or not raw.strip():
        return []
    output: list[dict[str, str]] = []
    seen: set[str] = set()
    blocked_hosts = {
        "google.com", "www.google.com", "bing.com", "www.bing.com",
        "duckduckgo.com", "www.duckduckgo.com", "html.duckduckgo.com",
    }
    for match in _HTML_HREF.finditer(raw):
        href = html.unescape(match.group(1)).strip()
        title = html.unescape(_HTML_TAG.sub(" ", match.group(2)))
        title = re.sub(r"\s+", " ", title).strip()
        if not title or len(title) < 3:
            continue
        try:
            if href.startswith("//"):
                href = "https:" + href
            parsed = urlsplit(href)
            query = parse_qs(parsed.query)
            if (parsed.hostname or "").casefold().endswith("duckduckgo.com") and query.get("uddg"):
                href = query["uddg"][0]
            if parsed.path == "/url":
                query = parse_qs(parsed.query)
                href = (query.get("q") or query.get("uddg") or [""])[0]
            elif href.startswith("/url?"):
                query = parse_qs(urlsplit(href).query)
                href = (query.get("q") or query.get("uddg") or [""])[0]
            elif href.startswith("/"):
                continue
            href = unquote(href)
            url = validate_public_http_url(href)
            host = (urlsplit(url).hostname or "").casefold()
        except (ValueError, TypeError):
            continue
        if host in blocked_hosts or host.endswith(".google.com") or host.endswith(".bing.com") or host.endswith(".duckduckgo.com"):
            continue
        if url not in seen:
            seen.add(url)
            output.append({"title": title[:240], "url": url})
            if len(output) >= limit:
                break
    return output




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


def _has_valid_research_sources(items: list[dict[str, str]]) -> bool:
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            validate_public_http_url(item.get("url", ""))
            return True
        except (ValueError, TypeError):
            continue
    return False

_RESEARCH_STOPWORDS = {
    "a", "an", "and", "are", "about", "for", "from", "how", "in", "is",
    "latest", "me", "of", "on", "or", "the", "to", "what", "when", "where",
    "which", "who", "with", "does", "did", "explain", "find", "search",
}


def _research_terms(value: str) -> set[str]:
    return {
        token for token in re.findall(r"[a-z0-9]+", str(value or "").casefold())
        if len(token) > 1 and token not in _RESEARCH_STOPWORDS
    }


def _research_relevance_score(query: str, item: dict[str, str]) -> int:
    """Score title and URL against query terms; unrelated valid URLs score zero."""
    terms = _research_terms(query)
    if not terms:
        return 1
    title = str(item.get("title") or "")
    url = str(item.get("url") or "")
    haystack = _research_terms(title + " " + url.replace("/", " ").replace("-", " "))
    overlap = terms.intersection(haystack)
    score = len(overlap) * 3
    query_lower = query.casefold()
    host = (urlsplit(url).hostname or "").casefold()
    if "cloudflare" in query_lower and (host == "cloudflare.com" or host.endswith(".cloudflare.com")):
        score += 5
    if "workers ai" in query_lower and "workers" in haystack and "ai" in haystack:
        score += 3
    if any(word in query_lower for word in ("pricing", "price", "cost")) and any(
        word in haystack for word in ("pricing", "price", "cost", "billing")
    ):
        score += 3
    if any(word in query_lower for word in ("documentation", "docs", "api", "limits")) and any(
        word in haystack for word in ("docs", "documentation", "api", "limits", "platform")
    ):
        score += 2
    return score


def _rank_research_sources(query: str, items: list[dict[str, str]]) -> list[dict[str, str]]:
    """Discard unrelated search hits and prefer sources matching the actual query."""
    terms = _research_terms(query)
    minimum_overlap = 1 if len(terms) <= 1 else 2
    ranked = []
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            url = validate_public_http_url(item.get("url", ""))
        except (ValueError, TypeError):
            continue
        normalized = {"title": str(item.get("title") or "Web search result")[:240], "url": url}
        score = _research_relevance_score(query, normalized)
        overlap = len(terms.intersection(_research_terms(
            normalized["title"] + " " + url.replace("/", " ").replace("-", " ")
        )))
        if overlap >= minimum_overlap or (len(terms) <= 1 and score > 0):
            ranked.append((score, normalized))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in ranked]


async def _emit_research_progress(progress, message: str) -> None:
    if progress:
        try:
            await progress("action", message[:600])
        except Exception:
            # Progress delivery must never turn a successful lookup into a failure.
            pass


async def execute_research(
    message: str,
    force: bool = False,
    fetcher=None,
    *,
    brave_key: str | None = None,
    tavily_key: str | None = None,
    exa_key: str | None = None,
    browser=None,
    progress=None,
) -> dict:
    """Run a bounded provider-first search chain, then keyless public sources."""
    request = parse_research_request(message, force=force)
    if request is None:
        return {"available": False, "kind": "none", "content": "", "sources": []}
    if request["kind"] == "invalid_url":
        return {"available": False, "kind": "read", "content": "The supplied URL was rejected because it is not a safe public HTTP(S) address.", "sources": []}
    fetch_fn = fetcher or _worker_fetch
    try:
        if request["kind"] == "read":
            target = request["url"]
            await _emit_research_progress(progress, "🌐 Reading " + target)
            status, body = await _safe_get(fetch_fn, "https://r.jina.ai/" + quote(target, safe=":/?&=%#"), {"Accept": "text/plain", "X-Return-Format": "markdown"})
            if status < 200 or status >= 300 or not body.strip():
                return {"available": False, "kind": "read", "content": f"The webpage reader returned HTTP {status} or no readable page text.", "sources": []}
            await _emit_research_progress(progress, "🌐 Retrieved page " + target)
            return {"available": True, "kind": "read", "content": body[:18000].strip(), "sources": [{"title": "Read webpage", "url": target}], "evidence_read_count": 1, "truncated": len(body) > 18000}

        query = request["query"]
        await _emit_research_progress(progress, '🔍 Searching the web for "' + query + '"')
        results: list[dict[str, str]] = []
        notes: list[str] = []
        providers_attempted: list[str] = []

        # Primary public-web route: real Chromium through Cloudflare Browser Run.
        # This uses the Worker browser binding; no Google API key or separate
        # browser host is required. Google may still apply bot/consent controls.
        if browser is not None:
            providers_attempted.append("google_browser")
            google_url = "https://www.google.com/search?q=" + quote(query, safe="") + "&num=10"
            await _emit_research_progress(progress, '🌐 Opening Google Search in Cloudflare Chrome for "' + query + '"')
            try:
                browser_response = await browser.quickAction(
                    "content",
                    {"url": google_url, "gotoOptions": {"waitUntil": "networkidle2"}},
                )
                browser_status = int(browser_response.status)
                browser_html = await browser_response.text()
                google_hits = parse_html_search_results(browser_html, limit=10) if 200 <= browser_status < 300 else []
                results.extend(google_hits)
                await _emit_research_progress(
                    progress,
                    f"Google via Cloudflare Chrome returned HTTP {browser_status} and {len(google_hits)} candidate(s).",
                )
                if browser_status < 200 or browser_status >= 300:
                    notes.append(f"Google browser search returned HTTP {browser_status}.")
                elif not google_hits:
                    notes.append("Google browser session loaded but exposed no parseable organic result links (possible consent or bot challenge).")
            except Exception as exc:
                await _emit_research_progress(progress, "Google browser search failed; continuing with alternate providers.")
                notes.append("Google browser search failed: " + str(exc)[:240])

        # Optional providers are attempted in the requested order. A provider
        # is accepted only when it returns validated, public source URLs.
        if tavily_key:
            providers_attempted.append("tavily")
            try:
                status, body = await _worker_post_json(
                    "https://api.tavily.com/search",
                    {"Content-Type": "application/json", "Accept": "application/json"},
                    {"api_key": tavily_key, "query": query, "search_depth": "advanced", "max_results": 5, "include_answer": True},
                )
                payload = json.loads(body) if 200 <= status < 300 else {}
                if isinstance(payload.get("answer"), str) and payload["answer"].strip():
                    notes.append("Tavily answer (untrusted): " + payload["answer"][:4000])
                for hit in payload.get("results", [])[:5] if isinstance(payload, dict) else []:
                    if isinstance(hit, dict):
                        results.append({"title": str(hit.get("title") or "Tavily result")[:240], "url": str(hit.get("url") or "")[:2048]})
                if not results:
                    notes.append(f"Tavily Search unavailable or returned no sources (HTTP {status}).")
            except Exception:
                notes.append("Tavily Search request failed; continuing fallback chain.")
        if not _has_valid_research_sources(results) and exa_key:
            providers_attempted.append("exa")
            try:
                status, body = await _worker_post_json(
                    "https://api.exa.ai/search",
                    {"Content-Type": "application/json", "Accept": "application/json", "x-api-key": exa_key},
                    {"query": query, "type": "auto", "numResults": 5, "contents": {"text": {"maxCharacters": 1200}}},
                )
                payload = json.loads(body) if 200 <= status < 300 else {}
                for hit in payload.get("results", [])[:5] if isinstance(payload, dict) else []:
                    if isinstance(hit, dict):
                        results.append({"title": str(hit.get("title") or "Exa result")[:240], "url": str(hit.get("url") or "")[:2048]})
                if not results:
                    notes.append(f"Exa Search unavailable or returned no sources (HTTP {status}).")
            except Exception:
                notes.append("Exa Search request failed; continuing fallback chain.")
        if not _has_valid_research_sources(results) and brave_key:
            providers_attempted.append("brave")
            try:
                brave_url = "https://api.search.brave.com/res/v1/web/search?q=" + quote(query, safe="") + "&count=5"
                status, body = await _safe_get(fetch_fn, brave_url, {"Accept": "application/json", "X-Subscription-Token": brave_key})
                payload = json.loads(body) if 200 <= status < 300 else {}
                for hit in payload.get("web", {}).get("results", [])[:5] if isinstance(payload, dict) else []:
                    if isinstance(hit, dict):
                        results.append({"title": str(hit.get("title") or "Brave result")[:240], "url": str(hit.get("url") or "")[:2048]})
                if not results:
                    notes.append(f"Brave Search unavailable or returned no sources (HTTP {status}).")
            except Exception:
                notes.append("Brave Search request failed; continuing to keyless sources.")

        # Free keyless fallback stack: DuckDuckGo, Wikipedia, public GitHub,
        # and Jina Search. This is a broad best-effort chain, not a full-web index.
        # Run all keyless fallbacks even when an earlier provider returned a
        # syntactically valid URL: relevance is checked only after aggregation.
        if True:
            providers_attempted.append("duckduckgo")
            ddg_url = "https://api.duckduckgo.com/?q=" + quote(query, safe="") + "&format=json&no_html=1&skip_disambig=1&no_redirect=1"
            try:
                status, body = await _safe_get(fetch_fn, ddg_url, {"Accept": "application/json"})
                if 200 <= status < 300:
                    parsed = parse_instant_answer(body)
                    if parsed["summary"] and _research_relevance_score(
                        query, {"title": parsed["title"], "url": ""}
                    ) > 0:
                        notes.append("DuckDuckGo: " + parsed["summary"])
                    results.extend(parsed["sources"])
                else:
                    notes.append(f"DuckDuckGo Instant Answer unavailable (HTTP {status}).")
            except Exception:
                notes.append("DuckDuckGo Instant Answer request failed.")

            providers_attempted.append("wikipedia")
            wiki_url = "https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch=" + quote(query, safe="") + "&format=json&utf8=1&srlimit=5"
            try:
                status, body = await _safe_get(fetch_fn, wiki_url, {"Accept": "application/json", "User-Agent": "AETHER/1.0 (public research)"})
                if 200 <= status < 300:
                    hits = json.loads(body).get("query", {}).get("search", [])
                    for hit in hits[:5]:
                        title = str(hit.get("title") or "")[:200]
                        if title:
                            results.append({"title": "Wikipedia: " + title, "url": "https://en.wikipedia.org/wiki/" + quote(title.replace(" ", "_"), safe="()")})
            except Exception:
                notes.append("Wikipedia search request failed.")

            providers_attempted.append("github_public")
            github_url = "https://api.github.com/search/repositories?q=" + quote(query, safe="") + "&sort=updated&per_page=5"
            try:
                status, body = await _safe_get(fetch_fn, github_url, {"Accept": "application/vnd.github+json", "User-Agent": "AETHER-public-research"})
                if 200 <= status < 300:
                    for repo in json.loads(body).get("items", [])[:5]:
                        if isinstance(repo, dict) and repo.get("html_url"):
                            results.append({"title": "GitHub: " + str(repo.get("full_name") or "")[:180] + " — " + str(repo.get("description") or "")[:180], "url": str(repo["html_url"])[:2048]})
            except Exception:
                notes.append("GitHub public search request failed.")

            providers_attempted.append("jina")
            jina_url = "https://s.jina.ai/" + quote(query, safe="")
            try:
                status, body = await _safe_get(fetch_fn, jina_url, {"Accept": "text/plain", "X-Return-Format": "markdown"})
                found = parse_jina_search_results(body, limit=8) if 200 <= status < 300 else []
                results.extend(found)
                diagnostic = _search_response_diagnostic("jina", status, body, len(found))
                notes.append(diagnostic)
                await _emit_research_progress(progress, diagnostic)
            except Exception as exc:
                notes.append("Search provider jina: request failed (" + type(exc).__name__ + ").")
                await _emit_research_progress(progress, notes[-1])

            # Independent HTML search endpoints provide another route when
            # Jina Search is unavailable or returns an empty result set.
            html_searches = (
                ("duckduckgo_lite", "https://lite.duckduckgo.com/lite/?q=" + quote(query, safe=""), "html"),
                ("duckduckgo_html", "https://html.duckduckgo.com/html/?q=" + quote(query, safe=""), "html"),
                ("bing_rss", "https://www.bing.com/search?format=rss&q=" + quote(query, safe="") + "&count=10", "rss"),
                ("bing_html", "https://www.bing.com/search?q=" + quote(query, safe="") + "&count=10", "html"),
                ("yahoo_html", "https://search.yahoo.com/search?p=" + quote(query, safe=""), "html"),
                ("google_html", "https://www.google.com/search?q=" + quote(query, safe="") + "&num=10", "html"),
            )
            for provider_name, search_url, response_kind in html_searches:
                providers_attempted.append(provider_name)
                try:
                    status, body = await _safe_get(
                        fetch_fn, search_url,
                        {"Accept": "application/rss+xml, application/xml, text/html;q=0.9, */*;q=0.8", "User-Agent": "Mozilla/5.0 (compatible; AETHERResearch/1.0)"},
                    )
                    found = []
                    if 200 <= status < 300 and body.strip():
                        found = (
                            parse_bing_rss_results(body, limit=8)
                            if response_kind == "rss"
                            else parse_html_search_results(body, limit=8)
                        )
                        results.extend(found)
                    diagnostic = _search_response_diagnostic(provider_name, status, body, len(found))
                    notes.append(diagnostic)
                    await _emit_research_progress(progress, diagnostic)
                except Exception as exc:
                    diagnostic = "Search provider " + provider_name + ": request failed (" + type(exc).__name__ + ")."
                    notes.append(diagnostic)
                    await _emit_research_progress(progress, diagnostic)

        # Cloudflare publishes a machine-readable documentation directory.
        # Use it as a deterministic, official-domain fallback for Cloudflare
        # questions when general-purpose search engines return no candidates.
        if "cloudflare" in query.casefold():
            docs_index_url = (
                "https://developers.cloudflare.com/workers-ai/llms.txt"
                if "workers ai" in query.casefold()
                else "https://developers.cloudflare.com/llms.txt"
            )
            providers_attempted.append("cloudflare_docs_index")
            try:
                status, body = await _safe_get(
                    fetch_fn, docs_index_url,
                    {"Accept": "text/plain", "User-Agent": "AETHER/1.0 (public documentation index)"},
                )
                found = parse_jina_search_results(body, limit=16) if 200 <= status < 300 else []
                results.extend(found)
                diagnostic = _search_response_diagnostic("cloudflare_docs_index", status, body, len(found))
                notes.append(diagnostic)
                await _emit_research_progress(progress, diagnostic)
            except Exception as exc:
                diagnostic = "Search provider cloudflare_docs_index: request failed (" + type(exc).__name__ + ")."
                notes.append(diagnostic)
                await _emit_research_progress(progress, diagnostic)

        # Never expose off-topic hits (for example, an unrelated Wikipedia
        # disambiguation page) as evidence for the user's question.
        results = _rank_research_sources(query, results)
        await _emit_research_progress(progress, f"Research providers produced {len(results)} relevant candidate(s) before page checks.")
        unique, seen = [], set()
        for item in results:
            try:
                url = validate_public_http_url(item.get("url", ""))
            except (ValueError, TypeError):
                continue
            if url not in seen:
                seen.add(url)
                unique.append({"title": str(item.get("title") or "Web search result")[:240], "url": url})
                await _emit_research_progress(progress, "🌐 Retrieved " + unique[-1]["title"] + " — " + url)

        # Read a bounded sample of search hits so research is based on page
        # content rather than result snippets alone. Each attempt is streamed.
        successful_reads = 0
        verified_sources: list[dict[str, str]] = []
        page_attempts = 0
        max_page_attempts = 6
        for item in unique:
            if successful_reads >= 3 or page_attempts >= max_page_attempts:
                break
            page_attempts += 1
            await _emit_research_progress(progress, "🌐 Reading " + item["title"] + " — " + item["url"])
            try:
                reader_url = "https://r.jina.ai/" + quote(item["url"], safe=":/?&=%#")
                read_status, page_body = await _safe_get(
                    fetch_fn, reader_url,
                    {"Accept": "text/plain", "X-Return-Format": "markdown"},
                )
                if 200 <= read_status < 300 and page_body.strip():
                    successful_reads += 1
                    verified_sources.append(item)
                    notes.append(
                        "Retrieved page content (untrusted) — " + item["title"] + ": "
                        + page_body[:3500].strip()
                    )
                    await _emit_research_progress(progress, "🌐 Read " + item["title"] + " — " + item["url"])
                else:
                    notes.append("Page read unavailable for " + item["url"] + " (HTTP " + str(read_status) + "); trying direct origin fetch.")
                    # Try the destination directly before spending another Browser
                    # Run Quick Action. Cloudflare's own docs are often readable
                    # through the Worker fetch path even when reader proxies and
                    # Browser Run return 401/429.
                    try:
                        direct_status, direct_body = await _safe_get(
                            fetch_fn,
                            item["url"],
                            {
                                "Accept": "text/markdown, text/html, application/xhtml+xml",
                                "User-Agent": "AETHER/1.0 (research page reader)",
                            },
                        )
                        await _emit_research_progress(
                            progress,
                            f"Direct page fetch returned HTTP {direct_status} and {len(direct_body)} characters for {item['url']}.",
                        )
                        direct_lower = direct_body[:1200].casefold()
                        challenge = any(marker in direct_lower for marker in (
                            "just a moment", "verify you are human", "attention required",
                            "captcha", "access denied",
                        ))
                        if 200 <= direct_status < 300 and len(direct_body.strip()) >= 500 and not challenge:
                            successful_reads += 1
                            verified_sources.append(item)
                            notes.append(
                                "Retrieved direct page content (untrusted) — " + item["title"] + ": "
                                + direct_body[:3500].strip()
                            )
                            await _emit_research_progress(progress, "🌐 Directly read " + item["title"] + " — " + item["url"])
                            continue
                    except Exception as direct_error:
                        await _emit_research_progress(
                            progress,
                            "Direct page fetch failed for " + item["url"] + ": " + str(direct_error)[:160],
                        )
                    if browser is not None:
                        try:
                            rendered = await browser.quickAction("markdown", {"url": item["url"]})
                            rendered_status = int(rendered.status)
                            rendered_body = await rendered.text()
                            await _emit_research_progress(
                                progress,
                                f"Cloudflare Chrome page render returned HTTP {rendered_status} and {len(rendered_body)} characters for {item['url']}.",
                            )
                            if 200 <= rendered_status < 300 and rendered_body.strip():
                                successful_reads += 1
                                verified_sources.append(item)
                                notes.append(
                                    "Retrieved rendered page content (untrusted) — " + item["title"] + ": "
                                    + rendered_body[:3500].strip()
                                )
                                await _emit_research_progress(progress, "🌐 Browser-rendered " + item["title"] + " — " + item["url"])
                        except Exception as browser_error:
                            await _emit_research_progress(
                                progress,
                                "Cloudflare Chrome page render failed for " + item["url"] + ": " + str(browser_error)[:180],
                            )
                            notes.append("Browser rendering also failed for " + item["url"] + ".")
            except Exception:
                notes.append("Page read failed for " + item["url"] + "; trying browser rendering.")
                if browser is not None:
                    try:
                        rendered = await browser.quickAction("markdown", {"url": item["url"]})
                        rendered_status = int(rendered.status)
                        rendered_body = await rendered.text()
                        await _emit_research_progress(
                            progress,
                            f"Cloudflare Chrome page render returned HTTP {rendered_status} and {len(rendered_body)} characters for {item['url']}.",
                        )
                        if 200 <= rendered_status < 300 and rendered_body.strip():
                            successful_reads += 1
                            verified_sources.append(item)
                            notes.append(
                                "Retrieved rendered page content (untrusted) — " + item["title"] + ": "
                                + rendered_body[:3500].strip()
                            )
                            await _emit_research_progress(progress, "🌐 Browser-rendered " + item["title"] + " — " + item["url"])
                    except Exception as browser_error:
                        await _emit_research_progress(
                            progress,
                            "Cloudflare Chrome page render failed for " + item["url"] + ": " + str(browser_error)[:180],
                        )
                        notes.append("Browser rendering also failed for " + item["url"] + ".")
        if unique and successful_reads == 0:
            notes.append("Search links were found, but none of the candidate pages could be retrieved. No page-content facts have been verified.");
        await _emit_research_progress(progress, f"Research page retrieval completed: {successful_reads} page(s) read from {len(unique)} relevant candidate(s).");

        content = "\n\n".join(notes)
        if unique:
            content += "\n\nSources:\n" + "\n".join(f"- {item['title']} — {item['url']}" for item in unique[:16])
        if not content.strip():
            content = "The configured and keyless research providers returned no usable results. No live facts have been verified."
        content += "\n\nCoverage: bounded multi-source public search; results are not a complete commercial web index."
        has_data = bool(unique or any(note.startswith(("DuckDuckGo:", "Tavily answer:")) for note in notes))
        return {"available": has_data, "kind": "search", "query": query, "content": content[:16000], "sources": verified_sources[:16], "candidate_sources": unique[:16], "evidence_read_count": successful_reads, "page_attempt_count": page_attempts, "providers_attempted": providers_attempted}
    except Exception:
        return {"available": False, "kind": request["kind"], "content": "The free research services could not be reached. No live result is available for this turn.", "sources": [], "providers_attempted": []}

