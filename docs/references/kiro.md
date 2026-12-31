# Kiro CLI and the Kiro gateway plugin

Two ways to use [Kiro](https://kiro.dev) from this sandbox, on the same seams as
every other tool:

- **The `kiro-cli` agent CLI** (`/scratchpad/kiro`, `gcage kiro ...`) - same
  shape as kimi/grok: named volumes for its state, scratchpad for logs and
  credential backups, `gcage upgrade` support, Glasstap egress policy.
- **The `kiro` provider plugin for the CLIProxyAPI gateway** - expose your
  Kiro account as an OpenAI/Anthropic/Gemini-compatible API on
`http://127.0.0.1:8318` for every agent in the sandbox, managed by
`gcage cliproxy plugin ...`.

## The Kiro CLI

```bash
gcage kiro status        # version, paths, login state
gcage kiro login         # sign in - device flow, no browser needed
kiro-cli                # run it from /scratchpad/kiro (gcage shell)
```

`gcage kiro login` runs exactly `kiro-cli login --use-device-flow`: the
container has no browser, so the CLI prints a URL and a user code - open the
URL on the host (or phone), approve with your Google/Gmail (or GitHub)
account, enter the code. That is the only step that needs you; everything
after is non-interactive.

Kiro keeps its state in **two** places, both named volumes:

| Path | Contents |
| --- | --- |
| `~/.kiro` | settings (`settings/cli.json`), device registration |
| `~/.local/share/kiro-cli` | `data.sqlite3` - the secret-store DB: tokens (Builder ID, device-flow, social) **and** conversations |

`gcage kiro backup` snapshots both to `/scratchpad/kiro/backup/` (the DB via
`sqlite3 .backup` for a consistent copy; a 120s loop keeps it current because
tokens rotate), and `secrets/kiro/` carries the same across `gcage destroy`.
Restore happens automatically on a fresh container.

Headless chat logs land in `/scratchpad/kiro/logs/headless-chat.log`
(`KIRO_CHAT_LOG_FILE`, set in devcontainer.json); `gcage kiro logs tail`.

Version pin: set `KIRO_CLI_VERSION` in the environment before a rebuild, or
`gcage kiro update [X.Y.Z]` live. Toggle the whole tool with
`INSTALL_KIRO=0` in `.devcontainer/tools.env`.

## The gateway plugin

Two plugins in the [official CLIProxyAPI store](https://github.com/router-for-me/CLIProxyAPI-Plugins-Store)
bridge Kiro accounts into the gateway. **Pick by sign-in method** - this is
the one real difference:

| | `kiro4cpa` (AkkunYo) | `kiro-ha` (nguyenha935) |
| --- | --- | --- |
| **Google / GitHub social login** | ✅ live OAuth flow in its sign-in page | ❌ import/refresh only - its dialog offers Builder ID, IAM Identity Center, API key, refresh-token import, external-IDP import |
| Builder ID (device flow) | ✅ | ✅ |
| IAM Identity Center | ✅ | ✅ |
| Refresh-token / credential import | ✅ | ✅ |
| SDK generation | CLIProxyAPI v8 (native) | v7 SDK (loads fine on v8, schema-gated) |
| Notes | single maintainer | 6 contributors, largest test suite |

This sandbox ships with **`kiro4cpa` enabled** because the Gmail/Google
sign-in is what the owner uses; `kiro-ha` is installed but disabled - flip
them with the plugin seam below if you prefer Builder ID device flow.

### The plugin seam

```bash
gcage cliproxy plugin list        # what's installed, what's on
gcage cliproxy plugin add nguyenha935/kiro-cpa-plugin   # from GitHub releases
                                  # (aliases: kiro-ha, kiro4cpa)
gcage cliproxy plugin enable|disable <id>
gcage cliproxy plugin on|off      # master switch (all plugins)
gcage cliproxy plugin remove <id>
```

- `add` downloads the release archive **and refuses to install without a
  SHA-256 match** against the release's published checksum - a plugin runs
  inside the gateway process with full access to its credentials, so an
  unverified download is a supply-chain hole, not a convenience.
- Changes apply on the next `gcage cliproxy restart`. Plugin binaries live in
  the gateway's state volume (`~/.cli-proxy-api/plugins/linux/amd64/`) and ride
  the existing `secrets/cliproxy/` whole-dir backup.
- Both plugins register the same `kiro` provider, so keep only one enabled at
  a time.

### Safety net

A broken plugin must never take the LLM API for every agent down with it:

- CLIProxyAPI v8 skips a plugin it cannot load (dlopen/ELF failure) with a
  warning and serves on with the healthy ones.
- If a plugin still kills the whole process (panic at load, bad config hook),
  `cliproxy-ctl.sh` retries the start **once with the plugins master switch
  off** ("safe mode"), says so loudly, and prints the installed list - the
  gateway always comes back, and the culprit is one
  `gcage cliproxy plugin disable <id>` away. The event is recorded in
  `cliproxy-heal.log`.

### Models and the `kiro/` namespace

The plugin stamps `prefix: kiro` on the credential it writes, so every model
the account exposes is served **strictly** as `kiro/<model-id>` (the
sandbox's `force-model-prefix: true` makes prefixes non-optional - the bare
name is not reachable). Current catalogue, live from the gateway:

```bash
curl -H "Authorization: Bearer $(gcage cliproxy apikey)" \
  http://127.0.0.1:8318/v1/models | jq -r '.data[].id' | grep '^kiro/'
# kiro/auto  kiro/claude-haiku-4.5  kiro/claude-sonnet-4.5  kiro/deepseek-3.2
# kiro/glm-5  kiro/minimax-m2.1  kiro/minimax-m2.5  kiro/qwen3-coder-next
```

Point any agent at the gateway with the namespace, e.g. OpenAI
`base_url=http://127.0.0.1:8318/v1`, model `kiro/claude-sonnet-4.5`. The
prefix is per-credential - a second Kiro account can carry a different
prefix (set it in the WebUI's account editor) to route deliberately.

### Signing in with Google (the common case)

1. Open the management UI: http://127.0.0.1:8318/management.html (management
   key: `gcage cliproxy key`).
2. Find the Kiro (kiro4cpa) sign-in page - via the plugins panel or the
   provider's sign-in card - and start a **social / Google** sign-in.
3. It shows a portal URL (`https://app.kiro.dev/signin?...`). Open it in your
   host browser, pick Google, sign in with your Gmail account.
4. The browser lands on a dead `http://127.0.0.1:3128/...` page - that is
   expected (the redirect targets the Kiro IDE's loopback; there is no IDE
   here). **Copy the full URL from the address bar and paste it back** into
   the sign-in dialog.
5. The plugin exchanges the code for tokens and stores them as a CPA
   authentication file; the `kiro/...` models are now served on the gateway.

Builder ID instead: the dialog's device flow shows a code to enter at
`https://view.awsapps.com/start/#/device` - no browser inside the sandbox
needed either.

### Glasstap (Egress Policy)

`kiro-cli` / `kiro-cli-chat` traffic is governed by the `kiro` entry in
`shared/egress.yaml` (seed: `.devcontainer/sentinel/egress.yaml`): fail-closed
allowlist for the device-flow auth endpoints, the model runtime
(`runtime/management.*.kiro.dev`, `q.*.amazonaws.com`), the account portal
and self-update, plus GitHub for repo work; the OTLP telemetry endpoints are
blocked (Kiro degrades to a no-op exporter). Plugin traffic rides the
gateway's own process (`cli-proxy-api`), which is not matched by the entry -
the same is true for every provider plugin.
