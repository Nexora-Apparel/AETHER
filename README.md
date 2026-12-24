# AETHER

A next-generation autonomous personal AI agent featuring advanced reasoning, multi-agent orchestration, persistent memory, autonomous coding, browser automation, secure private storage, and self-correcting task execution.

AETHER is an open-source project focused on reliable task completion through model-agnostic orchestration, controlled tool execution, verification, persistent state, and a secure Android-first control client.

## Project documentation

- [Master architecture](AETHER_MASTER_ARCHITECTURE.md)
- [Model and dependency research](docs/DEPENDENCY_REVIEW.md)
- [Security model and threat assessment](docs/SECURITY_MODEL.md)

## Current status

**Architecture and research phase.** The repository currently contains design documents. A production backend, Android app, model integrations, and encrypted vault have not yet been implemented.

## Design principles

- Model/provider agnostic.
- Open-source-first and cost-aware.
- Modular monolith before any service split.
- Durable, resumable task execution.
- Tool permissions enforced by application code.
- Independent verification and bounded recovery.
- Private data and credentials excluded from source control.

## Contributions

Issues and pull requests are welcome. Read the architecture and security documents before proposing changes to execution, authentication, memory, or vault components.

Never submit real API keys, passwords, private files, vault contents, or production logs in issues or pull requests.
