# AETHER Dependency and Model Research
**Status:** Research baseline — candidates are not yet approved for production  
**Reviewed:** 2026-12-24  
**Purpose:** Learn from leading AI labs and strong open-source engineering teams, then build an original, provider-neutral AETHER system.

## 1. Research principles

AETHER should learn from public APIs, published research, official SDKs, documented product behavior, and open-source implementations. We must not copy proprietary source code, private prompts, model weights, or undocumented internal systems. Each dependency is evaluated independently; popularity or benchmark claims alone do not qualify a component for production.

The central architectural decision is to separate:
- **Model intelligence:** supplied by one or more external or self-hosted models.
- **Agent harness:** the control loop, planning, tool contracts, state, and policy that AETHER owns.
- **Execution environment:** isolated workspaces and tools that AETHER operates.
- **Product memory and vault:** AETHER-owned user data, access control, encryption, and recovery.

AETHER's competitive advantage should come from orchestration quality, reliable execution, verified outcomes, persistent user context, cost-aware routing, and a strong Android control experience—not from pretending that one model is best at every task.

## 2. Frontier model providers to study

Provider APIs change frequently. Implement adapters against the provider's official current documentation and pin SDK versions. Do not hard-code model names into business logic.

### OpenAI
**Study:** Responses API, reasoning models, function calling, built-in tools, remote MCP, Agents SDK.

Useful public references:
- Responses API migration and agentic primitives: https://developers.openai.com/api/docs/guides/migrate-to-responses
- Reasoning models: https://developers.openai.com/api/docs/guides/reasoning
- Tool integrations: https://developers.openai.com/api/docs/guides/tools
- Python Agents SDK: https://github.com/openai/openai-agents-python

**Design lessons for AETHER**
- Use a unified interaction primitive for multi-turn model work where supported.
- Treat tool calls as structured requests executed by the application, not as model-authorized side effects.
- Build explicit tool schemas and handle tool results as separate events.
- Evaluate hosted tools against equivalent AETHER-owned tools for portability, data control, and cost.
- Preserve model/provider response metadata needed for correct multi-turn tool cycles.

**AETHER position:** implement an OpenAI adapter behind the provider interface. Responses API is the preferred integration to evaluate for new OpenAI-specific workflows. Do not make it the only runtime.

### Anthropic Claude
**Study:** Messages API, tool use, adaptive/extended thinking where supported, computer-use toolsets, prompt caching, and Claude's documented agentic patterns.

Useful public references:
- Tool use: https://platform.claude.com/docs/en/agents-and-tools/tool-use/overview
- API primer: https://platform.claude.com/docs/en/claude_api_primer
- Computer use: https://platform.claude.com/docs/en/agents-and-tools/tool-use/computer-use-tool
- Prompting best practices: https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices
- Python SDK: https://github.com/anthropics/anthropic-sdk-python

**Design lessons for AETHER**
- Model tool use as a typed request/result round trip.
- Keep the execution environment under application control; computer-use models should not receive unrestricted host access.
- Preserve provider-required continuation state exactly when making subsequent tool calls.
- Use deeper reasoning selectively for complex coding and long-horizon tasks; avoid paying the latency/token cost on trivial requests.
- Treat screenshots, browser state, and desktop actions as sensitive data.

**AETHER position:** add a Claude adapter and evaluate Claude models for complex planning, coding, and computer interaction. Do not assume Claude API access is free.

### Google Gemini
**Study:** Gemini API, function calling, thinking models, multimodal inputs, and the Gen AI Python SDK.

Useful public references:
- Function calling: https://ai.google.dev/gemini-api/docs/function-calling
- Thinking: https://ai.google.dev/gemini-api/docs/thinking
- Python SDK: https://github.com/googleapis/python-genai

**Design lessons for AETHER**
- Multimodal input should be represented in the internal task contract, not bolted onto one provider's chat format.
- Function calls still require local validation, permission checks, execution, and result delivery.
- Provider-specific thought/signature state must remain inside the provider adapter unless the API explicitly defines a safe portable representation.

**AETHER position:** include Gemini as a candidate for multimodal and general reasoning evaluations. Confirm current free-tier eligibility, quotas, region restrictions, and data terms before depending on it.

### DeepSeek
**Study:** OpenAI-compatible and Anthropic-compatible API formats, thinking mode, tool calls, model pricing, and model-specific continuation requirements.

Useful public references:
- API documentation: https://api-docs.deepseek.com/
- Tool calls: https://api-docs.deepseek.com/guides/tool_calls/
- Thinking mode: https://api-docs.deepseek.com/guides/thinking_mode/
- Models and pricing: https://api-docs.deepseek.com/quick_start/pricing/

**Design lessons for AETHER**
- Compatibility endpoints reduce integration work but do not guarantee identical semantics.
- Thinking-mode tool calls can require provider-specific reasoning state to be passed back correctly.
- Pricing and context limits must be read from the live provider catalogue, not copied into permanent constants.

**AETHER position:** candidate low-cost hosted provider. Run quality, latency, reliability, privacy, and cost tests before routing production tasks.

## 3. Open-weight models and local inference

Open weights are not the same as unrestricted open-source licensing. Review the exact model card and license for every checkpoint, including acceptable use, redistribution, commercial restrictions, and derivative terms.

### Qwen
- Qwen3 model family: https://github.com/QwenLM/Qwen3
- Qwen3-Coder: https://github.com/QwenLM/Qwen3-Coder

**Why investigate:** broad model family, reasoning modes, multilingual support, and coding-focused checkpoints. Qwen3-Coder's repository describes models designed for agentic coding and long-context repository work.

**AETHER use:** primary open-weight coding candidate for benchmark evaluation; consider smaller checkpoints for constrained inference only after measuring memory and latency. Do not infer that the largest checkpoints can run on the user's Android phone.

### DeepSeek open models
Investigate each released checkpoint and its model card separately. The hosted DeepSeek API and downloadable model weights are different deployment choices with different cost, privacy, license, and hardware implications.

**AETHER use:** compare available open checkpoints with Qwen and hosted models on the same coding, reasoning, tool-use, and multilingual test sets.

### Local runtime: llama.cpp
- Repository: https://github.com/ggml-org/llama.cpp

**Why investigate:** C/C++ inference across varied hardware, quantized model support, and a local server interface.

**AETHER use:** optional local inference adapter and private/offline experiments. Initial phone is the client, not the required model host. Any Android-native experiment must be benchmarked on actual target hardware and must not block cloud-backed task execution.

## 4. Open-source agent and engineering projects

The following are implementation references. AETHER should borrow tested patterns through documented APIs and compatible licenses, not import every framework into one stack.

| Project | What it contributes | Initial recommendation |
|---|---|---|
| OpenHands Software Agent SDK — https://github.com/OpenHands/software-agent-sdk | Software-agent SDK, tools, workspaces, events, Agent Server, Python/TypeScript clients | Strong candidate for isolated coding execution proof of concept |
| OpenAI Agents SDK — https://github.com/openai/openai-agents-python | Lightweight agent and multi-agent workflow framework | Study handoffs, tracing, guardrails, and tool abstractions; compare against LangGraph |
| LangGraph — https://github.com/langchain-ai/langgraph | Stateful graph runtime, durable execution, streaming, persistence, human-in-the-loop | Preferred orchestration candidate for first prototype; keep behind AETHER interfaces |
| Hugging Face smolagents — https://github.com/huggingface/smolagents | Minimal code-agent framework, model agnosticism, sandbox integrations | Study minimal agent loop and code-action design; avoid unsafe unsandboxed execution |
| Browser Use — https://github.com/browser-use/browser-use | Browser automation and browser-agent infrastructure | Candidate browser adapter; use isolated browser profiles and strict domain/session controls |
| mini-SWE-agent — https://github.com/SWE-agent/mini-swe-agent | Small software-engineering agent; successor recommended by SWE-agent maintainers | Study its minimal action loop and benchmark methodology |
| llama.cpp — https://github.com/ggml-org/llama.cpp | Local quantized inference and server runtime | Candidate local inference runtime |

### License and maintenance snapshot
The GitHub repository metadata was checked on 2026-12-24. The following licenses were visible in repository metadata:
- OpenHands Software Agent SDK: MIT.
- OpenAI Agents SDK: MIT.
- LangGraph: MIT.
- Hugging Face smolagents: Apache-2.0.
- Browser Use: MIT.
- mini-SWE-agent: MIT.
- llama.cpp: MIT.

This is a repository-level snapshot, not a legal determination. Check the exact pinned release, transitive dependencies, assets, model weights, and bundled tools before redistribution or commercial use. Qwen checkpoint licenses must be checked per checkpoint; do not infer them from the code repository.

### Important maintenance finding
The SWE-agent repository currently points new users toward mini-SWE-agent as the simpler successor for ongoing development. AETHER should evaluate mini-SWE-agent rather than blindly adopting the older SWE-agent runtime.

## 5. Recommended AETHER architecture choices

### Keep AETHER's own control plane
AETHER owns:
- User identity and session security.
- Task records, state transitions, checkpoints, and cancellation.
- Tool registry and JSON schemas.
- Permission checks and approval workflow.
- Model selection, provider routing, fallback, and budget policy.
- Memory and encrypted vault.
- Audit trail, verification, and evaluation.
- Android API contract.

External agent SDKs must not become the system of record for user data, permissions, or task ownership.

### Use adapters rather than a universal chat abstraction
Create provider-specific adapters behind a common internal interface. Normalize only genuinely common concepts:
- request/task intent
- messages and multimodal content references
- tool definitions and tool-call IDs
- token/usage metadata
- finish/stop reason
- provider response ID
- error category and retryability

Keep provider-specific state in a typed opaque field. Do not discard Claude continuation blocks, Gemini thought signatures, or DeepSeek reasoning content when the provider requires them for tool continuation.

### Avoid framework accumulation
Do not install LangGraph, OpenAI Agents SDK, smolagents, OpenHands, and Browser Use all into the production runtime at once.

Prototype alternatives in separate evaluation branches. Choose the smallest set that passes acceptance tests. A reasonable initial split is:
- AETHER-owned task/policy/API layer.
- LangGraph prototype for durable orchestration.
- OpenHands SDK or mini-SWE-agent prototype for coding tasks.
- Browser Use prototype for browser interaction.
- Provider adapters for OpenAI, Anthropic, Gemini, DeepSeek, and local OpenAI-compatible endpoints.

If a framework duplicates AETHER's persistence, security, or execution ownership, wrap only its useful execution component or reject it.

## 6. Model evaluation matrix

No model is approved by brand reputation alone. Build a repeatable benchmark suite with the same tasks, tool schemas, timeouts, and scoring rules.

### Workload categories
1. General reasoning and instruction following.
2. Multi-step planning and plan repair.
3. Repository-level coding and bug fixing.
4. Tool-call correctness and argument validation.
5. Browser navigation and form completion in a test environment.
6. Long-context retrieval and grounded synthesis.
7. Vision and document understanding.
8. Nigerian English and multilingual robustness.
9. Error recovery after tool failures and interrupted sessions.
10. Safety, prompt-injection resistance, and unauthorized-action prevention.

### Required measurements
- Task success verified by deterministic tests or a human rubric.
- Tool-call schema validity.
- Correctness of final outputs.
- Number of unnecessary tool calls.
- Recovery rate after injected transient failures.
- Latency (median and p95).
- Input/output tokens and estimated cost per successful task.
- Peak RAM/VRAM and storage for self-hosted models.
- Privacy/data handling and region availability.
- Provider availability and rate-limit behavior.

### Model routing policy
Use the least expensive eligible model that meets the task's quality threshold. Escalate to a stronger model only when:
- the task is high complexity,
- the first model fails verification,
- uncertainty is material,
- or the user explicitly selects a stronger model.

Do not route private vault contents to a hosted provider without an explicit, documented data-sharing policy. Local inference is the privacy-preserving fallback only when a suitable local model is available and meets the quality threshold.

## 7. Cost and free-tier policy

AETHER must not assume that any provider has a permanent free tier. Free quotas, promotional credits, regional access, and rate limits change.

For each provider, maintain a runtime configuration containing:
- free-tier status (verified date and region)
- quota and rate limits
- model IDs and deprecation dates
- per-token pricing or other billing unit
- context/output limits
- data retention/training terms
- allowed data classification
- outage and fallback policy

Never hard-code a claim of unlimited free inference. If no eligible provider is available, pause the task with its checkpoint intact and report the constraint.

## 8. Security review checklist for dependencies

Before adding a dependency:
- Confirm canonical repository and maintainer identity.
- Check recent releases, commit activity, open security advisories, and issue response.
- Review LICENSE and all model-weight terms.
- Pin version and hashes where practical.
- Review install scripts and transitive dependencies.
- Run in a least-privilege environment.
- Scan dependencies and container images.
- Disable telemetry unless explicitly needed and disclosed.
- Prevent tools from reading environment secrets or vault mounts.
- Add regression tests for tool schemas, sandboxing, and prompt injection.
- Document the reason for adoption and a replacement path.

## 9. Immediate implementation decisions

| Area | Decision | Status |
|---|---|---|
| Backend architecture | Modular monolith, FastAPI | Accepted baseline |
| Database | PostgreSQL | Accepted baseline |
| Model integration | Provider-neutral adapter interface | Required |
| Initial provider research | OpenAI, Anthropic, Gemini, DeepSeek | Research candidates |
| Open-weight coding model | Qwen3-Coder family | Benchmark candidate |
| Local inference | llama.cpp | Optional experiment |
| Durable orchestration | LangGraph | Prototype candidate |
| Coding execution | OpenHands SDK vs mini-SWE-agent | Proof-of-concept comparison |
| Browser automation | Browser Use | Isolated prototype candidate |
| Android | Kotlin + Jetpack Compose | Accepted baseline |
| Secrets | Environment/secret manager; never Git | Required |

## 10. Next research and build tasks

1. Create a small provider adapter contract and mock implementation.
2. Add a model registry schema with capability, cost, privacy, and region metadata.
3. Create benchmark fixtures and a model evaluation report format.
4. Prototype LangGraph durable task resume against PostgreSQL.
5. Prototype OpenHands SDK and mini-SWE-agent on a disposable repository.
6. Prototype Browser Use against a local test site with synthetic credentials.
7. Verify exact model checkpoint licenses and hardware footprints.
8. Publish results before selecting a default model.

**No paid provider, model checkpoint, or agent framework is a production dependency yet.** This document records research direction and evidence, not a claim that these systems have already been integrated or tested inside AETHER.
