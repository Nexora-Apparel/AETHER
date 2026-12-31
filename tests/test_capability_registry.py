from __future__ import annotations

import unittest

from cloudflare.src.capability_registry import apply_execution_evidence, build_capability_registry


class CapabilityRegistryTests(unittest.TestCase):
    def test_empty_environment_fails_closed_without_claiming_credentials(self):
        result = build_capability_registry({})
        providers = {item["id"]: item for item in result["providers"]}
        capabilities = {item["id"]: item for item in result["capabilities"]}

        self.assertFalse(providers["provider.cloudflare_workers_ai"]["configured"])
        self.assertFalse(providers["provider.openrouter"]["configured"])
        self.assertFalse(providers["provider.nvidia_nim"]["configured"])
        self.assertFalse(providers["provider.groq"]["configured"])
        self.assertTrue(providers["provider.kilo"]["callable"])
        self.assertFalse(capabilities["repository.read"]["callable"])
        self.assertFalse(capabilities["storage.private_r2"]["configured"])
        self.assertFalse(capabilities["repository.self_improvement_pr"]["callable"])

    def test_binding_presence_does_not_claim_verified_execution(self):
        env = {
            "AI": object(),
            "OPENROUTER_API_KEY": "configured-secret-placeholder",
            "NVIDIA_API_KEY": "configured-secret-placeholder",
            "GROQ_API_KEY": "configured-secret-placeholder",
            "AETHER-Cloudflare-GitHub": "configured-secret-placeholder",
            "AETHER_MEDIA": object(),
        }
        result = build_capability_registry(env)
        providers = {item["id"]: item for item in result["providers"]}
        capabilities = {item["id"]: item for item in result["capabilities"]}

        self.assertTrue(providers["provider.cloudflare_workers_ai"]["configured"])
        self.assertTrue(providers["provider.openrouter"]["configured"])
        self.assertTrue(providers["provider.nvidia_nim"]["configured"])
        self.assertTrue(providers["provider.groq"]["configured"])
        self.assertTrue(capabilities["repository.read"]["callable"])
        self.assertTrue(capabilities["storage.private_r2"]["callable"])
        self.assertTrue(capabilities["repository.self_improvement_pr"]["callable"])
        for item in [*providers.values(), *capabilities.values()]:
            self.assertFalse(item["verified"])
            self.assertEqual(item["execution"], "not_attempted")
            self.assertNotIn("configured-secret-placeholder", repr(item))

    def test_provider_mode_controls_enabled_and_callable_routing(self):
        env = {"AI": object(), "OPENROUTER_API_KEY": "key", "NVIDIA_API_KEY": "key"}
        cloudflare = {
            item["id"]: item
            for item in build_capability_registry(env, provider_mode="cloudflare")["providers"]
        }
        nvidia = {
            item["id"]: item
            for item in build_capability_registry(env, provider_mode="nvidia")["providers"]
        }
        self.assertTrue(cloudflare["provider.cloudflare_workers_ai"]["callable"])
        self.assertFalse(cloudflare["provider.nvidia_nim"]["enabled"])
        self.assertTrue(nvidia["provider.nvidia_nim"]["callable"])
        self.assertFalse(nvidia["provider.cloudflare_workers_ai"]["enabled"])

    def test_groq_mode_is_pinned_and_auto_exposes_only_the_configured_model(self):
        env = {"GROQ_API_KEY": "configured-secret-placeholder", "AI": object()}
        auto = {
            item["id"]: item
            for item in build_capability_registry(env, provider_mode="auto")["providers"]
        }
        groq = {
            item["id"]: item
            for item in build_capability_registry(env, provider_mode="groq")["providers"]
        }
        self.assertTrue(auto["provider.groq"]["configured"])
        self.assertTrue(auto["provider.groq"]["enabled"])
        self.assertEqual(auto["provider.groq"]["model"], "openai/gpt-oss-120b")
        self.assertTrue(groq["provider.groq"]["callable"])
        self.assertFalse(groq["provider.cloudflare_workers_ai"]["enabled"])
        self.assertNotIn("configured-secret-placeholder", repr(auto["provider.groq"]))


    def test_keyless_media_routes_are_configured_without_provider_credentials(self):
        result = build_capability_registry({})
        capabilities = {item["id"]: item for item in result["capabilities"]}
        image = capabilities["media.image_generation"]
        video = capabilities["media.video_generation"]
        self.assertTrue(image["configured"])
        self.assertTrue(image["callable"])
        self.assertFalse(image["workers_ai_binding_configured"])
        self.assertFalse(image["pollinations_key_configured"])
        self.assertTrue(video["configured"])
        self.assertEqual(video["authentication"], "keyless")

    def test_self_improvement_accepts_its_actual_pollinations_fallback(self):
        result = build_capability_registry({
            "AETHER-Cloudflare-GitHub": "configured-token",
            "POLLINATIONS_API_KEY": "configured-token",
        })
        capability = next(
            item for item in result["capabilities"]
            if item["id"] == "repository.self_improvement_pr"
        )
        self.assertTrue(capability["configured"])
        self.assertTrue(capability["callable"])

    def test_optional_research_credentials_are_reported_as_presence_only(self):
        result = build_capability_registry({
            "BRAVE_SEARCH_API_KEY": "secret-value",
            "TAVILY_API_KEY": "secret-value",
        })
        research = next(
            item for item in result["capabilities"]
            if item["id"] == "research.public_web"
        )
        self.assertTrue(research["optional_search_credentials"]["brave"])
        self.assertTrue(research["optional_search_credentials"]["tavily"])
        self.assertFalse(research["optional_search_credentials"]["exa"])
        self.assertNotIn("secret-value", repr(research))

    def test_unknown_provider_mode_fails_back_to_auto(self):
        result = build_capability_registry(
            {"AI": object()}, provider_mode="not-a-real-provider"
        )
        self.assertEqual(result["provider_mode"], "auto")
        providers = {item["id"]: item for item in result["providers"]}
        self.assertTrue(providers["provider.cloudflare_workers_ai"]["enabled"])

    def test_execution_evidence_updates_only_server_observed_capabilities(self):
        initial = build_capability_registry({
            "AI": object(),
            "AETHER-Cloudflare-GitHub": "configured-token",
        })
        updated = apply_execution_evidence(
            initial,
            provider_selected="cloudflare",
            provider_request_succeeded=True,
            research_provenance={
                "pipeline_invoked": True,
                "usable_evidence": False,
                "source_count": 0,
                "page_read_succeeded": False,
            },
            repository_attempted=True,
            repository_read_succeeded=True,
        )
        providers = {item["id"]: item for item in updated["providers"]}
        capabilities = {item["id"]: item for item in updated["capabilities"]}
        self.assertTrue(providers["provider.cloudflare_workers_ai"]["verified"])
        self.assertTrue(providers["provider.cloudflare_workers_ai"]["selected_for_response"])
        self.assertEqual(providers["provider.cloudflare_workers_ai"]["execution"], "succeeded")
        self.assertFalse(capabilities["research.public_web"]["verified"])
        self.assertEqual(capabilities["research.public_web"]["execution"], "attempted")
        self.assertTrue(capabilities["research.public_web"]["pipeline_invoked"])
        self.assertFalse(capabilities["research.public_web"]["usable_evidence"])
        self.assertFalse(updated["execution_evidence"]["research_usable_evidence"])
        self.assertEqual(capabilities["research.public_web"]["source_count"], 0)

        successful_research = apply_execution_evidence(
            initial,
            research_provenance={
                "pipeline_invoked": True,
                "usable_evidence": True,
                "source_count": 2,
                "page_read_succeeded": True,
            },
        )
        successful_capability = next(
            item for item in successful_research["capabilities"]
            if item["id"] == "research.public_web"
        )
        self.assertTrue(successful_capability["verified"])
        self.assertEqual(successful_capability["execution"], "succeeded")
        self.assertTrue(successful_capability["page_read_succeeded"])
        self.assertTrue(capabilities["repository.read"]["verified"])
        self.assertEqual(capabilities["repository.read"]["execution"], "succeeded")
        self.assertFalse(initial["execution_evidence"]["provider_request_succeeded"])
        self.assertFalse(initial["capabilities"][0]["verified"])

    def test_failed_provider_attempt_is_not_marked_verified(self):
        initial = build_capability_registry({"NVIDIA_API_KEY": "configured-token"})
        updated = apply_execution_evidence(
            initial,
            provider_selected="nvidia",
            provider_request_succeeded=False,
        )
        provider = next(
            item for item in updated["providers"]
            if item["id"] == "provider.nvidia_nim"
        )
        self.assertEqual(provider["execution"], "attempted")
        self.assertFalse(provider["verified"])
        self.assertFalse(updated["execution_evidence"]["provider_request_succeeded"])

    def test_unattempted_research_remains_unverified(self):
        initial = build_capability_registry({})
        updated = apply_execution_evidence(
            initial,
            research_provenance={
                "pipeline_invoked": False,
                "usable_evidence": False,
                "source_count": 0,
                "page_read_succeeded": False,
            },
        )
        research = next(
            item for item in updated["capabilities"]
            if item["id"] == "research.public_web"
        )
        self.assertEqual(research["execution"], "not_attempted")
        self.assertFalse(research["verified"])

    def test_media_generation_requires_observed_provider_success(self):
        initial = build_capability_registry({})
        failed = apply_execution_evidence(
            initial,
            media_capability_id="media.image_generation",
            media_attempted=True,
            media_generation_succeeded=False,
        )
        image = next(
            item for item in failed["capabilities"]
            if item["id"] == "media.image_generation"
        )
        self.assertEqual(image["execution"], "attempted")
        self.assertFalse(image["verified"])
        self.assertFalse(failed["execution_evidence"]["media_generation_succeeded"])

        succeeded = apply_execution_evidence(
            initial,
            media_capability_id="media.video_generation",
            media_attempted=True,
            media_generation_succeeded=True,
        )
        video = next(
            item for item in succeeded["capabilities"]
            if item["id"] == "media.video_generation"
        )
        self.assertEqual(video["execution"], "succeeded")
        self.assertTrue(video["verified"])
        self.assertFalse(initial["capabilities"][5]["verified"])

    def test_r2_storage_requires_observed_object_operation_success(self):
        initial = build_capability_registry({"AETHER_MEDIA": object()})
        failed = apply_execution_evidence(
            initial,
            storage_attempted=True,
            storage_operation_succeeded=False,
        )
        storage = next(
            item for item in failed["capabilities"]
            if item["id"] == "storage.private_r2"
        )
        self.assertEqual(storage["execution"], "attempted")
        self.assertFalse(storage["verified"])
        self.assertFalse(failed["execution_evidence"]["storage_operation_succeeded"])

        succeeded = apply_execution_evidence(
            initial,
            storage_attempted=True,
            storage_operation_succeeded=True,
        )
        storage = next(
            item for item in succeeded["capabilities"]
            if item["id"] == "storage.private_r2"
        )
        self.assertEqual(storage["execution"], "succeeded")
        self.assertTrue(storage["verified"])
        self.assertFalse(initial["capabilities"][4]["verified"])

    def test_client_voice_is_not_reported_as_server_tool(self):
        voice = next(
            item for item in build_capability_registry({})["capabilities"]
            if item["id"] == "voice.web_speech"
        )
        self.assertEqual(voice["surface"], "client")
        self.assertFalse(voice["callable"])
        self.assertIsNone(voice["configured"])
        self.assertTrue(voice["client_capability"])
        self.assertEqual(voice["speech_input"], "browser SpeechRecognition API")
        self.assertIn("server TTS", voice["speech_output"])

        capabilities = {
            item["id"]: item for item in build_capability_registry({})["capabilities"]
        }
        shell = capabilities["offline.app_shell"]
        chats = capabilities["offline.chat_history"]
        media = capabilities["offline.media_cache"]
        for item in (shell, chats, media):
            self.assertEqual(item["surface"], "client")
            self.assertIsNone(item["configured"])
            self.assertFalse(item["callable"])
            self.assertTrue(item["implemented"])
        self.assertEqual(shell["cache_policy"], "network_first")
        self.assertEqual(chats["storage"], "IndexedDB")
        self.assertTrue(media["user_initiated"])
        self.assertIn("evicted", media["detail"])

    def test_external_plugin_marketplace_is_not_claimed_as_connected(self):
        item = next(
            item for item in build_capability_registry({})["capabilities"]
            if item["id"] == "plugins.external_adapters"
        )
        self.assertFalse(item["implemented"])
        self.assertFalse(item["enabled"])
        self.assertFalse(item["callable"])


if __name__ == "__main__":
    unittest.main()
