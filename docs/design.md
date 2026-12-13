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

## v0.3: terminal launcher

After trying v0.2, Juice asked for a different app: the main pane is a terminal where they
run Claude Code, Ollama, Hermes and similar CLIs, and the left pane lists session history
with the number of PRs and artifacts each session produced. The chat UI above is kept here
for reference only.

```
+-----------------+-------------------------------------------------------------+
| Juice.lab       | Claude Code · claude              [+ Claude Code | v] [gear]|
|                 | ~/Documents/JuiceAI · running                               |
+-----------------+-------------------------------------------------------------+
| Search sessions | IN THIS SESSION  (PR jheran007/JuiceAI#5) (Artifact Cww5..) |
| RUNNING         |-------------------------------------------------------------|
| > Claude Code   | juice@mbp JuiceAI % claude                                  |
|   (1 PR)        | * Welcome to Claude Code!                                   |
| TODAY           | > open a PR for the desktop app                             |
|   Bicep VNet    | * Opened https://github.com/jheran007/JuiceAI/pull/5        |
|   (2 PRs)       |                                                             |
| (J) Juice       |                                                             |
+-----------------+-------------------------------------------------------------+
```

How it works:

- Rust (`desktop/src-tauri/src/lib.rs`) opens a pseudo-terminal per session with
  `portable-pty`, runs the login shell and types the launcher's command once the shell has
  printed its prompt, so the shell stays open when the command exits.
- Output streams to xterm.js over a Tauri channel, is appended to `logs/<id>.log`, and is
  scanned for `github.com/<owner>/<repo>/pull/<n>` and `claude.ai/artifact/<id>` links
  (colour codes stripped, OSC 8 hyperlink targets kept, a link only counts once complete).
- `sessions.json` holds each session's title, launcher, folder, times, exit code and links.
  Double-click a session to rename it. Past sessions replay their saved output.
- Launchers and the start folder live in `settings.json` and are edited in Settings.
- No Python or network service is involved; the `juice` CLI is just one of the launchers.
