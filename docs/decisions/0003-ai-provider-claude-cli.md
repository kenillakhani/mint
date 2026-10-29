# 0003: AI through the Claude CLI, behind a provider interface

**Status:** accepted, 2026-10-29

## Context
The user wants Claude through the local `claude -p`. We verified this on CLI 2.1.299:
- `--output-format json --json-schema <schema>` returns a CLI-validated `structured_output`, along with
  `total_cost_usd`, `duration_ms` and `modelUsage`.
- The login state can expire; the CLI then reports "OAuth session expired" as `is_error`.

## Decision
- `ai/provider.py` defines the `AIProvider` protocol. `ClaudeCLIProvider` is one implementation; `FakeProvider`
  serves tests; `DisabledProvider` is the explicit off switch.
- The model alias comes from config (`ai.model`), never from code.
- **Sandbox:** `--tools ""`, `--strict-mcp-config`, `--no-session-persistence`, `--disable-slash-commands`, our
  own `--system-prompt`, an empty temp working directory (no project CLAUDE.md), and `--max-budget-usd` per call.
- **Tasks** are versioned prompt files plus Pydantic output models. They are validated twice: by the CLI schema
  and by Pydantic. Post-validation checks citations against the provided fact IDs.
- **Cache key:** sha256(task, version, provider, model, system prompt, rendered prompt), with a TTL from config.
  Every call, cache hit and failure is logged to `ai_calls` with its cost.
- **AI never produces stored numbers.** Its outputs are interpretations stored as `hypothesis`/`speculative`
  edges or displayed as labelled notes.

## Consequences
- Cheap (about $0.03 per call) and reproducible.
- **Swappable:** an Anthropic API or local-model provider only needs `complete_json`.
- **Cost:** each call takes about 15 s, so it is not suited to bulk classification of thousands of items. Batch
  prompts or a direct API provider can be added when news ingestion needs throughput.
