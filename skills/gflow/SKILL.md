---
name: gflow
description: Use when running, authenticating, querying, rotating tokens, or troubleshooting the gflow-cli Google Flow MCP and OpenAI-compatible image gateway in Glasscage.
---

# gflow (Google Flow Gateway)

`gflow` wraps `ffroliva/gflow-cli` inside the Glasscage devcontainer on default port `8008` (auto-probed `8008..8040` on both host and container).

## Core Workflow

1. Check status, bound port, and browser readiness:
   ```bash
   gcage gflow status
   gcage gflow doctor
   ```
2. Sign in interactively on the virtual desktop (auto-starts noVNC `:7900` and prints the tokenized URL):
   ```bash
   gcage gflow login
   ```
   To switch Google accounts, run `gcage gflow logout` and then `gcage gflow login` (or pass `--profile <name>` to keep multiple profiles).
   If local image/video uploads hit Flow's one-time upload-terms prompt (`exit 46`), run `gcage gflow cli auth accept-upload-terms` once yourself in a terminal as the account owner.
   Note: `gflow-cli` requires Google Chrome (`/opt/google/chrome/chrome` on `amd64`) or Chromium (`arm64` Playwright fallback). The container's Camoufox binary is Firefox/Gecko and cannot be used.
3. Get the endpoint URL and bearer token (never commit or log the token):
   ```bash
   URL="$(gcage gflow url)"
   KEY="$(gcage gflow key)"
   curl -H "Authorization: Bearer $KEY" "$URL/v1/models"
   ```
4. Connect an MCP client using `gcage gflow mcp` (Streamable HTTP at `/mcp` with `Authorization: Bearer <token>`).
5. Rotate credentials or back up/restore state:
   ```bash
   gcage gflow rotate
   gcage gflow backup
   gcage gflow restore
   ```

## Reference

See `docs/references/gflow.md` for architecture, egress allow/block rules, dynamic port seam details, and cache-pruned profile backups.
