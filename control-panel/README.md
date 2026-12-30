# Glasscage Control Panel

A 100% offline, local Web Control Panel for Glasscage (`glasscage` or its short alias `gcage`).

## Quick Start

```bash
# In any interactive terminal, starts the Control Panel and opens your browser
glasscage

# Explicit subcommands (short alias: gcage)
gcage panel
gcage panel --tls          # Serve over Post-Quantum Hybrid TLS 1.3 (X25519MLKEM768)
gcage panel open           # Start detached in background and open browser
gcage panel status         # Inspect running instance
gcage panel url            # Print the authenticated one-click open URL
gcage panel stop           # Stop detached background instance
```

Non-interactive invocations (`glasscage` without a TTY, or `DEVC_NO_PANEL=1 glasscage`) preserve the classic CLI usage behavior and never hang scripts or CI.

## Security Architecture

- **Loopback-only binding**: Binds exclusively to `127.0.0.1` on an ephemeral (or explicit `--port`) socket.
- **DNS-rebinding protection**: Rejects any request whose `Host` header is not `127.0.0.1:<port>` or `localhost:<port>`.
- **Post-quantum symmetric security (128-bit PQ / Grover-resistant)**:
  - 256-bit CSPRNG one-time launch capability token exchanged at `/open?token=...` -> `302 /` (strips the token from the URL bar and browser history).
  - `HttpOnly; SameSite=Strict` session cookie authenticated with **HMAC-SHA3-256**.
  - Per-session 256-bit CSRF token (`X-Devc-CSRF`) + strict `Origin` & `Sec-Fetch-Site: same-origin` validation on all `POST` endpoints.
  - Explicit HTTP method allowlist (`GET`, `HEAD`, `POST` only; `405` otherwise).
- **Optional Post-Quantum Hybrid TLS 1.3 (`--tls`)**:
  - Ephemeral self-signed loopback certificate in a `0700` temp directory (cleaned up on exit).
  - Forces `TLSv1.3` with `X25519MLKEM768` hybrid ML-KEM-768 key exchange and `TLS_AES_256_GCM_SHA384` (on OpenSSL 3.5+).
- **100% Offline CSP**:
  - `default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`
  - Zero external fonts, CDNs, or third-party scripts.
- **Zero Arbitrary Shell Execution**:
  - Every backend action dispatches strictly allowlisted `devc` commands with `shell=False` and validated arguments.
  - Privileged (`sudo`, `host-port`, `wireshark`), interactive (`login`, `shell`), and destructive (`destroy`) workflows stay in the read-only **Safe Wizards** view as copyable commands.

## Layout & Capabilities

- **Overview**: Container status, quick-launch links (Virtual Desktop `:7900`, Glassgate `:8090` with on-demand auth token URL, AI gateways), live CPU/RAM/Disk KPIs, and one-click lifecycle actions.
- **Services & Desktop**: Control Virtual Display (`:99` / noVNC `:7900`), Desktop Apps (OpenWork, Trae IDE with CDP readiness), AI Gateways (CLIProxyAPI, OmniRoute, AIStudio2API, Gemini-Web2API), Glassgate (`sentinel`), and RiseupVPN (country switching, killswitch, IP check).
- **Vitals & Processes**: Live 60-sample SVG sparklines for CPU & RAM, per-mount disk usage (`/` and `/scratchpad`), and top running processes inside the container.
- **Tools & Profiles**: Switch `lean / default / full / security` profiles, toggle `.devcontainer/tools.env` switches, and spot live drift between `tools.env` and the built image.
- **Network & Storage**: Egress whitelist mode (`enforce`/`audit`), live domain policy tester, linked folders (`links/registry.json`), published `appPort`s, and dynamic port forwards.
- **Safe Wizards**: Copy-ready command templates for Wireshark/inspect, CLI logins, host-port forwarding, interactive shell, and safe teardown.
- **Integrations**: Interactive Skill Prompt Builder (`tool-integration`, `sentinel-network-monitor`, `host-webapp-access`, `glassgate`) so you can copy tailored prompts straight into Claude Code, OpenCode, or Antigravity.
- **Calm Ergonomics**: Dark & warm light themes, `S / M / L / XL` text scaling, shimmer loading skeletons, single-column focus per tab, keyboard shortcuts (`1`-`7`, `r`, `j`, `Esc`), and an async live SSE Activity Log Drawer.

## Structure

```
control-panel/
├── devc_panel.py          # Zero-dependency stdlib HTTP/PQ-TLS server & CLI
├── backend/
│   ├── security.py        # 256-bit session/CSRF, Host/Origin guards, optional X25519MLKEM768 TLS
│   ├── collectors.py      # TTL-cached parallel Docker & config telemetry
│   └── actions.py         # Strictly allowlisted async job runner + SSE log streaming
├── assets/
│   ├── index.html         # 100% offline SPA shell with layout-matched skeleton
│   ├── app.css            # Dark & warm light themes, S/M/L/XL typography, shimmer
│   └── app.js             # Side-panel SPA, sparklines, SSE job drawer, Prompt Hub
└── tests/
    └── test_backend.py    # Security, allowlist, and PQ TLS 1.3 handshake test suite
```

## Navigation

Collapse the navigation to an icon rail with the **«** button or the `[` key.
The preference survives reloads. Hover an icon for its label; all items remain
keyboard-accessible. Mobile keeps its existing menu button. The right-side
Activity Log continues to open and close independently.

## Versions and update checks

The sidebar and Tools page identify the loaded panel by project version, Git
commit, and code fingerprint. Hover the sidebar identifier to see its source
checkout. Restart the panel after updating its backend.

Tools show installed versions when safely discoverable. Desktop versions are
read from metadata files; GUI binaries are never launched to query versions.
Unknown versions are shown explicitly rather than guessed from configured pins.

**Check for updates** makes bounded, read-only requests to reviewed public
GitHub/npm/Qoder release endpoints. Normal refreshes do not contact registries;
results are cached for 15 minutes. A pulsing green dot means a newer stable
version was found; hover or focus it for details. Reduced-motion preferences
turn off the animation. Unsupported and unavailable checks are labeled separately.
Checks never install anything. Pinned apps need a reviewed pin/checksum update;
`gcage upgrade` does not override those pins.

The security dialog uses plain language; expand **Technical details** for algorithms.

## Tool updates and rebuilds

Services uses installed-state checks for desktop apps: enabled but missing apps
show **Not installed · Rebuild needed**, with Rebuild instead of Start. Disabled
apps link to Tools & Profiles. Backend checks also reject missing/disabled starts.

Installed, enabled tools with a detected newer release and reviewed management
command offer **Update**. No update button is shown without a detected update.
Claude uses its vendor update command and respects the configured Claude pin.
Pinned releases offer **Review update**, explaining the pin/checksum change and
rebuild required; reinstalling the current pin is not offered as an upgrade. Confirmation is required; jobs use fixed,
allowlisted `gcage <tool> update` arguments and stream into the Activity Log.
Updates are refused while another operation is running. In-place updates can
interrupt a tool and do not have automatic rollback. Missing tools require a
rebuild. Unsupported tools have no update button.

Reinstalling a pin does not select a newer upstream release. A reviewed pin and
checksum change plus rebuild is needed for those upgrades. The next rebuild
uses configured image versions, not necessarily a tool's live self-updated version.

## Profiles: preview before applying

Click a profile to inspect its included/excluded tools without changing settings.
Only **Apply** changes switches. Search profiles by name, or use the tool-list
profile filter. Each tool has expandable profile-membership labels.

CLI equivalents:
```sh
gcage profile list
gcage profile view coder       # read-only
gcage profile apply coder      # change switches, then rebuild
```
`gcage profile coder` remains a compatibility shortcut for Apply.

Profiles are auto-discovered from `.devcontainer/profiles/*.json`, shared by
CLI and UI. Add a file named with a lowercase slug:
```json
{
  "label": "My workflow",
  "summary": "Lean plus Qoder CLI",
  "extends": "lean",
  "include": ["qoder-cli"],
  "exclude": []
}
```
Use `"include": "*"` for all registered tools. Inheritance cycles and unknown
tools are rejected. Profile search, dropdown filtering, and expandable membership
lists accommodate large registries without hardcoded UI controls. New files are
loaded on refresh; local tool overrides still take precedence after Apply.

## Running Tests

```bash
python3 -m unittest -v control-panel/tests/test_backend.py
```
