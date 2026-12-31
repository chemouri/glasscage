#!/bin/bash
# Shared helper, sourced by backup-secrets.sh / restore-secrets.sh - not meant
# to be run directly. (container-path, secrets/-relative-path) pairs.
#
# post_install.py parses this same file, so this is the single source of truth:
# add a line here and backup, restore and fresh-container provisioning all pick
# it up. Anything omitted here is silently lost on rebuild, which is how the
# Claude oauthAccount and the agy onboarding state went missing.
#
# An entry whose BOTH sides end with "/" is a whole directory (recursively
# backed up / restored) - used for tools like the CLIProxyAPI gateway whose
# auth-token files are dynamically named. Everything else is a single file.
# shellcheck disable=SC2034
SECRET_PATHS=(
  "/home/vscode/.claude/.credentials.json:claude/.credentials.json"
  # Two different files. The one in $HOME is machine state; the one in
  # CLAUDE_CONFIG_DIR carries oauthAccount, and without it Claude asks you to
  # log in again even though the credentials restored fine.
  "/home/vscode/.claude.json:claude/home.claude.json"
  "/home/vscode/.claude/.claude.json:claude/configdir.claude.json"
  "/home/vscode/.claude/settings.json:claude/settings.json"
  "/home/vscode/.multica/config.json:multica/config.json"
  "/home/vscode/.gemini/antigravity-cli/antigravity-oauth-token:antigravity/antigravity-oauth-token"
  "/home/vscode/.gemini/antigravity-cli/settings.json:antigravity/antigravity-cli-settings.json"
  "/home/vscode/.gemini/antigravity-cli/installation_id:antigravity/installation_id"
  "/home/vscode/.gemini/config/config.json:antigravity/gemini-config.json"
  "/home/vscode/.gemini/config/mcp_config.json:antigravity/mcp_config.json"
  "/home/vscode/.gemini/config/projects/default-cli-project.json:antigravity/default-cli-project.json"
  # Onboarding state. Without these agy replays the whole post-onboarding
  # flow (usage mode, agent configuration, add workspace) on every rebuild.
  "/home/vscode/.gemini/antigravity-cli/jetski_state.pbtxt:antigravity/jetski_state.pbtxt"
  "/home/vscode/.gemini/antigravity-cli/cache/onboarding.json:antigravity/cache-onboarding.json"
  "/home/vscode/.gemini/antigravity-cli/cache/default_project_id.txt:antigravity/cache-default_project_id.txt"
  "/home/vscode/.gemini/config/import_manifest.json:antigravity/import_manifest.json"
  # CLIProxyAPI (AI Gateway) state, as a whole directory: config.yaml (with the
  # bcrypt-hashed management key + any provider/api keys), the plaintext
  # .management-key, and every provider OAuth token file.
  "/home/vscode/.cli-proxy-api/:cliproxy/"
  # OmniRoute (AI Gateway) state, also a whole directory: .env (JWT_SECRET,
  # API_KEY_SECRET and above all STORAGE_ENCRYPTION_KEY - without that last one
  # the database below is undecryptable), the dashboard password, the client
  # API key, and storage.sqlite holding every provider credential.
  #
  # docker cp of a live WAL database can be torn. This is the coarse safety
  # net; the authoritative copy is the sqlite3 ".backup" that omniroute-ctl.sh
  # writes to scratchpad/omniroute/backup/ every 60s.
  "/home/vscode/.omniroute/:omniroute/"
  # AIStudio2API (Google AI Studio Gateway) credentials: .env (PROXY_API_KEY,
  # ADMIN_PASSWORD) and auth/ (account credentials and leases).
  # runtime/ is deliberately NOT here: it holds the downloaded camoufox /
  # chrome ELF binaries, and secrets copies historically lost their exec bit
  # on backup/restore (chmod go-rwx), which broke camoufox with
  # "fork/exec camoufox-bin: permission denied". The runtime databases and
  # admin sessions ride in scratchpad/aistudio2api/backup/ instead (the ctl
  # script's WAL-safe loop), and the browser binary is re-downloaded on
  # demand. Never put an executable tree back into this list.
  "/home/vscode/.aistudio2api/.env:aistudio2api/.env"
  "/home/vscode/.aistudio2api/auth/:aistudio2api/auth/"
  "/home/vscode/.geminiweb/:geminiweb/"
  # gflow-cli (Google Flow MCP & OpenAI-compatible image gateway). Only config,
  # token env, and DB ride here — never /opt/gflow, Chrome binaries, or bulky
  # profile_*/ Chromium caches (gflow-ctl.sh's 60s sync loop keeps WAL-safe
  # gflow.db and cache-pruned profile_*/ auth dirs in scratchpad/gflow/backup/).
  "/home/vscode/.gflow/.env:gflow/.env"
  "/home/vscode/.gflow/config.toml:gflow/config.toml"
  "/home/vscode/.gflow/gflow.db:gflow/gflow.db"
  # Kimi Code. Listed file by file rather than as a directory on purpose: the
  # data dir also holds a 0-byte-to-hundreds-of-MB sessions/ store, a query-store
  # cache and telemetry spool, none of which belong in secrets/. The two that
  # carry the login are credentials/ (OAuth, see below) and config.toml (a
  # plaintext provider api_key, for a hand-configured provider); the rest is what
  # stops a fresh container replaying onboarding: the device identity, the region
  # marker, the TUI prefs, the completed-migration markers and the per-workspace
  # trust prompts.
  "/home/vscode/.kimi-code/config.toml:kimi/config.toml"
  "/home/vscode/.kimi-code/tui.toml:kimi/tui.toml"
  "/home/vscode/.kimi-code/mcp.json:kimi/mcp.json"
  "/home/vscode/.kimi-code/device_id:kimi/device_id"
  "/home/vscode/.kimi-code/region:kimi/region"
  "/home/vscode/.kimi-code/migrations-effort.json:kimi/migrations-effort.json"
  "/home/vscode/.kimi-code/workspaces.json:kimi/workspaces.json"
  # Persistent bearer token for `kimi web`'s local server (see appPort 58628).
  "/home/vscode/.kimi-code/server.token:kimi/server.token"
  "/home/vscode/.kimi-code/workspace-trust/:kimi/workspace-trust/"
  # `kimi login` (as opposed to a hand-pasted api_key) writes its OAuth tokens
  # here, one file per managed provider, named after it - "managed:kimi-code" ->
  # credentials/kimi-code.json. Dynamically named, hence a directory entry
  # rather than a file list, same reasoning as the gateways above.
  #
  # This is the entry that matters most and the easiest to miss: the access
  # token expires in 15 minutes and Kimi rotates it in place, so the file on
  # disk is only ever a few minutes old. What survives a rebuild is the refresh
  # token beside it - lose that and `kimi` sends you back through the browser
  # login even though config.toml restored perfectly. kimi-ctl.sh's 120s loop
  # backs the same directory up to scratchpad/kimi/backup/.
  "/home/vscode/.kimi-code/credentials/:kimi/credentials/"
  # Grok CLI. auth.json is the whole story here: it carries the OIDC access and
  # refresh tokens, and Grok rotates the access token roughly five minutes
  # before expiry - so re-run backup-secrets.sh after a long session, or rely on
  # the 120s loop in grok-ctl.sh that keeps scratchpad/grok/backup/ current.
  # downloads/ is a symlink into /opt and sessions live in the named volume;
  # neither belongs here.
  "/home/vscode/.grok/auth.json:grok/auth.json"
  "/home/vscode/.grok/config.toml:grok/config.toml"
  "/home/vscode/.grok/managed_config.toml:grok/managed_config.toml"
  "/home/vscode/.grok/requirements.toml:grok/requirements.toml"
  "/home/vscode/.grok/mcp.json:grok/mcp.json"
  # Kiro CLI. Two state locations, hence two roots: ~/.kiro is settings +
  # device registration (small, snapshotted whole), and the XDG data dir
  # holds data.sqlite3 - the secret-store DB that carries the Builder ID /
  # device-flow and social (Google/GitHub) tokens. That DB is the whole story:
  # lose it and `kiro-cli` sends you back through login. kiro-ctl.sh's 120s
  # loop keeps the same files current in scratchpad/kiro/backup/.
  "/home/vscode/.kiro/:kiro/home/"
  "/home/vscode/.local/share/kiro-cli/data.sqlite3:kiro/data.sqlite3"
  # Mistral Vibe CLI. The container has no OS keyring, so ~/.vibe/.env IS the
  # login (MISTRAL_API_KEY), written by the setup wizard or `devc vibe login`;
  # config.toml holds the settings. Small, so the whole tree rides along.
  "/home/vscode/.vibe/:vibe/home/"
  # Cursor CLI. ~/.cursor in the container is agent-only (no IDE here):
  # agent-cli-state.json plus dev-auth.json, the login `agent login` writes.
  "/home/vscode/.cursor/:cursor/home/"
  # Trae IDE (intl desktop build). The Electron profile at ~/.config/Trae
  # carries the login (Chromium Cookies/Local Storage + User/globalStorage's
  # state.vscdb); ~/.trae holds rules/MCP/skills. Cache dirs (Cache, GPUCache,
  # Code Cache, logs) and User/workspaceStorage are deliberately NOT listed -
  # the login state is small, everything else is re-derivable.
  # trae-ide-ctl.sh's 120s loop keeps the same files current in
  # scratchpad/trae/backup/.
  "/home/vscode/.config/Trae/Cookies:trae-ide/config/Cookies"
  "/home/vscode/.config/Trae/Network/:trae-ide/config/Network/"
  "/home/vscode/.config/Trae/Local Storage/:trae-ide/config/Local Storage/"
  "/home/vscode/.config/Trae/Session Storage/:trae-ide/config/Session Storage/"
  "/home/vscode/.config/Trae/IndexedDB/:trae-ide/config/IndexedDB/"
  "/home/vscode/.config/Trae/storage.json:trae-ide/config/storage.json"
  "/home/vscode/.config/Trae/machineid:trae-ide/config/machineid"
  "/home/vscode/.config/Trae/User/globalStorage/:trae-ide/config/User/globalStorage/"
  "/home/vscode/.config/Trae/User/settings.json:trae-ide/config/User/settings.json"
  "/home/vscode/.config/Trae/User/keybindings.json:trae-ide/config/User/keybindings.json"
  "/home/vscode/.trae/:trae-ide/home/"
  # Qoder IDE: only credential/config state, never ~/.qoder/extensions.
  "/home/vscode/.config/Qoder/Cookies:qoder-ide/config/Cookies"
  "/home/vscode/.config/Qoder/Network/:qoder-ide/config/Network/"
  "/home/vscode/.config/Qoder/Local Storage/:qoder-ide/config/Local Storage/"
  "/home/vscode/.config/Qoder/Session Storage/:qoder-ide/config/Session Storage/"
  "/home/vscode/.config/Qoder/IndexedDB/:qoder-ide/config/IndexedDB/"
  "/home/vscode/.config/Qoder/storage.json:qoder-ide/config/storage.json"
  "/home/vscode/.config/Qoder/machineid:qoder-ide/config/machineid"
  "/home/vscode/.config/Qoder/User/globalStorage/:qoder-ide/config/User/globalStorage/"
  "/home/vscode/.config/Qoder/User/settings.json:qoder-ide/config/User/settings.json"
  "/home/vscode/.config/Qoder/User/keybindings.json:qoder-ide/config/User/keybindings.json"
  "/home/vscode/.qoder/settings.json:qoder-ide/home/settings.json"
  "/home/vscode/.qoder/mcp.json:qoder-ide/home/mcp.json"
  "/home/vscode/.qoder/rules/:qoder-ide/home/rules/"
  "/home/vscode/.qoder/skills/:qoder-ide/home/skills/"
  "/home/vscode/.config/qoder-cli/.auth/:qoder-cli/home/.auth/"
  "/home/vscode/.config/qoder-cli/subscription_credentials.json:qoder-cli/home/subscription_credentials.json"
  "/home/vscode/.config/qoder-cli/settings.json:qoder-cli/home/settings.json"
  "/home/vscode/.config/qoder-cli/mcp.json:qoder-cli/home/mcp.json"
  "/home/vscode/.config/qoder-cli/rules/:qoder-cli/home/rules/"
  "/home/vscode/.config/qoder-cli/skills/:qoder-cli/home/skills/"
  # T3 Code (pingdotgg/t3code coding-agent control plane). The Electron app's
  # userData is ~/.config/t3code-v2 (NOT "T3 Code (Beta)" - observed live):
  # Cookies/Local Storage keep the provider sign-ins (t3code:// URL protocol).
  # ~/.t3 is the bundled server's state: userdata/ holds the credentials
  # (secrets/ = ed25519 cloud-link key pair, MCP-OAuth + server signing keys,
  # request salt; clerk/clerk-tokens.json = the sign-in session) plus agent
  # definitions; bin/, caches/ and worktrees/ are executable, disposable or
  # large trees and are excluded.
  "/home/vscode/.config/t3code-v2/Cookies:t3-code/config/Cookies"
  "/home/vscode/.config/t3code-v2/Local State:t3-code/config/Local State"
  "/home/vscode/.config/t3code-v2/Network/:t3-code/config/Network/"
  "/home/vscode/.config/t3code-v2/Local Storage/:t3-code/config/Local Storage/"
  "/home/vscode/.config/t3code-v2/Session Storage/:t3-code/config/Session Storage/"
  "/home/vscode/.config/t3code-v2/IndexedDB/:t3-code/config/IndexedDB/"
  "/home/vscode/.config/t3code-v2/Preferences:t3-code/config/Preferences"
  "/home/vscode/.t3/userdata/:t3-code/data/userdata/"
  "/home/vscode/.t3/usage-host-id:t3-code/data/usage-host-id"
  # OpenWork (different-ai/openwork desktop build + embedded openwork-server +
  # bundled opencode sidecars). Electron userData lives at
  # ~/.config/com.differentai.openwork (Cookies, Local Storage, workspaces,
  # server tokens, vault keys); ~/.config/openwork holds server.json,
  # runtime.sqlite, env.json, desktop-bootstrap.json and vault-encryption.key;
  # ~/.config/opencode + ~/.local/share/opencode hold OpenCode config, auth.json
  # and session DBs. Cache/GPUCache/logs are excluded. openwork-ctl.sh's 120s
  # loop keeps the same layout current in scratchpad/openwork/backup/.
  "/home/vscode/.config/com.differentai.openwork/Cookies:openwork/config/Cookies"
  "/home/vscode/.config/com.differentai.openwork/Network/:openwork/config/Network/"
  "/home/vscode/.config/com.differentai.openwork/Local Storage/:openwork/config/Local Storage/"
  "/home/vscode/.config/com.differentai.openwork/Session Storage/:openwork/config/Session Storage/"
  "/home/vscode/.config/com.differentai.openwork/IndexedDB/:openwork/config/IndexedDB/"
  "/home/vscode/.config/com.differentai.openwork/openwork-workspaces.json:openwork/config/openwork-workspaces.json"
  "/home/vscode/.config/com.differentai.openwork/workspace-state.json:openwork/config/workspace-state.json"
  "/home/vscode/.config/com.differentai.openwork/openwork-server-tokens.json:openwork/config/openwork-server-tokens.json"
  "/home/vscode/.config/com.differentai.openwork/openwork-server-state.json:openwork/config/openwork-server-state.json"
  "/home/vscode/.config/com.differentai.openwork/session-pins.v1.json:openwork/config/session-pins.v1.json"
  "/home/vscode/.config/com.differentai.openwork/window-state.json:openwork/config/window-state.json"
  "/home/vscode/.config/com.differentai.openwork/local-managed-mcp-vault-key.bin:openwork/config/local-managed-mcp-vault-key.bin"
  "/home/vscode/.config/com.differentai.openwork/desktop-free-identity.bin:openwork/config/desktop-free-identity.bin"
  "/home/vscode/.config/com.differentai.openwork/private-values.json:openwork/config/private-values.json"
  "/home/vscode/.config/com.differentai.openwork/private-value-sources.json:openwork/config/private-value-sources.json"
  "/home/vscode/.config/com.differentai.openwork/private-value-standing/:openwork/config/private-value-standing/"
  "/home/vscode/.config/com.differentai.openwork/browser-file-grants/:openwork/config/browser-file-grants/"
  "/home/vscode/.config/com.differentai.openwork/connect-link-seen.json:openwork/config/connect-link-seen.json"
  "/home/vscode/.config/openwork/server.json:openwork/home/server.json"
  "/home/vscode/.config/openwork/runtime.sqlite:openwork/home/runtime.sqlite"
  "/home/vscode/.config/openwork/tokens.json:openwork/home/tokens.json"
  "/home/vscode/.config/openwork/env.json:openwork/home/env.json"
  "/home/vscode/.config/openwork/desktop-bootstrap.json:openwork/home/desktop-bootstrap.json"
  "/home/vscode/.config/openwork/connect-state.json:openwork/home/connect-state.json"
  "/home/vscode/.config/openwork/vault-encryption.key:openwork/home/vault-encryption.key"
  "/home/vscode/.config/openwork/engine-v2-preview.json:openwork/home/engine-v2-preview.json"
  "/home/vscode/.config/openwork/opencode-v1/state/opencode.db:openwork/home/opencode-v1/state/opencode.db"
  "/home/vscode/.openwork/:openwork/server/"
  "/home/vscode/.config/opencode/opencode.jsonc:openwork/opencode-config/opencode.jsonc"
  "/home/vscode/.config/opencode/opencode.json:openwork/opencode-config/opencode.json"
  "/home/vscode/.config/opencode/skills/:openwork/opencode-config/skills/"
  "/home/vscode/.local/share/opencode/auth.json:openwork/opencode-data/auth.json"
  "/home/vscode/.local/share/opencode/opencode.db:openwork/opencode-data/opencode.db"
  "/home/vscode/.local/share/opencode/opencode-local.db:openwork/opencode-data/opencode-local.db"
  "/home/vscode/.local/share/keyrings/:openwork/keyrings/"
  # Strix (AI pentest agent). ~/.strix holds cli-config.json plus the ChatGPT
  # OAuth credentials from `strix auth login` - that state IS the login.
  "/home/vscode/.strix/:strix/home/"
  # Decepticon (red-team agent). ~/.decepticon/.env carries the provider API
  # key / OAuth tokens (written by `decepticon onboard`) - that IS the login.
  # The rest of the tree is compose/config/workspace scaffolding.
  "/home/vscode/.decepticon/:decepticon/home/"
  # OpenHack (AI source scanner + pentest harness). The tool runs in the host-side
  # operator container; its home (~/.openhack: provider keys, scans, findings)
  # lives under the host scratchpad, and `gcage openhack backup` archives it to
  # backup/openhack-home.tgz (owned by the host user) - that archive IS the login
  # and the findings, so it is what rides along into secrets/.
  "/scratchpad/security-tools/openhack/backup/:openhack/backup/"
  # REA (rea-agents). Persist user provider config JSON only (never /opt/hopper,
  # /opt/npm-global, /opt/rea-pwntools, or ~/.cache/rea).
  "/home/vscode/.config/rea/:rea/config/"
  # RiseupVPN. prefs is the one thing that is genuinely yours - chosen country,
  # autostart, kill switch. The client certificate is anonymous, short-lived
  # (~5 weeks) and re-fetchable from the provider without any credential, so it
  # is backed up as a convenience rather than a necessity; ca.crt and the
  # gateway list are pure cache and deliberately absent.
  "/home/vscode/.riseup-vpn/prefs:vpn/prefs"
  "/home/vscode/.riseup-vpn/client.pem:vpn/client.pem"
  # Devin CLI. credentials.toml carries login state (API server, tokens, user
  # and team ID); config.json carries CLI preferences and model selection;
  # mcp_config.json & mcp/ carry configured Model Context Protocol servers.
  "/home/vscode/.local/share/devin/credentials.toml:devin/credentials.toml"
  "/home/vscode/.config/devin/config.json:devin/config.json"
  "/home/vscode/.config/devin/mcp_config.json:devin/mcp_config.json"
  "/home/vscode/.local/share/devin/mcp/:devin/mcp/"
  # Glassgate (Sentinel) root-owned runtime/AI config and custom env snapshot
  # (/var/lib/sentinel, mode 0700/0600 root:root). ui.token and ca/ (ca.key) are
  # strictly excluded by backup-secrets.sh, restore-secrets.sh, and post_install.py
  # so they never enter host secrets/ (which is mounted :ro to vscode).
  "/var/lib/sentinel/config.yaml:sentinel/config.yaml"
  "/var/lib/sentinel/sentinel.env:sentinel/sentinel.env"
  "/var/lib/sentinel/semantic_rules.yaml:sentinel/semantic_rules.yaml"
  "/var/lib/sentinel/fingerprints.json:sentinel/fingerprints.json"
  "/var/lib/sentinel/dissector_rules.json:sentinel/dissector_rules.json"
  "/var/lib/sentinel/dissectors/:sentinel/dissectors/"
  "/var/lib/sentinel/protos/:sentinel/protos/"
  "/var/lib/sentinel/templates/:sentinel/templates/"
  "/var/lib/sentinel/creds/:sentinel/creds/"
)

# Relative path exclusions applied to recursive directory entries in
# SECRET_PATHS (backup-secrets.sh, restore-secrets.sh, post_install.py) so
# rebuilds stop copying/restoring disposable logs, DB backups, stale PID files,
# and command-host snapshots.
# shellcheck disable=SC2034
SECRET_EXCLUDED_DIRS=("logs" "call_logs" "db_backups" "toolhost/native-runcommand-snapshots")
# shellcheck disable=SC2034
SECRET_EXCLUDED_SUFFIXES=(".pid")
