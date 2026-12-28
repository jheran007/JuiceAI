# Security

## Reporting a vulnerability

Please open a [private security advisory](https://github.com/jheran007/JuiceAI/security/advisories/new)
rather than a public issue.

## How Juice handles risk

- **No secrets in the repo.** Keys come from environment variables or the OS keychain.
  `.env` files are git-ignored, and CI runs a secret scan (gitleaks) on every push and PR.
- **Read-only tools by default.** Juice ships only `read_file`, `list_dir`, `http_get`
  and `web_search` in chats. Nothing can delete or run commands yet.
- **Writing only in saved jobs, only where listed.** A job's settings name the exact files or
  folders it may write. Only `.md` and `.txt` files are allowed, and the old version is
  copied to a backup folder before each change. A job runs without anyone watching and may
  read the web, so give it a workspace that holds only what it needs.
- **Workspace jail.** File tools resolve paths and refuse anything outside the workspace
  folder, including `..` and symlink escapes.
- **No LAN probing by default.** `http_get` allows only http/https, checks every redirect,
  caps response size, and refuses private, loopback, link-local, Tailscale and metadata
  addresses unless `JUICE_ALLOW_PRIVATE_HTTP=1` is set.
- **Home folder off by default in chats.** `juice chat` started in your home folder gets no
  file tools unless you pass `-w`, because the same agent also reads the web.
- **Web search goes to your own server.** `web_search` only calls the SearXNG address you
  set. The model controls the query, which still reaches the search engines behind it.
- **Prompt injection.** The system prompt tells the model to treat tool output as data.
  This reduces but does not remove the risk, which is why write and shell tools will run in
  a container and behind an approval prompt (roadmap P2 and P5).
- **Bounded runs.** Every run has a step limit.
- **Least-privilege CI.** Workflows run with read-only `contents` permission.
