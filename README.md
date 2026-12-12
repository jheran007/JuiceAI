# Juice

Juice is a self-hosted AI agent harness for the homelab. It runs the same on macOS, Windows
and Linux, talks to both Claude and local models (Ollama, LM Studio), and is built to grow
into a desktop chat app that tracks the PRs, artifacts and files each chat produces.

> Status: **v0.1, phase 1** of the [roadmap](docs/plan.md). The agent loop and CLI work
> today; MCP tools, the desktop app, workflows and the sandbox come next.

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

Local models need no key. Point Juice at your server if it is not Ollama on this machine:

```bash
export JUICE_OPENAI_COMPAT_BASE_URL=http://localhost:1234/v1   # LM Studio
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

| Variable | Default | Purpose |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | keychain | Claude API key |
| `JUICE_OPENAI_COMPAT_BASE_URL` | `http://localhost:11434/v1` | Local model server |
| `JUICE_HOME` | per-user data folder | Where `juice.db` lives |
| `JUICE_ALLOW_PRIVATE_HTTP` | unset | Set to `1` to let `http_get` reach LAN addresses |

## Development

```bash
uv sync
uv run ruff check .
uv run pytest
```

CI runs lint and tests on Ubuntu, macOS and Windows, plus a secret scan on every push.

To cut a release: bump `version` in `pyproject.toml` (and `src/juice/__init__.py`), merge,
then push a matching tag (`git tag v0.1.1 && git push origin v0.1.1`). The Release workflow
tests, builds and publishes the wheel and source archive to GitHub Releases.

## Docs

- [Project plan and roadmap](docs/plan.md)
- [Desktop app design](docs/design.md)
- [Security policy](SECURITY.md)

## License

[MIT](LICENSE)
