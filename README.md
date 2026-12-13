# Juice

Juice is a self-hosted AI agent harness for the homelab. It runs the same on macOS, Windows
and Linux, talks to both Claude and local models (Ollama, LM Studio, llama-server), and
comes as a desktop chat app, **Juice.lab**, plus a `juice` command line tool.

> Status: **v0.2**. The desktop app, agent loop and CLI work today; MCP tools (which fill
> in PRs and artifacts per chat), workflows and the sandbox come next. See the
> [roadmap](docs/plan.md).

## Desktop app (Juice.lab)

Three panes: your chats, the conversation, and an **In this chat** panel listing the pull
requests, artifacts, files and links each chat touched. Switch between **Claude** and
**Local** at the top and pick a model for each. Settings (gear icon) hold the local server
URL and your API keys (saved to the OS keychain).

Download the installer for your OS from the latest
[Desktop app workflow run](https://github.com/jheran007/JuiceAI/actions/workflows/desktop.yml)
(Artifacts section) or from a release:

| OS | File |
| --- | --- |
| macOS (Apple Silicon) | `Juice_<version>_aarch64.dmg` |
| Windows | `Juice_<version>_x64-setup.exe` |
| Linux | `.AppImage` or `.deb` |

The app is not signed with an Apple or Microsoft certificate yet. On macOS, if it says the
app "is damaged" or "can't be opened", run `xattr -cr /Applications/Juice.app` once. On
Windows, choose **More info → Run anyway** in SmartScreen.

The app bundles its own copy of the Juice engine, so it does not need Python or the CLI. It
shares chats, settings and keychain entries with the CLI.

How it fits together: the Tauri 2 shell (`desktop/`) starts the bundled Python server
(`juice-server`) on a random localhost port with a random token, and the web UI talks to it
over REST and a WebSocket per chat. See [docs/design.md](docs/design.md).

## What works now

- `juice chat "<task>"` runs an agent loop with Claude or a local model.
- Built-in, read-only tools: `read_file` and `list_dir` (limited to a workspace folder) and
  `http_get` (public URLs only by default).
- Every chat, message, tool call and token count is logged to a local SQLite file.
- A `resources` table records links (and later PRs, artifacts and files) per chat, ready for
  the desktop app's inspector panel.

## Install

Requires [uv](https://docs.astral.sh/uv/) (it fetches Python 3.12+ for you if needed).

Install the `juice` command from the latest release (macOS, Linux or Windows):

```bash
uv tool install git+https://github.com/jheran007/JuiceAI@v0.1.0
juice version
```

Or download the `.whl` from the [Releases page](https://github.com/jheran007/JuiceAI/releases)
and run `uv tool install ./juice-0.1.0-py3-none-any.whl`.

Upgrade later with `uv tool upgrade juice`; remove with `uv tool uninstall juice`.

### From source (for development)

```bash
git clone https://github.com/jheran007/JuiceAI.git
cd JuiceAI
uv sync
uv run juice version
```

PowerShell works the same way.

## Credentials

Juice never stores keys in files. It reads them from an environment variable or the OS
keychain (macOS Keychain, Windows Credential Manager, Linux Secret Service).

```bash
juice auth set anthropic             # prompts for the key, saves it to the keychain
# or, for a single session:
export ANTHROPIC_API_KEY=...         # PowerShell: $env:ANTHROPIC_API_KEY = "..."
```

Local models usually need no key (llama-server with `--api-key` does:
`juice auth set openai_compat`). Point Juice at your server if it is not Ollama on this
machine. This is saved in Juice's config file, so every shell and the desktop app use it:

```bash
juice config set openai_compat_base_url http://localhost:1234/v1   # LM Studio
juice config show
```

## Usage

```bash
juice chat "Summarise README.md" -w .
juice chat "What changed in the latest Ollama release?" -m claude:sonnet
juice chat "List the files here and describe each" -m local:qwen3:32b -w ~/scripts
juice models     # Claude aliases plus whatever your local server has
juice chats      # recent chats and the resources each produced
```

Model strings: `claude` (Claude Opus 5.5), `claude:opus|sonnet|haiku|fable`, a full Claude
model id after `claude:`, or `local:<model name>`.

## Configuration

Settings live in `config.json` in the data folder (`juice config show` prints the path).
Change them with `juice config set <key> <value>` or in the desktop app's Settings.
An environment variable, if set, wins over the file.

| Setting / variable | Default | Purpose |
| --- | --- | --- |
| `openai_compat_base_url` / `JUICE_OPENAI_COMPAT_BASE_URL` | `http://localhost:11434/v1` | Local model server |
| `default_model` / `JUICE_DEFAULT_MODEL` | `claude` | Model for new chats in the app |
| `workspace` / `JUICE_WORKSPACE` | home folder | Folder the app's file tools may read |
| `ANTHROPIC_API_KEY` | keychain | Claude API key |
| `JUICE_HOME` | per-user data folder | Where `juice.db` lives |
| `JUICE_ALLOW_PRIVATE_HTTP` | unset | Set to `1` to let `http_get` reach LAN addresses |

## Development

```bash
uv sync
uv run ruff check .
uv run pytest
```

CI runs lint and tests on Ubuntu, macOS and Windows, plus a secret scan on every push.
The Desktop app workflow builds the installers for all three.

Desktop app development (needs Rust and Node 22; on Linux also the WebKitGTK packages
listed in `.github/workflows/desktop.yml`):

```bash
uv run --with pyinstaller python packaging/build_sidecar.py   # bundles the Python server
cd desktop && npm ci && npx tauri dev
```

To work on the UI alone, run `juice serve` and open `desktop/src/index.html` through any
static server (for example `python -m http.server -d desktop/src 5500`), then browse to
`http://localhost:5500/?api=http://127.0.0.1:8765`.

To cut a release: bump `version` in `pyproject.toml` (and `src/juice/__init__.py`), merge,
then push a matching tag (`git tag v0.1.1 && git push origin v0.1.1`). The Release workflow
tests, builds and publishes the wheel and source archive to GitHub Releases.

## Docs

- [Project plan and roadmap](docs/plan.md)
- [Desktop app design](docs/design.md)
- [Security policy](SECURITY.md)

## License

[MIT](LICENSE)
