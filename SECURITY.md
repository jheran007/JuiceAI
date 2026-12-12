# Security

## Reporting a vulnerability

Please open a [private security advisory](https://github.com/jheran007/JuiceAI/security/advisories/new)
rather than a public issue.

## How Juice handles risk

- **No secrets in the repo.** Keys come from environment variables or the OS keychain.
  `.env` files are git-ignored, and CI runs a secret scan (gitleaks) on every push and PR.
- **Read-only tools by default.** v0.1 ships only `read_file`, `list_dir` and `http_get`.
  Nothing can write, delete or run commands yet.
- **Workspace jail.** File tools resolve paths and refuse anything outside the workspace
  folder, including `..` and symlink escapes.
- **No LAN probing by default.** `http_get` allows only http/https, checks every redirect,
  caps response size, and refuses private, loopback, link-local and metadata addresses
  unless `JUICE_ALLOW_PRIVATE_HTTP=1` is set.
- **Prompt injection.** The system prompt tells the model to treat tool output as data.
  This reduces but does not remove the risk, which is why write and shell tools will run in
  a container and behind an approval prompt (roadmap P2 and P5).
- **Bounded runs.** Every run has a step limit.
- **Least-privilege CI.** Workflows run with read-only `contents` permission.
