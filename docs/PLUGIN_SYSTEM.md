# AETHER Plugin System

AETHER remains a single deployable Python Worker (modular monolith). Plugins are
capabilities registered inside that application, not separately deployed
microservices.

## Security model

- Plugins are explicitly registered in application code. No dynamic imports,
  arbitrary package installation, or remotely supplied executable code.
- Every plugin action declares a JSON input schema and required permissions.
- Every execution is scoped to the authenticated AETHER owner.
- A plugin must be enabled for the owner and all declared permissions must be
  granted before its handler can run.
- Actions marked `requires_approval` cannot run until the owner approves that
  exact action invocation.
- Plugin configuration is reserved for authenticated encryption; plaintext
  credentials must never be stored in D1.
- Tool results and execution events must be bounded and recorded.
- External content (web pages, documents, messages) is untrusted input, never
  executable instructions.

## Current implementation

- `cloudflare/src/plugin_registry.py`: typed manifests, explicit handler
  registration, permission checks, enablement checks, and approval gates.
- `cloudflare/migrations/0005_plugin_foundation.sql`: per-owner installation
  settings, action approval records, and execution audit events.
- `tests/test_plugin_registry.py`: verifies permissions, disabled-plugin
  rejection, duplicate registration, and approval requirements.

The registry is infrastructure only. No external plugin is exposed as active
until its handler, input validation, permission grant, audit record, and
owner-facing controls are implemented and tested.

## Planned capability sequence

1. Read-only web research and URL extraction.
2. User-approved file operations in the AETHER workspace.
3. Code workspace: inspect files, propose patches, run tests in an isolated
   environment, and present a diff.
4. Git integration with explicit branch/commit approval.
5. Additional integrations through separately reviewed adapters.

## Self-improvement boundary

AETHER may draft changes to its own source, explain the impact, and run
automated checks in an isolated workspace. It must not silently modify the
production branch, deploy itself, change secrets, or grant itself permissions.
Production changes require a human-visible diff and explicit approval. This
keeps autonomous coding useful without allowing a prompt or malicious document
to take control of the production system.
