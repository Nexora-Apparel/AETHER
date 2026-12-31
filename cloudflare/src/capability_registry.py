"""Unified, fail-closed capability inventory for AETHER's Worker runtime.

This module reports code/configuration/routing facts only. It never probes
providers, reads credential values into output, or equates configuration with
successful execution.
"""
from __future__ import annotations

from typing import Any

try:
    from .runtime_bindings import read_runtime_binding
except ImportError:
    from runtime_bindings import read_runtime_binding


def _present(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    return True


def _binding(runtime_env: Any, name: str) -> Any:
    try:
        return read_runtime_binding(runtime_env, name)
    except Exception:
        # Capability reporting must fail closed and must not break chat.
        return None


def _entry(
    capability_id: str,
    name: str,
    surface: str,
    *,
    implemented: bool,
    configured: bool | None,
    enabled: bool,
    callable: bool,
    detail: str,
    **extra: Any,
) -> dict[str, Any]:
    return {
        "id": capability_id,
        "name": name,
        "surface": surface,
        "implemented": implemented,
        "configured": configured,
        "enabled": enabled,
        "callable": callable,
        "verified": False,
        "execution": "not_attempted",
        "detail": detail,
        **extra,
    }


def apply_execution_evidence(
    snapshot: dict[str, Any],
    *,
    provider_selected: str | None = None,
    provider_request_succeeded: bool | None = None,
    research_provenance: dict[str, Any] | None = None,
    repository_attempted: bool | None = None,
    repository_read_succeeded: bool | None = None,
    media_capability_id: str | None = None,
    media_attempted: bool | None = None,
    media_generation_succeeded: bool | None = None,
    storage_attempted: bool | None = None,
    storage_operation_succeeded: bool | None = None,
) -> dict[str, Any]:
    """Return a copy enriched only with explicit server-observed execution facts."""
    import copy

    result = copy.deepcopy(snapshot)
    result.setdefault("execution_evidence", {})
    evidence = result["execution_evidence"]
    if provider_selected:
        evidence["provider_selected"] = provider_selected
    if provider_request_succeeded is not None:
        evidence["provider_request_succeeded"] = bool(provider_request_succeeded)
        normalized = str(provider_selected or "").casefold().replace("-", "_")
        aliases = {
            "cloudflare_workers_ai": "provider.cloudflare_workers_ai",
            "cloudflare": "provider.cloudflare_workers_ai",
            "kilo_auto_free": "provider.kilo",
            "kilo": "provider.kilo",
            "openrouter": "provider.openrouter",
            "nvidia_nim": "provider.nvidia_nim",
            "nvidia": "provider.nvidia_nim",
            "groq": "provider.groq",
            "pollinations": "provider.pollinations_text",
            "pollinations_anonymous": "provider.pollinations_text",
            "pollinations_text": "provider.pollinations_text",
        }
        selected_id = aliases.get(normalized)
        for item in result.get("providers", []):
            if not isinstance(item, dict):
                continue
            item["selected_for_response"] = item.get("id") == selected_id
            if item["selected_for_response"]:
                item["execution"] = "succeeded" if provider_request_succeeded else "attempted"
                item["verified"] = bool(provider_request_succeeded)

    capabilities = {
        item.get("id"): item
        for item in result.get("capabilities", [])
        if isinstance(item, dict)
    }
    if research_provenance is not None:
        invoked = bool(research_provenance.get("pipeline_invoked"))
        usable = bool(research_provenance.get("usable_evidence"))
        research = capabilities.get("research.public_web")
        if research is not None:
            # Invocation proves an attempt, not that the lookup produced evidence.
            research["execution"] = (
                "succeeded" if usable else "attempted" if invoked else "not_attempted"
            )
            research["verified"] = usable
            research["pipeline_invoked"] = invoked
            research["usable_evidence"] = usable
            research["source_count"] = int(research_provenance.get("source_count") or 0)
            research["page_read_succeeded"] = bool(research_provenance.get("page_read_succeeded"))
        evidence["research_executed"] = invoked
        evidence["research_usable_evidence"] = usable

    if repository_attempted is not None:
        evidence["repository_read_succeeded"] = bool(repository_read_succeeded)
        repository = capabilities.get("repository.read")
        if repository is not None:
            repository["execution"] = (
                "succeeded" if repository_read_succeeded
                else "attempted" if repository_attempted else "not_attempted"
            )
            repository["verified"] = bool(repository_read_succeeded)

    if media_capability_id in {"media.image_generation", "media.video_generation"} and media_attempted is not None:
        evidence["media_generation_succeeded"] = bool(media_generation_succeeded)
        media = capabilities.get(media_capability_id)
        if media is not None:
            media["execution"] = (
                "succeeded" if media_generation_succeeded
                else "attempted" if media_attempted else "not_attempted"
            )
            media["verified"] = bool(media_generation_succeeded)

    if storage_attempted is not None:
        evidence["storage_operation_succeeded"] = bool(storage_operation_succeeded)
        storage = capabilities.get("storage.private_r2")
        if storage is not None:
            storage["execution"] = (
                "succeeded" if storage_operation_succeeded
                else "attempted" if storage_attempted else "not_attempted"
            )
            storage["verified"] = bool(storage_operation_succeeded)

    return result


def build_capability_registry(
    runtime_env: Any,
    *,
    provider_mode: str = "auto",
) -> dict[str, Any]:
    """Build a secret-safe snapshot from actual Worker bindings and code paths."""
    mode = provider_mode if provider_mode in {
        "auto", "cloudflare", "openrouter", "kilo", "nvidia", "groq"
    } else "auto"

    ai = _binding(runtime_env, "AI")
    openrouter = _binding(runtime_env, "OPENROUTER_API_KEY")
    nvidia = _binding(runtime_env, "NVIDIA_API_KEY")
    groq = _binding(runtime_env, "GROQ_API_KEY")
    pollinations = _binding(runtime_env, "POLLINATIONS_API_KEY")
    github = (
        _binding(runtime_env, "AETHER-Cloudflare-GitHub")
        or _binding(runtime_env, "GITHUB_TOKEN")
    )
    media_bucket = _binding(runtime_env, "AETHER_MEDIA")

    ai_configured = _present(ai)
    openrouter_configured = _present(openrouter)
    nvidia_configured = _present(nvidia)
    groq_configured = _present(groq)
    pollinations_key_configured = _present(pollinations)
    github_configured = _present(github)
    media_configured = _present(media_bucket)

    providers = [
        _entry(
            "provider.groq", "Groq GPT-OSS 120B", "server",
            implemented=True, configured=groq_configured,
            enabled=mode in {"auto", "groq"},
            callable=groq_configured and mode in {"auto", "groq"},
            detail="Single pinned model openai/gpt-oss-120b; Auto tries it before existing providers when the secret is configured. Groq account quota and billing tier are external and not verified here.",
            model="openai/gpt-oss-120b",
        ),
        _entry(
            "provider.cloudflare_workers_ai", "Cloudflare Workers AI", "server",
            implemented=True, configured=ai_configured,
            enabled=mode in {"auto", "cloudflare"},
            callable=ai_configured and mode in {"auto", "cloudflare"},
            detail="Interactive chat and image generation use the AI binding; quota and provider availability are checked at execution.",
        ),
        _entry(
            "provider.kilo", "Kilo Auto Free", "server",
            implemented=True, configured=True,
            enabled=mode in {"auto", "kilo"},
            callable=mode in {"auto", "kilo"},
            detail="Anonymous public chat fallback; availability and rate limits are external.",
            authentication="keyless",
        ),
        _entry(
            "provider.openrouter", "OpenRouter", "server",
            implemented=True, configured=openrouter_configured,
            enabled=mode in {"auto", "openrouter", "kilo"},
            callable=openrouter_configured and mode in {"auto", "openrouter", "kilo"},
            detail="Interactive-only free-model route with a D1 daily request ledger; quota can prevent execution.",
            daily_cap=48,
        ),
        _entry(
            "provider.nvidia_nim", "NVIDIA NIM", "server",
            implemented=True, configured=nvidia_configured,
            enabled=mode == "nvidia",
            callable=nvidia_configured and mode == "nvidia",
            detail="Provider-pinned route; configured credentials do not guarantee provider acceptance.",
        ),
        _entry(
            "provider.pollinations_text", "Pollinations text", "server",
            implemented=True, configured=True,
            enabled=mode in {"auto", "openrouter", "kilo"},
            callable=mode in {"auto", "openrouter", "kilo"},
            detail="Keyless fallback is implemented; an optional server-side API credential may also be configured.",
            credential_configured=pollinations_key_configured,
        ),
    ]

    registry = [
        _entry(
            "research.public_web", "Bounded public-web research", "server",
            implemented=True, configured=True, enabled=True, callable=True,
            detail="Server-side limited search and supplied-public-page reading; not general browser automation or comprehensive search.",
            optional_search_credentials={
                "brave": _present(_binding(runtime_env, "BRAVE_SEARCH_API_KEY")),
                "tavily": _present(_binding(runtime_env, "TAVILY_API_KEY")),
                "exa": _present(_binding(runtime_env, "EXA_API_KEY")),
            },
        ),
        _entry(
            "repository.read", "GitHub repository inspection", "server",
            implemented=True, configured=github_configured,
            enabled=github_configured, callable=github_configured,
            detail="Read-only repository inspection path; repository scope and GitHub permissions are checked only by an actual request.",
        ),
        _entry(
            "repository.self_improvement_pr", "Guarded self-improvement PR", "server",
            implemented=True,
            configured=github_configured and (ai_configured or openrouter_configured or pollinations_key_configured),
            enabled=github_configured and (ai_configured or openrouter_configured or pollinations_key_configured),
            callable=github_configured and (ai_configured or openrouter_configured or pollinations_key_configured),
            detail="Can propose an isolated PR when owner authentication and coding-provider requirements are met; merge and deploy remain separately approval-gated.",
            merge_or_deploy_automatic=False,
        ),
        _entry(
            "tool.calculator", "Calculator", "server",
            implemented=True, configured=True, enabled=True, callable=True,
            detail="Registered built-in arithmetic tool with schema validation and bounded expression evaluation.",
        ),
        _entry(
            "storage.private_r2", "Private R2 file storage", "server",
            implemented=True, configured=media_configured,
            enabled=media_configured, callable=media_configured,
            detail="Authenticated private object-storage routes; upload limits, quotas and connectivity still apply.",
        ),
        _entry(
            "media.image_generation", "Image generation", "server",
            implemented=True, configured=True,
            enabled=True, callable=True,
            detail="Authenticated endpoint uses Workers AI when available, then Pollinations; a keyless public fallback exists. Provider success is not pre-verified.",
            keyless_fallback=True,
            workers_ai_binding_configured=ai_configured,
            pollinations_key_configured=pollinations_key_configured,
        ),
        _entry(
            "media.video_generation", "Experimental video generation", "server",
            implemented=True, configured=True, enabled=True, callable=True,
            detail="Authenticated endpoint attempts a public keyless Hugging Face inference route and returns storyboard availability on failure; no reliable generation guarantee.",
            authentication="keyless",
            fallback="four-frame storyboard",
        ),
        _entry(
            "voice.web_speech", "Web Speech API voice mode", "client",
            implemented=True, configured=None, enabled=True, callable=False,
            detail="Browser/device speech input uses SpeechRecognition; spoken output prefers the server TTS endpoint and falls back to browser speechSynthesis. Browser support and microphone permission are unknown to this Worker.",
            client_capability=True,
            speech_input="browser SpeechRecognition API",
            speech_output="server TTS with browser speechSynthesis fallback",
        ),
        _entry(
            "offline.app_shell", "Offline app shell", "client",
            implemented=True, configured=None, enabled=True, callable=False,
            detail="Service worker caches the app shell and static assets with network-first/cache-fallback behavior; API endpoints are never cached.",
            client_capability=True,
            cache_policy="network_first",
        ),
        _entry(
            "offline.chat_history", "Offline chat history", "client",
            implemented=True, configured=None, enabled=True, callable=False,
            detail="IndexedDB stores conversation titles and message copies after authenticated reads; offline copies are read-only until reconnection.",
            client_capability=True,
            storage="IndexedDB",
        ),
        _entry(
            "offline.media_cache", "User-saved offline media", "client",
            implemented=True, configured=None, enabled=True, callable=False,
            detail="Users can explicitly save cloud files into device IndexedDB for offline opening; browser storage may be cleared or evicted and is not a guaranteed backup.",
            client_capability=True,
            storage="IndexedDB",
            user_initiated=True,
        ),
        _entry(
            "plugins.external_adapters", "External plugin adapters", "server",
            implemented=False, configured=False, enabled=False, callable=False,
            detail="No general external marketplace/MCP adapter is connected to the chat execution runtime; the built-in calculator is registered separately.",
        ),
    ]

    return {
        "schema_version": 1,
        "source": "worker_runtime_configuration_and_registered_code_paths",
        "provider_mode": mode,
        "semantics": {
            "implemented": "A code path exists in this Worker or its declared client surface.",
            "configured": "Required binding/credential is present; null means not knowable from the Worker.",
            "enabled": "The current route/policy permits this path.",
            "callable": "An integrated execution path can be invoked; success is not implied.",
            "verified": "True only when successful execution evidence is attached for this request.",
        },
        "providers": providers,
        "capabilities": registry,
        "execution_evidence": {
            "provider_selected": None,
            "provider_request_succeeded": False,
            "research_executed": False,
            "research_usable_evidence": False,
            "repository_read_succeeded": False,
            "storage_operation_succeeded": False,
            "media_generation_succeeded": False,
        },
    }
