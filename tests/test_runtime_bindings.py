from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "cloudflare/src"))

from runtime_bindings import read_runtime_binding


class _AttributeEnv:
    def __init__(self, **values):
        for key, value in values.items():
            setattr(self, key, value)


class RuntimeBindingTests(unittest.TestCase):
    def test_exact_mapping_key_is_preferred(self):
        env = {"AETHER-Cloudflare-GitHub": "exact-secret"}
        self.assertEqual(
            read_runtime_binding(env, "AETHER-Cloudflare-GitHub"),
            "exact-secret",
        )

    def test_exact_attribute_is_supported(self):
        env = _AttributeEnv()
        setattr(env, "AETHER-Cloudflare-GitHub", "attribute-secret")
        self.assertEqual(
            read_runtime_binding(env, "AETHER-Cloudflare-GitHub"),
            "attribute-secret",
        )

    def test_normalized_attribute_is_fallback(self):
        env = _AttributeEnv(AETHER_CLOUDFLARE_GITHUB="normalized-secret")
        self.assertEqual(
            read_runtime_binding(env, "AETHER-Cloudflare-GitHub"),
            "normalized-secret",
        )

    def test_missing_binding_returns_none(self):
        self.assertIsNone(read_runtime_binding({}, "AETHER-Cloudflare-GitHub"))


if __name__ == "__main__":
    unittest.main()
