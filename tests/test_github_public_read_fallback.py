from __future__ import annotations

import asyncio
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "cloudflare/src"))

from self_improvement import GitHubWorkspace


class _Response:
    def __init__(self, status: int, payload: str):
        self.status = status
        self.ok = 200 <= status < 300
        self.payload = payload

    async def text(self):
        return self.payload

    def clone(self):
        return self


class PublicReadFallbackTests(unittest.TestCase):
    def test_get_retries_without_pat_after_permission_403(self):
        calls = []
        responses = [
            _Response(403, '{"message":"Resource not accessible by personal access token"}'),
            _Response(200, '{"default_branch":"main"}'),
        ]

        async def fake_fetch(url, options):
            calls.append(options)
            return responses.pop(0)

        js = types.ModuleType("js")
        js.Object = types.SimpleNamespace(fromEntries=lambda value: value)
        js.fetch = fake_fetch
        pyodide = types.ModuleType("pyodide")
        ffi = types.ModuleType("pyodide.ffi")
        ffi.to_js = lambda value, **kwargs: value
        pyodide.ffi = ffi

        previous = {name: sys.modules.get(name) for name in ("js", "pyodide", "pyodide.ffi")}
        sys.modules["js"] = js
        sys.modules["pyodide"] = pyodide
        sys.modules["pyodide.ffi"] = ffi
        try:
            result = asyncio.run(GitHubWorkspace("invalid-read-scope-token").request("GET", "/repos/Nexora-Apparel/AETHER"))
        finally:
            for name, module in previous.items():
                if module is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = module

        self.assertEqual(result["default_branch"], "main")
        self.assertEqual(len(calls), 2)
        self.assertIn("Authorization", calls[0]["headers"])
        self.assertNotIn("Authorization", calls[1]["headers"])

    def test_public_get_works_without_any_token(self):
        calls = []
        async def fake_fetch(url, options):
            calls.append(options)
            return _Response(200, '{"default_branch":"main"}')
        js = types.ModuleType("js")
        js.Object = types.SimpleNamespace(fromEntries=lambda value: value)
        js.fetch = fake_fetch
        pyodide = types.ModuleType("pyodide")
        ffi = types.ModuleType("pyodide.ffi")
        ffi.to_js = lambda value, **kwargs: value
        pyodide.ffi = ffi
        previous = {name: sys.modules.get(name) for name in ("js", "pyodide", "pyodide.ffi")}
        sys.modules.update({"js": js, "pyodide": pyodide, "pyodide.ffi": ffi})
        try:
            result = asyncio.run(GitHubWorkspace().request("GET", "/repos/Nexora-Apparel/AETHER"))
        finally:
            for name, module in previous.items():
                if module is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = module
        self.assertEqual(result["default_branch"], "main")
        self.assertEqual(len(calls), 1)
        self.assertNotIn("Authorization", calls[0]["headers"])

    def test_anonymous_write_is_rejected_before_network_call(self):
        calls = []
        async def fake_fetch(url, options):
            calls.append(options)
            return _Response(200, "{}")
        js = types.ModuleType("js")
        js.Object = types.SimpleNamespace(fromEntries=lambda value: value)
        js.fetch = fake_fetch
        pyodide = types.ModuleType("pyodide")
        ffi = types.ModuleType("pyodide.ffi")
        ffi.to_js = lambda value, **kwargs: value
        pyodide.ffi = ffi
        previous = {name: sys.modules.get(name) for name in ("js", "pyodide", "pyodide.ffi")}
        sys.modules.update({"js": js, "pyodide": pyodide, "pyodide.ffi": ffi})
        try:
            with self.assertRaisesRegex(RuntimeError, "github_write_requires_token"):
                asyncio.run(GitHubWorkspace().request("POST", "/repos/Nexora-Apparel/AETHER/git/refs", {}))
        finally:
            for name, module in previous.items():
                if module is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = module
        self.assertEqual(calls, [])

    def test_anonymous_write_is_rejected_before_custom_transport(self):
        calls = []
        async def transport(method, path, body):
            calls.append((method, path, body))
            return {}
        with self.assertRaisesRegex(RuntimeError, "github_write_requires_token"):
            asyncio.run(GitHubWorkspace(transport=transport).request(
                "POST", "/repos/Nexora-Apparel/AETHER/git/refs", {}
            ))
        self.assertEqual(calls, [])

    def test_write_requests_do_not_retry_anonymously(self):
        calls = []
        async def fake_fetch(url, options):
            calls.append(options)
            return _Response(403, '{"message":"Resource not accessible"}')

        js = types.ModuleType("js")
        js.Object = types.SimpleNamespace(fromEntries=lambda value: value)
        js.fetch = fake_fetch
        pyodide = types.ModuleType("pyodide")
        ffi = types.ModuleType("pyodide.ffi")
        ffi.to_js = lambda value, **kwargs: value
        pyodide.ffi = ffi
        previous = {name: sys.modules.get(name) for name in ("js", "pyodide", "pyodide.ffi")}
        sys.modules.update({"js": js, "pyodide": pyodide, "pyodide.ffi": ffi})
        try:
            with self.assertRaisesRegex(RuntimeError, "github_http_403"):
                asyncio.run(GitHubWorkspace("test-token").request("POST", "/repos/Nexora-Apparel/AETHER/pulls", {}))
        finally:
            for name, module in previous.items():
                if module is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = module
        self.assertEqual(len(calls), 1)
        self.assertIn("Authorization", calls[0]["headers"])


    def test_credential_verification_uses_authenticated_response_only(self):
        calls = []
        async def fake_fetch(url, options):
            calls.append(options)
            return _Response(200, '{"permissions":{"pull":true,"push":true}}')
        js = types.ModuleType("js")
        js.Object = types.SimpleNamespace(fromEntries=lambda value: value)
        js.fetch = fake_fetch
        pyodide = types.ModuleType("pyodide")
        ffi = types.ModuleType("pyodide.ffi")
        ffi.to_js = lambda value, **kwargs: value
        pyodide.ffi = ffi
        previous = {name: sys.modules.get(name) for name in ("js", "pyodide", "pyodide.ffi")}
        sys.modules.update({"js": js, "pyodide": pyodide, "pyodide.ffi": ffi})
        try:
            result = asyncio.run(GitHubWorkspace("test-token").verify_credentials())
        finally:
            for name, module in previous.items():
                if module is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = module
        self.assertEqual(result, {"authenticated": True, "repository_push_access": True})
        self.assertEqual(len(calls), 1)
        self.assertIn("Authorization", calls[0]["headers"])

    def test_credential_verification_does_not_fall_back_anonymously(self):
        calls = []
        async def fake_fetch(url, options):
            calls.append(options)
            return _Response(403, '{"message":"Resource not accessible by personal access token"}')
        js = types.ModuleType("js")
        js.Object = types.SimpleNamespace(fromEntries=lambda value: value)
        js.fetch = fake_fetch
        pyodide = types.ModuleType("pyodide")
        ffi = types.ModuleType("pyodide.ffi")
        ffi.to_js = lambda value, **kwargs: value
        pyodide.ffi = ffi
        previous = {name: sys.modules.get(name) for name in ("js", "pyodide", "pyodide.ffi")}
        sys.modules.update({"js": js, "pyodide": pyodide, "pyodide.ffi": ffi})
        try:
            with self.assertRaisesRegex(RuntimeError, "github_http_403"):
                asyncio.run(GitHubWorkspace("bad-token").verify_credentials())
        finally:
            for name, module in previous.items():
                if module is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = module
        self.assertEqual(len(calls), 1)
        self.assertIn("Authorization", calls[0]["headers"])


if __name__ == "__main__":
    unittest.main()
