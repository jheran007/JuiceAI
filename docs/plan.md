# Juice project plan

Juice is a small, self-hosted agent harness in Python that runs the same on macOS, Windows
and Linux, talks to Claude and local models, uses MCP for tools, and grows into a desktop
chat app that tracks each chat's PRs, artifacts and files.

## Goals

- One CLI that works identically on Mac, Windows and Linux.
- Pluggable model providers: Claude (hosted) and local models (Ollama, LM Studio), switchable
  per chat or per workflow step.
- Tools exposed through MCP, so existing MCP servers plug in without custom code.
- A desktop chat app with a clean, native-feeling look on all three OSes, where every chat
  shows the PRs, artifacts, files and links it produced beside the conversation.
- Workflows as YAML files, triggered by hand, on a schedule or by a webhook.
- Safe by default: tools that change things run in a sandbox or ask for approval.
- Every run logged and replayable.

## Non-goals for v1

- Mobile apps.
- Multi-user auth or tenancy.
- Training or fine-tuning models.

## Architecture

| Component | Choice |
| --- | --- |
| Agent loop | Our own loop (`src/juice/loop.py`), model-agnostic |
| Claude | Official `anthropic` SDK |
| Local models | OpenAI-compatible endpoint (Ollama, LM Studio, vLLM) |
| Tools | Built-in read-only tools now; MCP Python SDK next |
| Desktop app | Tauri 2 with a Mac-style web UI, talking to the Python core over a local API |
| Local API | FastAPI + WebSockets |
| State | SQLite: chats, messages, tool calls, resources |
| Secrets | Environment variables or the OS keychain, never files |
| Sandbox | Docker or Podman for shell and write tools |
| Observability | Structured logs, then OpenTelemetry |

## Roadmap

| Phase | Name | Exit test |
| --- | --- | --- |
| P0 | Foundations | `uv run juice version` works on Mac, Windows and Linux in CI; keys load from the keychain |
| **P1** | **Minimal agent loop** | `juice chat` works with Claude and a local model, uses `read_file` and `http_get`, logs to SQLite |
| P2 | Tools through MCP | MCP servers from a config file; approval prompt for write tools; PRs, files and links recorded per chat |
| P3 | Chat app and tracking | Tauri app on all three OSes; each chat's inspector shows its PRs (live check status), artifacts and files |
| P4 | Workflows | Two real workflows run from YAML, mixing a local model and Claude |
| P5 | Sandbox and triggers | Shell steps run in a container; schedule and webhook triggers; cost caps |
| P6 | Observability and polish | Failed runs can be inspected and re-run; traces in Grafana or Azure Monitor |

P0 and P1 are done in v0.1.

## Open questions

- Model mix and monthly API budget.
- Host hardware for local models (GPU or Apple Silicon, RAM/VRAM).
- First two or three real workflows.
- One always-on server versus a full install per machine.
- Azure integration (Key Vault, Azure OpenAI, Azure Monitor) or fully local.
