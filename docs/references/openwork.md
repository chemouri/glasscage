# OpenWork (different-ai/openwork) - desktop build + embedded OpenCode runtime

[OpenWork](https://github.com/different-ai/openwork) ([openworklabs.com](https://openworklabs.com))
is the open-source desktop alternative to Claude Cowork, built on an Electron
desktop shell with an embedded in-process `openwork-server` and bundled
`opencode` (`1.18.33`) + `opencode2` (`2.4.3`) sidecar engines.

This sandbox runs it inside the container on the virtual display (`DISPLAY=:99`)
alongside the Trae IDE, managed by the generic desktop-app controller
(`scripts/desktop-ctl.sh` + `scripts/desktop-apps/openwork.conf`).

## How it runs here

```
gcage openwork start        # launch on the virtual display (idempotent)
gcage openwork status       # version, process, CDP, login-state, paths
gcage openwork login        # ensure running + print noVNC & provider instructions
gcage openwork open         # print the two endpoints (noVNC URL, CDP URL)
gcage openwork stop|restart
gcage openwork update       # re-download OPENWORK_VERSION, sha256-checked, swap /opt/openwork
gcage openwork logs|backup|restore|version|home
gcage openwork run -- <args>  # pass args straight to /opt/openwork/openwork
```

- **Human use**: open `http://127.0.0.1:7900/vnc.html` (or `http://127.0.0.1:7900/`)
  and use the OpenWork window directly. On first launch, `desktop_seed_openwork`
  seeds the default workspace at `/scratchpad/openwork` (`Scratchpad (openwork)`)
  so all files and `.opencode/` state live on the host-mounted scratchpad rather
  than an ephemeral `~/OpenWork Chat` directory.
- **Sign-in & provider keys**:
  - Sign in to OpenWork Cloud / Den from the bottom-left **Sign in** button;
    `openwork://` OAuth and Connect-link callbacks from the sandbox browser
    (`scripts/desktop-browser.sh`) route straight back into the running app via
    XDG `devc-app-openwork.desktop` -> `desktop-ctl.sh openwork open-url %u`.
  - Or connect any LLM provider (Anthropic, OpenAI, Gemini, OpenRouter, xAI,
    Mistral, DeepSeek, or the local CLIProxyAPI / OmniRoute gateways) in
    **Connect more providers** / **Settings -> Providers**.
  - You can also drop `*.env` files into `/scratchpad/openwork/backup/env/*.env`
    (e.g. `anthropic.env`, `openai.env`); `desktop-ctl.sh` sources them
    automatically before launching the Electron process (the same pattern as
    OpenWork's Daytona `.devcontainer` `/daytona-secrets/*.env`).
- **Automation**: launched with `--remote-debugging-address=127.0.0.1
  --remote-debugging-port=9336` and `OPENWORK_ELECTRON_REMOTE_DEBUG_PORT=9336`,
  so CDP answers on `http://127.0.0.1:9336/json/version` (loopback only).
- **Bundled `opencode` CLI**: `/usr/local/bin/opencode` symlinks to the
  bundled `/opt/openwork/resources/sidecars/opencode` binary so `opencode` is
  also directly runnable from any container shell.

## Install / layout

- Image layer behind `INSTALL_OPENWORK=1` (`.devcontainer/tools.env`):
  downloads `openwork-linux-{x64,arm64}-<version>.tar.gz` from
  `https://github.com/different-ai/openwork/releases/download/v<version>/`,
  pinned to `OPENWORK_VERSION=0.18.76` with per-arch SHA-256 verification
  (`7a564513d89fe92f83a57d8ae7da9b8028aaf0cbf950e22d54a0a3a294fae281` on
  `x86_64`, `7895c51c31fcc9146b3bd9b511f1a4daec4c3cb344aa1f2223a08dfb2894a100`
  on `aarch64`), unpacks with `--strip-components=1` to `/opt/openwork`, and
  links `/usr/local/bin/openwork` + `/usr/local/bin/opencode`.
- Volumes (survive rebuild) + 120 s backup loop into `/scratchpad/openwork/backup/`
  and host `secrets/openwork/`:
  - `~/.config/com.differentai.openwork` (Electron `userData`: Cookies, Local
    Storage, `openwork-workspaces.json`, `openwork-server-tokens.json`,
    `openwork-server-state.json`, vault keys)
  - `~/.config/openwork` (`server.json`, `runtime.sqlite`, `tokens.json`,
    `env.json`, `desktop-bootstrap.json`, `vault-encryption.key`)
  - `~/.openwork` (`openwork-server` runtime data)
  - `~/.config/opencode` (`opencode.jsonc`, `skills/`; `node_modules/` is
    excluded from backups)
  - `~/.local/share/opencode` (`auth.json`, `opencode.db`, `opencode-local.db`)

## Privacy, headless vault & update hardening

1. **Managed update policy (`/etc/openwork/policies.json`)**:
   OpenWork's Linux updater checks `/etc/openwork/policies.json` (must be owned
   by `root:root`, mode `0644`). The image and `desktop_seed_openwork` write
   `{"OpenWorkUpdateMode": "managed"}` there so the built-in updater is cleanly
   disarmed and never tries to overwrite root-owned `/opt/openwork`; use
   `gcage openwork update` instead.
2. **Telemetry & Sentry disabled**:
   - `OPENWORK_DESKTOP_SENTRY_DISABLED=1` and `OPENCODE_DISABLE_AUTOUPDATE=1`
     are set in `containerEnv` and `desktop_seed_openwork()`.
   - `/opt/openwork/resources/openwork-sentry.json` is rewritten with
     `{"dsn": null, "tracesSampleRate": 0}` at install and update time.
   - Any `$DESKTOP_CONFIG_DIR/analytics.v1.json` PostHog spool is purged on
     start.
3. **Headless Linux keyring (`gnome-keyring-daemon`) & vault encryption (`OPENWORK_ENCRYPTION_KEY`)**:
   - OpenWork's free model (**GPT-6 Luna / OpenWork Models (Free)**) uses `desktop-free-signer.mjs`, which refuses to mint `desktop-free-identity.bin` if Electron's `safeStorage.getSelectedStorageBackend()` returns `"basic_text"`.
   - `scripts/display-ctl.sh` starts a persistent user D-Bus session bus (`unix:path=/shared/logs/dbus-session.sock`) and an unlocked `gnome-keyring-daemon` (`org.freedesktop.secrets`), and `scripts/desktop-ctl.sh` passes `--password-store=gnome-libsecret` to Electron apps. This gives OpenWork a real `gnome_libsecret` backend in the headless container so **GPT-6 Luna (Free)** is immediately ready (`state: "ready"`, `$0.10` daily allowance), with `~/.local/share/keyrings/` backed up alongside `desktop-free-identity.bin`.
   - Additionally, `desktop_seed_openwork()` generates a persistent 256-bit key in `~/.config/openwork/vault-encryption.key` (mode `0600`) and exports `OPENWORK_ENCRYPTION_KEY` + `OPENWORK_GOOGLE_WORKSPACE_ALLOW_PLAINTEXT_VAULT=1` for local managed MCP vaults.
4. **Sentinel (network-level backstop)**:
   The `openwork` entry in `.devcontainer/sentinel/egress.yaml` matches
   processes `openwork`, `opencode`, and `opencode2` fail-closed: allows
   `*.openworklabs.com`, `*.opencode.ai`, `models.dev`, LLM provider APIs/OAuth,
   GitHub, and `registry.npmjs.org`; blocks `*.sentry.io`,
   `*.ingest.us.sentry.io`, and `*.posthog.com`.
