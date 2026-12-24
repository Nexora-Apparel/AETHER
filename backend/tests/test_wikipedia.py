import unittest
from urllib.parse import parse_qs, urlparse

from backend.app.models.contracts import ToolCall
from backend.app.tools.policy import AuthorizationContext
from backend.app.tools.registry import ModelToolExecutionStatus, ModelToolRegistry
from backend.app.tools.wikipedia import (
    WikipediaSearchClient,
    WikipediaSearchError,
    register_public_research_tool,
)


class FakeWikipediaTransport:
    def __init__(self, payload=None, error=None):
        self.payload = payload or {}
        self.error = error
        self.calls = []

    async def get_json(self, url, *, headers, timeout_seconds):
        self.calls.append((url, headers, timeout_seconds))
        if self.error:
            raise self.error
        return self.payload


class WikipediaSearchTests(unittest.IsolatedAsyncioTestCase):
    async def test_search_uses_fixed_wikipedia_api_and_cleans_html_snippets(self):
        transport = FakeWikipediaTransport({
            "query": {
                "search": [{
                    "title": "Artificial intelligence",
                    "snippet": "A <span>field</span> of <b>computer science</b> &amp; engineering.",
                }]
            }
        })
        client = WikipediaSearchClient(transport=transport)
        results = await client.search("artificial intelligence", 3)
        self.assertEqual(len(results), 1)
        self.assertEqual(
            results[0]["snippet"],
            "A field of computer science & engineering.",
        )
        self.assertTrue(results[0]["url"].startswith(
            "https://en.wikipedia.org/wiki/Artificial_intelligence"
        ))
        parsed = urlparse(transport.calls[0][0])
        self.assertEqual(parsed.netloc, "en.wikipedia.org")
        self.assertEqual(
            parse_qs(parsed.query)["srsearch"],
            ["artificial intelligence"],
        )

    async def test_search_rejects_invalid_query_and_limit(self):
        client = WikipediaSearchClient(transport=FakeWikipediaTransport())
        with self.assertRaises(ValueError):
            await client.search("x")
        with self.assertRaises(ValueError):
            await client.search("public topic", 6)

    async def test_malformed_provider_payload_fails_closed(self):
        client = WikipediaSearchClient(transport=FakeWikipediaTransport({"query": {}}))
        with self.assertRaises(WikipediaSearchError):
            await client.search("public topic")

    async def test_tool_refuses_non_public_task_without_network_call(self):
        transport = FakeWikipediaTransport({
            "query": {"search": [{"title": "Example", "snippet": "Public article"}]}
        })
        registry = ModelToolRegistry()
        register_public_research_tool(registry, transport=transport)
        result = await registry.execute(
            ToolCall("call-private", "wikipedia_search", {"query": "private matter"}),
            authorization=AuthorizationContext(),
            task_id="task-1",
            owner_id="owner-1",
            data_class="confidential",
        )
        self.assertEqual(result.status, ModelToolExecutionStatus.SUCCEEDED)
        self.assertIn("restricted to explicitly public", result.content)
        self.assertEqual(transport.calls, [])

    async def test_public_task_receives_search_results_and_data_class_context(self):
        transport = FakeWikipediaTransport({
            "query": {
                "search": [{
                    "title": "Open source software",
                    "snippet": "Software with publicly available source code.",
                }]
            }
        })
        registry = ModelToolRegistry()
        register_public_research_tool(registry, transport=transport)
        result = await registry.execute(
            ToolCall("call-public", "wikipedia_search", {"query": "open source software"}),
            authorization=AuthorizationContext(),
            task_id="task-2",
            owner_id="owner-1",
            data_class="public",
        )
        self.assertEqual(result.status, ModelToolExecutionStatus.SUCCEEDED)
        self.assertIn("Open source software", result.content)
        self.assertEqual(len(transport.calls), 1)


if __name__ == "__main__":
    unittest.main()
