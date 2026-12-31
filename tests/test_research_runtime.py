from pathlib import Path
import json
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "cloudflare" / "src"))

from research_runtime import (
    execute_research,
    parse_instant_answer,
    parse_research_request,
    validate_public_http_url,
    should_auto_research,
    should_explicit_research,
    research_provenance,
)


class ResearchRuntimeTests(unittest.IsolatedAsyncioTestCase):

    def test_search_candidate_links_are_not_misreported_as_verified_evidence(self):
        provenance = research_provenance({
            "available": True,
            "kind": "search",
            "content": "Sources:\\n- Cloudflare pricing — https://developers.cloudflare.com/workers-ai/platform/pricing/",
            "sources": [],
            "candidate_sources": [{"title": "Cloudflare pricing", "url": "https://developers.cloudflare.com/workers-ai/platform/pricing/"}],
            "evidence_read_count": 0,
        })
        self.assertFalse(provenance["usable_evidence"])
        self.assertFalse(provenance["page_read_succeeded"])
        self.assertEqual(provenance["source_count"], 0)
        self.assertEqual(provenance["candidate_source_count"], 1)
        self.assertEqual(provenance["verified_source_count"], 0)

    def test_successfully_read_search_page_counts_as_verified_evidence(self):
        provenance = research_provenance({
            "available": True,
            "kind": "search",
            "content": "Retrieved page content: current pricing details.",
            "sources": [{"title": "Cloudflare pricing", "url": "https://developers.cloudflare.com/workers-ai/platform/pricing/"}],
            "evidence_read_count": 1,
        })
        self.assertTrue(provenance["usable_evidence"])
        self.assertTrue(provenance["page_read_succeeded"])
        self.assertEqual(provenance["verified_source_count"], 1)

    def test_live_research_auto_enables_for_external_fact_questions(self):
        self.assertTrue(should_auto_research("What are the latest Cloudflare D1 limits?"))
        self.assertTrue(should_auto_research("PostgreSQL vs SQLite differences"))
        self.assertTrue(should_auto_research("Compare current Vercel pricing"))
        self.assertFalse(should_auto_research("You good?"))
        self.assertFalse(should_auto_research("Tell me a short bedtime story"))
        self.assertTrue(should_auto_research("Who is the current president of France?"))
        self.assertTrue(should_auto_research("Find a tutorial for Cloudflare Workers"))
        self.assertFalse(should_auto_research("What is 12 * 8?"))

    def test_explicit_search_request_extracts_query(self):
        request = parse_research_request("Research the web for Cloudflare D1 free limits")
        self.assertEqual(request, {"kind": "search", "query": "Cloudflare D1 free limits"})

    def test_forced_research_request_extracts_a_query(self):
        request = parse_research_request("Explain D1 migrations", force=True)
        self.assertEqual(request, {"kind": "search", "query": "Explain D1 migrations"})

    def test_explicit_research_detection_covers_search_and_page_read_requests(self):
        self.assertTrue(should_explicit_research("Search the web for AETHER capabilities"))
        self.assertTrue(should_explicit_research("Please search online about Cloudflare Workers"))
        self.assertTrue(should_explicit_research("Open https://example.com/docs"))
        self.assertTrue(should_explicit_research("Summarize this page https://example.com/guide"))
        self.assertFalse(should_explicit_research("Tell me what you know about AETHER"))
        self.assertFalse(should_explicit_research("You good?"))

    def test_research_provenance_distinguishes_pipeline_from_usable_evidence(self):
        self.assertEqual(
            research_provenance(None),
            {
                "pipeline_invoked": False,
                "kind": "none",
                "usable_evidence": False,
                "source_count": 0,
                "page_read_succeeded": False,
            },
        )
        unavailable = research_provenance({
            "available": False, "kind": "search",
            "content": "No results", "sources": [],
        })
        self.assertTrue(unavailable["pipeline_invoked"])
        self.assertFalse(unavailable["usable_evidence"])
        self.assertEqual(unavailable["source_count"], 0)
        self.assertFalse(unavailable["page_read_succeeded"])

        page = research_provenance({
            "available": True, "kind": "read",
            "content": "# Retrieved page", "sources": [{"url": "https://example.com/guide"}],
        })
        self.assertTrue(page["pipeline_invoked"])
        self.assertTrue(page["usable_evidence"])
        self.assertEqual(page["source_count"], 1)
        self.assertTrue(page["page_read_succeeded"])

    def test_read_request_accepts_public_https_url(self):
        request = parse_research_request("Read this page https://example.com/docs")
        self.assertEqual(request, {"kind": "read", "url": "https://example.com/docs"})

    def test_private_and_credential_urls_are_rejected(self):
        for url in ("http://127.0.0.1/admin", "http://localhost/", "http://192.168.1.1/", "https://user:pass@example.com/"):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    validate_public_http_url(url)

    def test_instant_answer_parser_returns_source_links(self):
        payload = {
            "Heading": "Example topic",
            "AbstractText": "A short verified answer.",
            "AbstractURL": "https://example.com/topic",
            "RelatedTopics": [{"Text": "Related page", "FirstURL": "https://example.com/related"}],
        }
        result = parse_instant_answer(json.dumps(payload))
        self.assertEqual(result["title"], "Example topic")
        self.assertIn("verified answer", result["summary"])
        self.assertEqual(len(result["sources"]), 2)

    async def test_google_browser_run_is_primary_search_and_returns_sources(self):
        class FakeResponse:
            def __init__(self, status, body):
                self.status = status
                self._body = body

            async def text(self):
                return self._body

        class FakeBrowser:
            def __init__(self):
                self.calls = []

            async def quickAction(self, action, options):
                self.calls.append((action, options))
                if action == "content":
                    return FakeResponse(
                        200,
                        '<a href="https://developers.cloudflare.com/workers-ai/platform/pricing/">'
                        '<h3>Cloudflare Workers AI pricing</h3></a>',
                    )
                if action == "markdown":
                    return FakeResponse(200, "# Workers AI pricing\\nOfficial pricing page content.")
                return FakeResponse(404, "")

        async def fake_fetch(url, headers):
            if "api.duckduckgo.com" in url:
                return 200, json.dumps({})
            if "wikipedia.org" in url:
                return 200, json.dumps({"query": {"search": []}})
            if "api.github.com" in url:
                return 200, json.dumps({"items": []})
            if "s.jina.ai" in url:
                return 503, "unavailable"
            if "r.jina.ai/" in url:
                return 503, "reader unavailable"
            return 404, "not found"

        browser = FakeBrowser()
        result = await execute_research(
            "Search the web for Cloudflare Workers AI pricing",
            fetcher=fake_fetch,
            browser=browser,
        )
        self.assertTrue(browser.calls)
        self.assertEqual(browser.calls[0][0], "content")
        self.assertIn("www.google.com/search?q=", browser.calls[0][1]["url"])
        self.assertIn("google_browser", result["providers_attempted"])
        self.assertTrue(result["available"])
        self.assertIn(
            "https://developers.cloudflare.com/workers-ai/platform/pricing/",
            [source["url"] for source in result["sources"]],
        )
        self.assertIn("Official pricing page content", result["content"])

    async def test_search_executes_without_api_key_and_returns_sources(self):
        async def fake_fetch(url, headers):
            if "api.duckduckgo.com" in url:
                self.assertEqual(headers.get("Accept"), "application/json")
                payload = {
                    "Heading": "D1",
                    "AbstractText": "D1 is a serverless SQL database.",
                    "AbstractURL": "https://developers.cloudflare.com/d1/",
                    "RelatedTopics": [],
                }
                return 200, json.dumps(payload)
            if "wikipedia.org" in url:
                return 200, json.dumps({"query": {"search": []}})
            if "api.github.com" in url:
                return 200, json.dumps({"items": []})
            if "s.jina.ai" in url:
                return 200, "Live web result for D1"
            return 404, "not found"

        result = await execute_research("Search the web for Cloudflare D1", fetcher=fake_fetch)
        self.assertTrue(result["available"])
        self.assertEqual(result["kind"], "search")
        self.assertIn("developers.cloudflare.com", result["content"])

    async def test_unrelated_fallback_hits_are_discarded_and_jina_still_runs(self):
        from research_runtime import _rank_research_sources

        unrelated = [
            {"title": "Internet of Things", "url": "https://en.wikipedia.org/wiki/Internet_of_things"},
        ]
        self.assertEqual(_rank_research_sources("Cloudflare Workers AI pricing", unrelated), [])

        calls = []
        async def fake_fetch(url, headers):
            calls.append(url)
            if "api.duckduckgo.com" in url:
                payload = {
                    "Heading": "Internet of Things",
                    "AbstractText": "A general overview of connected devices.",
                    "AbstractURL": "https://en.wikipedia.org/wiki/Internet_of_things",
                    "RelatedTopics": [],
                }
                return 200, json.dumps(payload)
            if "wikipedia.org/w/api.php" in url:
                return 200, json.dumps({"query": {"search": [{"title": "Internet of Things"}]}})
            if "api.github.com" in url:
                return 200, json.dumps({"items": []})
            if "s.jina.ai" in url:
                return 200, "[Official Workers AI pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/)"
            if "r.jina.ai" in url:
                return 200, "# Workers AI pricing\\nOfficial pricing details."
            return 404, "not found"

        result = await execute_research(
            "Search the web for Cloudflare Workers AI pricing", fetcher=fake_fetch
        )
        self.assertIn("s.jina.ai", "\\n".join(calls))
        self.assertTrue(result["available"])
        self.assertEqual(
            [source["url"] for source in result["sources"]],
            ["https://developers.cloudflare.com/workers-ai/platform/pricing/"],
        )
        self.assertNotIn("Internet of Things", result["content"])

    async def test_page_reader_skips_unreadable_hits_and_tries_later_sources(self):
        calls = []
        async def fake_fetch(url, headers):
            calls.append(url)
            if "api.duckduckgo.com" in url:
                return 200, json.dumps({"RelatedTopics": []})
            if "wikipedia.org/w/api.php" in url:
                return 200, json.dumps({"query": {"search": []}})
            if "api.github.com" in url:
                return 200, json.dumps({"items": []})
            if "s.jina.ai" in url:
                return 200, "\\n".join([
                    "[Cloudflare Workers AI pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/)",
                    "[Cloudflare Workers AI docs](https://developers.cloudflare.com/workers-ai/)",
                    "[Cloudflare Workers AI limits](https://developers.cloudflare.com/workers-ai/platform/limits/)",
                    "[Cloudflare Workers AI overview](https://developers.cloudflare.com/workers-ai/)",
                ])
            if "r.jina.ai/" in url:
                if "pricing/" in url:
                    return 503, "temporarily unavailable"
                return 200, "# Cloudflare Workers AI\\nRetrieved source text."
            return 404, "not found"

        result = await execute_research(
            "Search the web for Cloudflare Workers AI pricing", fetcher=fake_fetch
        )
        reader_calls = [url for url in calls if "r.jina.ai/" in url]
        self.assertGreaterEqual(len(reader_calls), 2)
        self.assertTrue(result["available"])
        self.assertIn("Retrieved page content", result["content"])

    async def test_direct_origin_fetch_recovers_when_jina_reader_is_rate_limited(self):
        target = "https://developers.cloudflare.com/workers-ai/platform/pricing/"
        page = "# Workers AI pricing\\n" + ("Official pricing details and billing information. " * 30)

        async def fake_fetch(url, headers):
            if "api.duckduckgo.com" in url:
                return 200, json.dumps({})
            if "wikipedia.org" in url:
                return 200, json.dumps({"query": {"search": []}})
            if "api.github.com" in url:
                return 200, json.dumps({"items": []})
            if "s.jina.ai" in url:
                return 200, "[Cloudflare Workers AI pricing](" + target + ")"
            if "r.jina.ai/" in url:
                return 429, "rate limited"
            if url == target:
                return 200, page
            return 404, "not found"

        result = await execute_research(
            "Search the web for Cloudflare Workers AI pricing",
            fetcher=fake_fetch,
        )
        self.assertEqual([item["url"] for item in result["sources"]], [target])
        self.assertIn("Retrieved direct page content", result["content"])
        self.assertGreaterEqual(result["evidence_read_count"], 1)

    async def test_relevance_filter_rejects_unrelated_topics(self):
        from research_runtime import _rank_research_sources

        sources = [
            {"title": "Internet of Things", "url": "https://en.wikipedia.org/wiki/Internet_of_things"},
            {"title": "Workers AI pricing", "url": "https://developers.cloudflare.com/workers-ai/platform/pricing/"},
        ]
        ranked = _rank_research_sources("Cloudflare Workers AI pricing", sources)
        self.assertEqual(len(ranked), 1)
        self.assertIn("cloudflare.com", ranked[0]["url"])

    async def test_jina_search_results_are_extracted_as_citable_sources(self):
        from research_runtime import parse_jina_search_results

        raw = (
            "## Official documentation\\n"
            "[Workers AI pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/)\\n"
            "Other result: https://example.com/article\\n"
            "Unsafe result: http://127.0.0.1/private"
        )
        sources = parse_jina_search_results(raw)
        self.assertEqual(len(sources), 2)
        self.assertEqual(sources[0]["title"], "Workers AI pricing")
        self.assertEqual(
            sources[0]["url"],
            "https://developers.cloudflare.com/workers-ai/platform/pricing/",
        )
        self.assertEqual(sources[1]["url"], "https://example.com/article")

    async def test_jina_search_urls_flow_into_research_source_registry(self):
        async def fake_fetch(url, headers):
            if "api.duckduckgo.com" in url:
                return 200, json.dumps({})
            if "wikipedia.org" in url:
                return 200, json.dumps({"query": {"search": []}})
            if "api.github.com" in url:
                return 200, json.dumps({"items": []})
            if "s.jina.ai" in url:
                return 200, "[Official pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/)"
            return 404, "not found"

        result = await execute_research("Search the web for Workers AI pricing", fetcher=fake_fetch)
        self.assertTrue(result["available"])
        self.assertEqual(result["sources"], [])
        self.assertIn(
            "https://developers.cloudflare.com/workers-ai/platform/pricing/",
            [item["url"] for item in result["candidate_sources"]],
        )

    async def test_search_streams_actual_query_and_retrieved_source_events(self):
        events = []

        async def progress(kind, message):
            events.append((kind, message))

        async def fake_fetch(url, headers):
            if "api.duckduckgo.com" in url:
                return 200, json.dumps({})
            if "wikipedia.org" in url:
                return 200, json.dumps({"query": {"search": []}})
            if "api.github.com" in url:
                return 200, json.dumps({"items": []})
            if "s.jina.ai" in url:
                return 200, "[Cloudflare pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/)"
            if "r.jina.ai" in url:
                return 200, "# Cloudflare Workers AI pricing\\nRetrieved official page text."
            return 404, "not found"

        result = await execute_research(
            "Search the web for Cloudflare Workers AI pricing",
            fetcher=fake_fetch, progress=progress,
        )
        self.assertTrue(result["available"])
        self.assertTrue(any('Searching the web for "Cloudflare Workers AI pricing"' in item[1] for item in events))
        self.assertTrue(any("Cloudflare pricing" in item[1] and "https://developers.cloudflare.com/" in item[1] for item in events))
        self.assertTrue(any("Reading Cloudflare pricing" in item[1] for item in events))
        self.assertTrue(any("Read Cloudflare pricing" in item[1] for item in events))
        self.assertIn("Retrieved official page text", result["content"])

    async def test_reader_uses_jina_and_returns_page_source(self):
        async def fake_fetch(url, headers):
            self.assertTrue(url.startswith("https://r.jina.ai/https://example.com/guide"))
            return 200, "# Guide\\nPage content"

        result = await execute_research("Read https://example.com/guide", fetcher=fake_fetch)
        self.assertTrue(result["available"])
        self.assertEqual(result["kind"], "read")
        self.assertIn("Page content", result["content"])
        self.assertEqual(result["sources"][0]["url"], "https://example.com/guide")

    async def test_cloudflare_questions_use_official_docs_index_fallback(self):
        calls = []

        async def fake_fetch(url, headers):
            calls.append(url)
            if "api.duckduckgo.com" in url:
                return 200, json.dumps({})
            if "wikipedia.org/w/api.php" in url:
                return 200, json.dumps({"query": {"search": []}})
            if "api.github.com" in url:
                return 200, json.dumps({"items": []})
            if "s.jina.ai" in url:
                return 401, "Authentication required"
            if "developers.cloudflare.com/workers-ai/llms.txt" in url:
                return 200, (
                    "# Workers AI\\n"
                    "[Pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/index.md): "
                    "Workers AI pricing is based on Neurons.\\n"
                )
            if "r.jina.ai/" in url:
                return 200, "# Pricing\\n10,000 free Neurons per day."
            return 404, "not found"

        result = await execute_research(
            "What is the latest Cloudflare Workers AI pricing? Include free-tier limits",
            force=True,
            fetcher=fake_fetch,
        )
        self.assertIn(
            "https://developers.cloudflare.com/workers-ai/llms.txt",
            calls,
        )
        self.assertTrue(result["available"])
        self.assertIn("cloudflare_docs_index", result["providers_attempted"])
        self.assertIn(
            "https://developers.cloudflare.com/workers-ai/platform/pricing/index.md",
            [item["url"] for item in result["sources"]],
        )
        self.assertIn("10,000 free Neurons", result["content"])

    async def test_bing_rss_parser_extracts_public_results(self):
        from research_runtime import parse_bing_rss_results

        raw = """<?xml version="1.0"?>
        <rss><channel>
          <item><title>Cloudflare Workers AI pricing</title>
          <link>https://developers.cloudflare.com/workers-ai/platform/pricing/</link></item>
          <item><title>Search settings</title><link>https://www.bing.com/preferences</link></item>
        </channel></rss>"""
        results = parse_bing_rss_results(raw)
        self.assertEqual(len(results), 2)
        self.assertEqual(
            results[0]["url"],
            "https://developers.cloudflare.com/workers-ai/platform/pricing/",
        )

    async def test_search_provider_diagnostics_identify_auth_and_challenge_responses(self):
        from research_runtime import _search_response_diagnostic

        self.assertIn("HTTP 401", _search_response_diagnostic("jina", 401, "Unauthorized", 0))
        self.assertIn("challenge page", _search_response_diagnostic("bing", 200, "Please verify you are human", 0))
        self.assertIn("rate limited", _search_response_diagnostic("ddg", 429, "Too many requests", 0))

    async def test_html_search_result_parser_extracts_redirected_public_links(self):
        from research_runtime import parse_html_search_results

        raw = (
            '<a href="/url?q=https%3A%2F%2Fdevelopers.cloudflare.com%2Fworkers-ai%2Fplatform%2Fpricing%2F">'
            '<h3>Cloudflare Workers AI pricing</h3></a>'
            '<a href="https://www.google.com/preferences">Settings</a>'
        )
        results = parse_html_search_results(raw)
        self.assertEqual(len(results), 1)
        self.assertEqual(
            results[0]["url"],
            "https://developers.cloudflare.com/workers-ai/platform/pricing/",
        )

    async def test_html_fallback_search_runs_when_jina_returns_no_sources(self):
        calls = []

        async def fake_fetch(url, headers):
            calls.append(url)
            if "api.duckduckgo.com" in url:
                return 200, json.dumps({})
            if "wikipedia.org/w/api.php" in url:
                return 200, json.dumps({"query": {"search": []}})
            if "api.github.com" in url:
                return 200, json.dumps({"items": []})
            if "s.jina.ai" in url:
                return 503, "unavailable"
            if "html.duckduckgo.com/html/" in url:
                return 200, (
                    '<a href="https://developers.cloudflare.com/workers-ai/platform/pricing/">'
                    '<h3>Cloudflare Workers AI pricing</h3></a>'
                )
            if "r.jina.ai/" in url:
                return 200, "# Workers AI pricing\\nRetrieved official pricing details."
            return 404, "not found"

        result = await execute_research(
            "Search the web for Cloudflare Workers AI pricing", fetcher=fake_fetch
        )
        self.assertIn("html.duckduckgo.com/html/", "\\n".join(calls))
        self.assertTrue(result["available"])
        self.assertIn(
            "https://developers.cloudflare.com/workers-ai/platform/pricing/",
            [source["url"] for source in result["sources"]],
        )
        self.assertIn("Retrieved official pricing details", result["content"])
        self.assertIn("duckduckgo_html", result["providers_attempted"])

    async def test_upstream_failure_is_reported_without_fabricating_results(self):
        async def fake_fetch(url, headers):
            return 503, "unavailable"

        result = await execute_research("Research the web for unavailable topic", fetcher=fake_fetch)
        self.assertFalse(result["available"])
        self.assertIn("HTTP 503", result["content"])



    async def test_citation_sanitizer_keeps_only_exact_retrieved_source_urls(self):
        from research_runtime import sanitize_research_citations

        trusted = "https://developers.cloudflare.com/d1/"
        answer = (
            f"Verified source: [Cloudflare D1]({trusted}). "
            "[Invented page](https://example.invalid/fake) "
            "and https://made-up.example/stats."
        )
        cleaned, removed = sanitize_research_citations(
            answer, {"available": True, "sources": [{"title": "D1 docs", "url": trusted}]}
        )
        self.assertIn(f"[Cloudflare D1]({trusted})", cleaned)
        self.assertNotIn("https://example.invalid/fake", cleaned)
        self.assertNotIn("https://made-up.example/stats", cleaned)
        self.assertIn("Invented page", cleaned)
        self.assertEqual(removed, 2)

    async def test_citation_sanitizer_removes_all_links_when_research_is_unavailable(self):
        from research_runtime import sanitize_research_citations

        cleaned, removed = sanitize_research_citations(
            "No source [claim](https://example.com/) or https://example.org/.",
            {"available": False, "sources": []},
        )
        self.assertNotIn("https://example.com/", cleaned)
        self.assertNotIn("https://example.org/", cleaned)
        self.assertEqual(removed, 2)

    async def test_citation_sanitizer_rejects_private_or_malformed_source_urls(self):
        from research_runtime import sanitize_research_citations

        cleaned, removed = sanitize_research_citations(
            "[Private](http://127.0.0.1/admin)",
            {"available": True, "sources": [{"url": "http://127.0.0.1/admin"}]},
        )
        self.assertNotIn("http://127.0.0.1", cleaned)
        self.assertEqual(removed, 1)

    async def test_failed_page_read_does_not_trust_requested_url_as_citation(self):
        from research_runtime import sanitize_research_citations

        cleaned, removed = sanitize_research_citations(
            "[Requested page](https://example.com/unavailable)",
            {
                "available": False,
                "kind": "read",
                "sources": [{"title": "Requested webpage", "url": "https://example.com/unavailable"}],
            },
        )
        self.assertEqual(cleaned, "Requested page")
        self.assertEqual(removed, 1)


class ResearchChatContractTests(unittest.TestCase):
    def test_global_assistant_policy_requires_evidence_and_uncertainty(self):
        main = (ROOT / "cloudflare" / "src" / "main.py").read_text()
        self.assertIn("do not invent names, dates, statistics, quotations, URLs, sources", main)
        self.assertIn("say that it is unknown or unverified", main)
        self.assertIn("Separate verified facts from inference and estimates", main)
        self.assertIn("unless the corresponding tool or trusted server context actually supplied that evidence", main)
        self.assertIn("disclose the conflict", main)

    def test_chat_research_is_automatic_without_a_search_toggle(self):
        main = (ROOT / "cloudflare" / "src" / "main.py").read_text()
        client = (ROOT / "cloudflare" / "public" / "static" / "app.js").read_text()
        self.assertIn("research_enabled: bool = True", main)
        self.assertIn("execute_research(", main)
        self.assertIn("research_enabled: true", client)
        self.assertNotIn("search-toggle", client)
        self.assertNotIn("searchEnabled", client)
        self.assertIn("and should_auto_research(payload.message)", main)
        self.assertNotIn("and payload.research_enabled", main)
        self.assertNotIn("Search</span>", (ROOT / "cloudflare" / "public" / "index.html").read_text())
        self.assertIn("api.duckduckgo.com", (ROOT / "cloudflare" / "src" / "research_runtime.py").read_text())
        self.assertIn("https://r.jina.ai/", (ROOT / "cloudflare" / "src" / "research_runtime.py").read_text())
        self.assertIn("should_explicit_research(payload.message)", main)
        self.assertIn("execution provenance is generated by the server", main)
        self.assertIn("page_read_succeeded", main)
        self.assertIn("if not final_research_provenance.get(\"usable_evidence\")", main)
        self.assertIn("I therefore won't guess current prices", main)


if __name__ == "__main__":
    unittest.main()
