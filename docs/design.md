# Desktop app design

The Juice desktop app is a three-pane window in the style of a native macOS app, built with
Tauri 2 so the same app ships on macOS, Windows and Linux.

```
+-----------------+-------------------------------------+----------------------+
| Juice.lab       | Lab VNet Bicep module   [Claude|Local] [Sonnet 5.5 v] [+] |
+-----------------+-------------------------------------+----------------------+
| Search chats    |                                     | In this chat         |
|                 |          Write a Bicep module ... > |                      |
| > Lab VNet ...  |                                     | PULL REQUESTS        |
|   1 PR · 2 files| < Module builds clean ...           |  #12 Hub VNet module |
|   NAS backup    |   PS> az bicep build ...            |  Open · Checks run.. |
|   Azure cost    |                                     | ARTIFACTS            |
|   Proxmox       |                                     |  What-if summary     |
|                 |                                     | FILES                |
| (J) Juice       | [ Ask the agent ...            (^) ]|  hub-vnet.bicep  new |
+-----------------+-------------------------------------+----------------------+
```

## Layout

- **Sidebar:** search, recent chats with a count of what each produced ("1 PR · 2 files"),
  and the signed-in user at the bottom.
- **Toolbar:** chat title and repo, a Claude / Local toggle, and a model picker that lists
  Claude models (Opus 5.5, Sonnet 5.5, Haiku 5.5, Fable 5.2) or the models installed in
  Ollama / LM Studio. Each provider remembers its own pick.
- **Conversation:** user and agent bubbles, with tool calls shown as compact `PS>` lines.
- **Inspector ("In this chat"):** pull requests with open/merged and check status, artifacts,
  files with diff size, and links. It fills itself from tool calls; nothing is added by hand.

## Look

- Dark theme by default, light theme available.
- Azure blue accent (`#0f6cbd`), system font stack (SF Pro on Mac, Segoe UI on Windows),
  Cascadia Code for code and commands.

## How the inspector stays current

| Resource | Captured from | Kept up to date by |
| --- | --- | --- |
| Pull requests | GitHub tool calls that open or push to a PR | GitHub webhooks, polling as a fallback |
| Artifacts | Documents or pages the agent publishes | Updated on republish |
| Files | Files written or edited by tools | File watcher on the chat's folder |
| Links | URLs fetched with `http_get` | Static |

Data lives in the `resources` table (`src/juice/store.py`); the app subscribes over a
WebSocket so the panel and streamed replies update live.

## How it runs (v0.2)

```
Juice.app (Tauri 2, Rust)  --spawns-->  juice-server (bundled Python, PyInstaller)
   web UI in desktop/src   <--REST + WebSocket on 127.0.0.1:<random port>-->  FastAPI
                                                     |
                                       agent loop, providers, SQLite store, keychain
```

- On launch the Rust shell picks a free localhost port and a random token, starts the
  `juice-server` sidecar with them, and gives both to the UI (`server_info` command).
  Every request must carry the token, so other local programs and web pages can't use it.
- The sidecar exits when the app does (it watches the app's process ID).
- REST: `/api/chats` (list, search, create, rename, delete), `/api/chats/{id}` (messages
  and resources), `/api/models`, `/api/config`, `/api/secrets/{provider}`.
- WebSocket `/api/chats/{id}/ws`: the UI sends `{"type":"send","text":..,"model":..}` and
  gets `started`, `text`, `tool`, `tool_done`, then `done` (with the updated chat) or `error`.
- Switching model mid-chat replays the saved conversation into the new provider.
- v0.2 limits: replies arrive per agent step, not token by token; the inspector fills with
  files the agent read and links it fetched. PRs and artifacts arrive with MCP tools (P2).
