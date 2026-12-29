from pathlib import Path
import unittest


class ScheduledEnvironmentBindingContractTests(unittest.TestCase):
    def test_scheduled_handler_uses_workers_environment_proxy(self):
        source = (Path(__file__).resolve().parents[1] / "cloudflare/src/main.py").read_text()
        start = source.index("    async def scheduled(self, controller, runtime_env, ctx):")
        end_marker = 'print(f"AETHER scheduled worker failed safely at {stage}: {type(exc).__name__}")'
        end = source.index(end_marker, start) + len(end_marker)
        scheduled = source[start:end]

        self.assertIn("D1Database(env.AETHER_DB)", scheduled)
        self.assertIn('read_runtime_binding(env, "AETHER-Cloudflare-GitHub")', scheduled)
        self.assertIn('getattr(env, "AI", None)', scheduled)
        self.assertNotIn("runtime_env.", scheduled)
        self.assertNotIn("read_runtime_binding(runtime_env", scheduled)


if __name__ == "__main__":
    unittest.main()
