import asyncio
import tempfile
import unittest
from pathlib import Path

from backend.app.models.contracts import (
    ModelCapabilities,
    ModelMessage,
    ModelProviderError,
    ModelRequest,
    ProviderErrorKind,
    MessageRole,
    TextPart,
    ToolDefinition,
)
from backend.app.models.mock_provider import MockModelProvider
from backend.app.models.registry import (
    CostClass,
    DataClass,
    ModelRecord,
    ModelRegistry,
    RoutingPolicy,
)
from backend.app.models.router import ModelRouter
from backend.app.persistence.sqlite_quota import SQLiteQuotaLedger


def verified_free_record(*, model_id="free-model", remaining=2, capabilities=None, **overrides):
    values = {
        "provider": "mock",
        "model_id": model_id,
        "capabilities": capabilities or ModelCapabilities(tool_calling=True),
        "cost_class": CostClass.FREE,
        "free_tier_verified": True,
        "remaining_free_requests": remaining,
        "context_window_tokens": 4096,
        "accepted_data_classes": frozenset({DataClass.PUBLIC}),
    }
    values.update(overrides)
    return ModelRecord(**values)


def request(model="free-model", tools=()):
    return ModelRequest(
        model=model,
        messages=(ModelMessage(MessageRole.USER, (TextPart("test prompt"),)),),
        tools=tools,
        data_class="public",
    )


class ModelRouterTests(unittest.IsolatedAsyncioTestCase):
    async def test_router_consumes_known_free_quota_before_dispatch(self):
        registry = ModelRegistry([verified_free_record(remaining=1)])
        provider = MockModelProvider("Routed response.")
        router = ModelRouter(
            registry,
            {("mock", "free-model"): provider},
            policy=RoutingPolicy(),
        )

        response = await router.generate(request())

        self.assertEqual(response.message.content[0].text, "Routed response.")
        self.assertEqual(registry.get("mock", "free-model").remaining_free_requests, 0)
        with self.assertRaises(ModelProviderError):
            await router.generate(request())
        self.assertEqual(len(provider.requests), 1)


    async def test_explicit_free_fallback_uses_next_eligible_model_on_retryable_error(self):
        first_record = verified_free_record(model_id="primary")
        second_record = verified_free_record(
            model_id="backup", provider="backup-provider", remaining=2
        )

        class FailingProvider:
            provider_name = "mock"

            async def health_check(self):
                return True

            async def generate(self, model_request):
                raise ModelProviderError(
                    ProviderErrorKind.RATE_LIMIT, "rate limited", retryable=True
                )

        backup = MockModelProvider("Backup response.")
        router = ModelRouter(
            ModelRegistry([first_record, second_record]),
            {
                ("mock", "primary"): FailingProvider(),
                ("backup-provider", "backup"): backup,
            },
            max_fallbacks=1,
        )
        response = await router.generate(ModelRequest(
            model="primary",
            messages=(ModelMessage(MessageRole.USER, (TextPart("test"),)),),
            data_class="public",
            allow_free_fallback=True,
        ))
        self.assertEqual(response.message.content[0].text, "Backup response.")
        self.assertEqual(len(backup.requests), 1)

    async def test_fallback_is_disabled_by_default_and_for_provider_state(self):
        first = verified_free_record(model_id="primary")
        second = verified_free_record(
            model_id="backup", provider="backup-provider", remaining=2
        )

        class FailingProvider:
            provider_name = "mock"

            async def health_check(self):
                return True

            async def generate(self, model_request):
                raise ModelProviderError(
                    ProviderErrorKind.RATE_LIMIT, "rate limited", retryable=True
                )

        backup = MockModelProvider()
        router = ModelRouter(
            ModelRegistry([first, second]),
            {
                ("mock", "primary"): FailingProvider(),
                ("backup-provider", "backup"): backup,
            },
            max_fallbacks=1,
        )
        base = dict(
            model="primary",
            messages=(ModelMessage(MessageRole.USER, (TextPart("test"),)),),
            data_class="public",
        )
        with self.assertRaises(ModelProviderError):
            await router.generate(ModelRequest(**base))
        with self.assertRaises(ModelProviderError):
            await router.generate(ModelRequest(
                **base, allow_free_fallback=True, provider_state={"opaque": "state"}
            ))
        self.assertEqual(backup.requests, [])

    async def test_non_retryable_provider_error_never_falls_back(self):
        first = verified_free_record(model_id="primary")
        second = verified_free_record(
            model_id="backup", provider="backup-provider", remaining=2
        )

        class AuthFailingProvider:
            provider_name = "mock"

            async def health_check(self):
                return True

            async def generate(self, model_request):
                raise ModelProviderError(
                    ProviderErrorKind.AUTHENTICATION,
                    "authentication failed",
                    retryable=False,
                )

        backup = MockModelProvider()
        router = ModelRouter(
            ModelRegistry([first, second]),
            {
                ("mock", "primary"): AuthFailingProvider(),
                ("backup-provider", "backup"): backup,
            },
            max_fallbacks=1,
        )
        with self.assertRaises(ModelProviderError):
            await router.generate(ModelRequest(
                model="primary",
                messages=(ModelMessage(MessageRole.USER, (TextPart("test"),)),),
                data_class="public",
                allow_free_fallback=True,
            ))
        self.assertEqual(backup.requests, [])

    async def test_paid_or_unverified_model_never_reaches_provider(self):
        registry = ModelRegistry([
            verified_free_record(
                cost_class=CostClass.PAID,
                free_tier_verified=False,
            )
        ])
        provider = MockModelProvider()
        router = ModelRouter(registry, {("mock", "free-model"): provider})
        with self.assertRaises(ModelProviderError):
            await router.generate(request())
        self.assertEqual(provider.requests, [])

    async def test_model_id_is_pinned_and_unknown_model_fails_closed(self):
        registry = ModelRegistry([verified_free_record()])
        provider = MockModelProvider()
        router = ModelRouter(registry, {("mock", "free-model"): provider})
        with self.assertRaises(ModelProviderError):
            await router.generate(request("unregistered-model"))
        self.assertEqual(provider.requests, [])

    async def test_router_does_not_route_tool_requests_to_incapable_model(self):
        registry = ModelRegistry([
            verified_free_record(capabilities=ModelCapabilities(tool_calling=False))
        ])
        provider = MockModelProvider()
        router = ModelRouter(registry, {("mock", "free-model"): provider})
        tool_request = request(
            tools=(
                # A minimal valid tool definition is enough to trigger capability gating.
                ToolDefinition(
                    name="lookup",
                    description="Lookup",
                    input_schema={"type": "object", "properties": {}},
                ),
            )
        )
        with self.assertRaises(ModelProviderError):
            await router.generate(tool_request)
        self.assertEqual(provider.requests, [])

    async def test_private_request_is_not_sent_to_public_only_free_model(self):
        registry = ModelRegistry([verified_free_record()])
        provider = MockModelProvider()
        router = ModelRouter(registry, {("mock", "free-model"): provider})
        private_request = ModelRequest(
            model="free-model",
            messages=(ModelMessage(MessageRole.USER, (TextPart("private"),)),),
        )
        with self.assertRaises(ModelProviderError):
            await router.generate(private_request)
        self.assertEqual(provider.requests, [])

    async def test_live_quota_is_refreshed_before_each_serialized_dispatch(self):
        record = verified_free_record(
            remaining=None,
            quota_refresh_required=True,
        )
        registry = ModelRegistry([record])
        remote_remaining = [1]

        class ConsumingProvider:
            provider_name = "mock"

            def __init__(self):
                self.requests = []

            async def health_check(self):
                return True

            async def generate(self, model_request):
                self.requests.append(model_request)
                remote_remaining[0] -= 1
                return await MockModelProvider().generate(model_request)

        provider = ConsumingProvider()

        async def quota_source():
            return remote_remaining[0]

        router = ModelRouter(
            registry,
            {("mock", "free-model"): provider},
            quota_sources={"mock": quota_source},
        )
        outcomes = await asyncio.gather(
            router.generate(request()),
            router.generate(request()),
            return_exceptions=True,
        )
        self.assertEqual(sum(not isinstance(item, Exception) for item in outcomes), 1)
        self.assertEqual(len(provider.requests), 1)
        self.assertEqual(
            registry.get("mock", "free-model").remaining_free_requests,
            0,
        )

    async def test_live_quota_router_uses_persistent_shared_bucket(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = SQLiteQuotaLedger(Path(directory) / "quota.sqlite3")
            record = verified_free_record(
                remaining=None,
                quota_refresh_required=True,
                quota_bucket="account-daily-free",
            )
            remote_remaining = [2]

            class Provider:
                provider_name = "mock"

                def __init__(self):
                    self.requests = []

                async def health_check(self):
                    return True

                async def generate(self, model_request):
                    self.requests.append(model_request)
                    remote_remaining[0] -= 1
                    return await MockModelProvider("persisted response").generate(model_request)

            provider = Provider()

            async def quota_source():
                return remote_remaining[0]

            router = ModelRouter(
                ModelRegistry([record]),
                {("mock", "free-model"): provider},
                quota_sources={"mock": quota_source},
                quota_ledger=ledger,
            )
            first = await router.generate(request())
            second = await router.generate(request())
            self.assertEqual(first.message.content[0].text, "persisted response")
            self.assertEqual(second.message.content[0].text, "persisted response")
            with self.assertRaises(ModelProviderError):
                await router.generate(request())
            self.assertEqual(len(provider.requests), 2)
            state = ledger.state("mock", "account-daily-free")
            self.assertEqual(state.available, 0)

    async def test_live_quota_model_fails_closed_without_quota_source(self):
        registry = ModelRegistry([
            verified_free_record(
                remaining=None,
                quota_refresh_required=True,
            )
        ])
        provider = MockModelProvider()
        router = ModelRouter(registry, {("mock", "free-model"): provider})
        with self.assertRaises(ModelProviderError):
            await router.generate(request())
        self.assertEqual(provider.requests, [])

    async def test_live_quota_probe_failure_prevents_inference(self):
        registry = ModelRegistry([
            verified_free_record(
                remaining=None,
                quota_refresh_required=True,
            )
        ])
        provider = MockModelProvider()

        async def failed_quota_source():
            raise RuntimeError("quota endpoint unavailable")

        router = ModelRouter(
            registry,
            {("mock", "free-model"): provider},
            quota_sources={"mock": failed_quota_source},
        )
        with self.assertRaises(ModelProviderError):
            await router.generate(request())
        self.assertEqual(provider.requests, [])

    async def test_local_model_routes_without_fake_free_quota(self):
        local_record = verified_free_record(
            cost_class=CostClass.LOCAL,
            free_tier_verified=False,
            remaining_free_requests=None,
            local_execution=True,
        )
        registry = ModelRegistry([local_record])
        provider = MockModelProvider("Local inference response.")
        router = ModelRouter(
            registry,
            {("mock", "free-model"): provider},
            policy=RoutingPolicy(),
        )
        response = await router.generate(request())
        self.assertEqual(response.message.content[0].text, "Local inference response.")
        self.assertIsNone(
            registry.get("mock", "free-model").remaining_free_requests
        )

    async def test_local_inference_can_be_disabled_by_policy(self):
        local_record = verified_free_record(
            cost_class=CostClass.LOCAL,
            free_tier_verified=False,
            remaining_free_requests=None,
            local_execution=True,
        )
        provider = MockModelProvider()
        router = ModelRouter(
            ModelRegistry([local_record]),
            {("mock", "free-model"): provider},
            policy=RoutingPolicy(allow_local_inference=False),
        )
        with self.assertRaises(ModelProviderError):
            await router.generate(request())
        self.assertEqual(provider.requests, [])

    async def test_model_id_cannot_be_ambiguous_across_provider_adapters(self):
        registry = ModelRegistry([verified_free_record()])
        with self.assertRaisesRegex(ValueError, "exactly one provider"):
            ModelRouter(
                registry,
                {
                    ("mock", "free-model"): MockModelProvider(),
                    ("other", "free-model"): MockModelProvider(),
                },
            )

    async def test_unknown_context_window_fails_closed(self):
        registry = ModelRegistry([
            verified_free_record(context_window_tokens=None)
        ])
        provider = MockModelProvider()
        router = ModelRouter(registry, {("mock", "free-model"): provider})
        with self.assertRaises(ModelProviderError):
            await router.generate(request())
        self.assertEqual(provider.requests, [])

    async def test_health_check_is_local_and_requires_eligible_config(self):
        registry = ModelRegistry([verified_free_record()])
        router = ModelRouter(
            registry,
            {("mock", "free-model"): MockModelProvider()},
        )
        self.assertTrue(await router.health_check())

        exhausted = ModelRouter(
            ModelRegistry([verified_free_record(remaining=0)]),
            {("mock", "free-model"): MockModelProvider()},
        )
        self.assertFalse(await exhausted.health_check())


if __name__ == "__main__":
    unittest.main()
