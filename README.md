# Juice

Juice is a self-hosted AI agent harness for the homelab. It runs the same on macOS, Windows
and Linux, talks to both Claude and local models (Ollama, LM Studio, llama-server), and
comes as **Juice.lab**, a desktop terminal launcher for Claude Code, Ollama, Hermes and
other agent CLIs, plus its own `juice` command line agent.

> Status: **v0.4**. The desktop launcher, terminal chat and web search work today; MCP tools,
> workflows and the sandbox come next. See the [roadmap](docs/plan.md).

## Desktop app (Juice.lab)

A terminal launcher for your AI agents. The main pane is a real terminal; open a session
with **Claude Code**, **Ollama**, **Hermes**, the **Juice** agent or a plain shell from the
button at the top right (edit the launchers in Settings). The left pane keeps every session,
newest first, with a count of the **pull requests** and **claude.ai artifacts** it produced,
picked up from links that appear in the terminal. Click a past session to read its output
again or **Run again** in the same folder.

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

Sessions run in your login shell (zsh/bash on macOS and Linux, PowerShell on Windows), so
the tools on your `PATH` in Terminal work here too. History is stored in the app's data
folder (`~/Library/Application Support/lab.juice.desktop` on macOS). See
[docs/design.md](docs/design.md).

## What works now

- `juice chat` is an ongoing chat in the terminal; `juice chat "<task>"` runs one task. Both
  work with Claude or a local model, and any chat can be picked up again later.
- Built-in, read-only tools: `read_file` and `list_dir` (limited to a workspace folder),
  `http_get` (public URLs only by default, web pages as plain text) and `web_search`
  (through your own [SearXNG](https://docs.searxng.org/) server).
- Saved jobs: instructions the agent runs by itself, by hand or on a schedule.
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
juice chat                 # chat; /help lists the commands, Ctrl-C stops an answer
juice chat --continue      # pick up the latest chat, or --resume <id>
juice chat "Summarise README.md" -w .
juice chat "What changed in the latest Ollama release?" -m claude:sonnet
juice chat "List the files here and describe each" -m local:qwen3:32b -w ~/scripts
juice models     # Claude aliases plus whatever your local server has
juice chats      # recent chats and the resources each produced
```

In your home folder, `juice chat` has no file tools unless you pass `-w <folder>`.

Model strings: `claude` (Claude Opus 5.5), `claude:opus|sonnet|haiku|fable`, a full Claude
model id after `claude:`, or `local:<model name>`.

## Jobs

A job is a prompt the agent runs on its own. Put two files in the `jobs` folder of Juice's
data folder (`juice jobs` prints the path), for example `morning.md` with the instructions
and `morning.toml`:

```toml
workspace = "~/Notes"               # the only folder its file tools can read
write = ["tracker.md", "drafts/"]   # what it may write; leave out for read-only
tools = ["job_boards"]              # optional extra tools
max_steps = 60
at = "07:00"                        # local time
days = "mon-fri"
```

```bash
juice job run morning         # run it now
juice job schedule morning    # run it at the time above (macOS; the Mac must be on)
juice job last morning        # read the last report
```

Every run starts a new chat and leaves a report in the workspace's `reports` folder.

The `job_boards` tools search open positions on company boards through the public feeds of
Greenhouse, Lever, Ashby and Workday. List the companies in `job-boards.txt` in the
workspace, one per line: `greenhouse gitlab GitLab` or `workday acme.wd5/Careers Acme Bank`.

## Configuration

Settings live in `config.json` in the data folder (`juice config show` prints the path).
Change them with `juice config set <key> <value>` or in the desktop app's Settings.
An environment variable, if set, wins over the file.

| Setting / variable | Default | Purpose |
| --- | --- | --- |
| `openai_compat_base_url` / `JUICE_OPENAI_COMPAT_BASE_URL` | `http://localhost:11434/v1` | Local model server |
| `default_model` / `JUICE_DEFAULT_MODEL` | `claude` | Model for new chats |
| `searxng_url` / `JUICE_SEARXNG_URL` | unset | SearXNG server for `web_search` (needs `json` in its `search.formats`) |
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
cd desktop && npm ci && npx tauri dev
cd src-tauri && cargo test        # session store and link detection
```

To work on the UI alone, run `npm run vendor` and serve `desktop/src` with any static
server (for example `python -m http.server -d desktop/src 5500`). In a plain browser the
UI uses a small fake backend with sample sessions.

To cut a release: bump `version` in `pyproject.toml` (and `src/juice/__init__.py`), merge,
then push a matching tag (`git tag v0.1.1 && git push origin v0.1.1`). The Release workflow
tests, builds and publishes the wheel and source archive to GitHub Releases.

## Docs

- [Project plan and roadmap](docs/plan.md)
- [Desktop app design](docs/design.md)
- [Security policy](SECURITY.md)

## License

[MIT](LICENSE)
