import unittest
from concurrent.futures import ThreadPoolExecutor

from backend.app.models.contracts import ModelCapabilities
from backend.app.models.registry import (
    CostClass,
    DataClass,
    ModelRecord,
    ModelRegistry,
    RoutingPolicy,
)


def free_model(**overrides):
    values = {
        "provider": "example",
        "model_id": "free-model",
        "capabilities": ModelCapabilities(tool_calling=True, vision=True),
        "cost_class": CostClass.FREE,
        "free_tier_verified": True,
        "remaining_free_requests": 12,
        "context_window_tokens": 8192,
        "accepted_data_classes": frozenset({DataClass.PUBLIC}),
    }
    values.update(overrides)
    return ModelRecord(**values)


class ModelRegistryTests(unittest.TestCase):
    def test_zero_budget_policy_accepts_verified_free_quota(self):
        registry = ModelRegistry([free_model()])
        self.assertEqual(len(registry.eligible(RoutingPolicy())), 1)

    def test_paid_unknown_and_unverified_models_are_excluded(self):
        records = [
            free_model(model_id="paid", cost_class=CostClass.PAID, free_tier_verified=False),
            free_model(model_id="unknown", cost_class=CostClass.UNKNOWN, free_tier_verified=False),
            free_model(model_id="unverified", free_tier_verified=False),
        ]
        registry = ModelRegistry(records)
        self.assertEqual(registry.eligible(RoutingPolicy()), ())

    def test_exhausted_quota_is_excluded(self):
        registry = ModelRegistry([free_model(remaining_free_requests=0)])
        self.assertEqual(registry.eligible(RoutingPolicy()), ())

    def test_unknown_quota_is_not_treated_as_unlimited(self):
        registry = ModelRegistry([free_model(remaining_free_requests=None)])
        self.assertEqual(registry.eligible(RoutingPolicy()), ())

    def test_tool_and_vision_requirements_are_enforced(self):
        registry = ModelRegistry([free_model(capabilities=ModelCapabilities())])
        policy = RoutingPolicy()
        self.assertEqual(registry.eligible(policy, require_tool_calling=True), ())
        self.assertEqual(registry.eligible(policy, require_vision=True), ())

    def test_confidential_data_is_not_routed_under_public_only_policy(self):
        registry = ModelRegistry([free_model()])
        self.assertEqual(
            registry.eligible(RoutingPolicy(), required_data_class=DataClass.CONFIDENTIAL),
            (),
        )

    def test_concurrent_free_quota_reservations_never_overdraw(self):
        registry = ModelRegistry([free_model(remaining_free_requests=3)])
        with ThreadPoolExecutor(max_workers=8) as pool:
            reservations = list(pool.map(
                lambda _: registry.consume_free_request("example", "free-model"),
                range(8),
            ))
        self.assertEqual(sum(item is not None for item in reservations), 3)
        self.assertEqual(
            registry.get("example", "free-model").remaining_free_requests,
            0,
        )

    def test_local_models_do_not_require_fake_quota_or_free_tier_claim(self):
        local = free_model(
            cost_class=CostClass.LOCAL,
            free_tier_verified=False,
            remaining_free_requests=None,
            local_execution=True,
        )
        registry = ModelRegistry([local])
        self.assertEqual(registry.eligible(RoutingPolicy()), (local,))
        reserved = registry.reserve_request("example", "free-model")
        self.assertEqual(reserved, local)
        self.assertIsNone(reserved.remaining_free_requests)
        self.assertEqual(
            registry.eligible(RoutingPolicy(allow_local_inference=False)),
            (),
        )

    def test_live_quota_refresh_requires_verified_free_model(self):
        with self.assertRaisesRegex(ValueError, "verified free model"):
            free_model(
                cost_class=CostClass.PAID,
                free_tier_verified=False,
                quota_refresh_required=True,
            )

    def test_duplicate_registration_is_rejected_case_insensitively(self):
        registry = ModelRegistry([free_model()])
        with self.assertRaises(ValueError):
            registry.register(free_model(provider="EXAMPLE", model_id="FREE-MODEL"))

    def test_invalid_quota_and_free_verification_are_rejected(self):
        with self.assertRaises(ValueError):
            free_model(remaining_free_requests=-1)
        with self.assertRaises(ValueError):
            free_model(cost_class=CostClass.PAID, free_tier_verified=True)


if __name__ == "__main__":
    unittest.main()
