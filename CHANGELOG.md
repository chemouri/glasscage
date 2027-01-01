# Changelog

All notable changes to Glasscage are documented in this file.
Versioning follows [Semantic Versioning](https://semver.org/); the current release version lives in `metadata.json`.

## [0.9.3] - 2027-01-01

### Fixed

- **Fixed `gcage up --prebuilt` `mktemp` template portability** (`scripts/gcage`): replaced `mktemp .../gcage-prebuilt.XXXXXX.json` (rejected by BusyBox/BSD `mktemp` on Wolfi/macOS) with `mktemp -d .../gcage-prebuilt.XXXXXX` + `devcontainer.json`, and added a CI guard in `scripts/tests/test_arch_guards.py` forbidding `XXXXXX.<ext>` templates.
- **Fixed Windows Git Bash & PowerShell host portability**:
  - Normalized `scripts/link-folder.py` `to_portable_path()` and `mounts` serialization (`as_posix()` + `json.dumps`) so Windows paths never write unescaped backslashes into `.devcontainer/devcontainer.json` (with guard test in `scripts/tests/test_arch_guards.py`).
  - Added WindowsApps exit-49 `python3` alias fallback (`python` / `py -3`) in `scripts/_tools.sh` (sourced by `scripts/gcage` and `scripts/forward-port.sh`).
  - Hardened `scripts/gcage-completion.ps1` against `$ErrorActionPreference = 'Stop'` stderr exceptions and `.cmd` shims (`gcage.cmd`, `glasscage.cmd`, `devc.cmd`), and made `control-panel/devc_panel.py` banner output encoding-safe on Windows `cp1252` consoles.

### Changed

- **Upgraded vendored Glasstap Linux binaries from `v0.6.0` to `v0.6.1`** (`amd64` + `arm64`, verified via release SHA-256 checksums in `scripts/update-glasstap-bin.sh --from-release v0.6.1`) and synced `skills/glasstap/SKILL.md`, `LICENSE.glasstap`, `NOTICE.glasstap`, `metadata.json`, `llms.txt`, Dev Container feature docs, and reference docs — adding `statsig_telemetry` L7 dissection, HAR 1.2 flow export (`gtap export --format har` / `?format=har`), `glasstap.decision v1` UI schema, and updated Rust dependencies.

### Added

- **PowerShell tab completion for `gcage` on Windows (`scripts/gcage-completion.ps1`)**: pure-ASCII `Register-ArgumentCompleter -Native -CommandName gcage,glasscage,devc` delegating to `__complete`, covered by the self-integrity manifest, documented in `docs/references/windows-wsl2.md`, and verified in `scripts/tests/test_completions.py` (#19).
- **Expanded `scripts/prebuilt_config.py` and Windows path normalization unit tests** (`scripts/tests/test_prebuilt_and_devcontainers.py`): offline coverage for `GCAGE_PREBUILT_IMAGE` overrides, JSONC comment/malformed override edge cases, and Windows Git Bash (`MSYSTEM`) `cygpath -w` `--override-config` conversion (#20).
- **`--json` output mode for `gcage link list` and `gcage forward list`** (`scripts/link-folder.py`, `scripts/forward-port.sh`, `scripts/gcage` `__complete`, `scripts/tests/test_link_and_forward_json.py`): emits structured JSON link and relay/appPort payloads while keeping default human-readable outputs unchanged (#21).
- **Linux rootless Docker & Podman compatibility notes guide** (`docs/references/linux-rootless.md`, linked from `README.md`): covers `DOCKER_HOST` / `XDG_RUNTIME_DIR/docker.sock`, `NET_ADMIN`/`NET_RAW` and `iptables` in user namespaces, UID/GID mapping on `/links` and `/scratchpad`, and Podman caveats (#22).
- **Offline Control Panel UI asset, modal ARIA, and keyboard shortcut regression tests** (`control-panel/tests/test_ui_assets.py`): pure Python stdlib `unittest` suite checking zero external asset URLs, `role="dialog"` / `aria-modal="true"` across all 5 modal kinds, dismissal handlers, shortcut bindings (`1`–`7`, `r`, `j`, `d`, `[`, `?`, `Esc`), and authenticated static asset serving (#23).
- **Reusable `gflow` explainer video walkthrough** (`docs/references/explainer-video-with-gflow.md`, linked from `docs/demo/README.md`): documents how to produce narrated, captioned product explainer videos inside Glasscage using `gflow` (CLI / MCP), Playwright HTML cards & live recordings, VHS terminal captures, procedural royalty-free ambient music with `ffmpeg` sidechain ducking, and collision-free `.srt`/`.ass` captions.
- **Linked standalone Glasscage explainer video (`v0.9.2` release asset)** and `.srt` captions from `README.md` and `docs/site/index.html` using a reusable streaming `<video>` window player (`docs/site/video-player.{js,css}`) and full-size standalone page (`docs/site/player.html`) with `Open in new tab`, `Full screen`, and HTTP byte-range streaming (zero download required, strict CSP `media-src`).

## [0.9.2] - 2027-01-01

### Added

- **macOS (Docker Desktop & OrbStack) setup & troubleshooting guide** (`docs/references/macos.md`, linked from `README.md`): covers Apple Silicon (`linux/arm64`) prebuilt images, VirtioFS file sharing, `host.docker.internal`, cloud VM `kern.hv_support: 0` remote Docker workarounds, and zsh completion checks (#15).
- **`--json` output mode for `gcage status` and `gcage profile show` / `view`**: emits structured container state, port mappings, and active profile/tool switches for scripts and coding agents, with dynamic `--json` completion candidates (#16).
- **Fish shell completion support (`scripts/gcage-completion.fish`)**: delegates to `gcage __complete`, wired idempotently into `gcage self-install`, CLI integrity manifest, and `gcage doctor` (#17).
- **Keyboard shortcuts cheatsheet modal (`?`) in the offline Control Panel** (`control-panel/assets/app.js`, `app.css`): press `?` (or click the topbar `?` button) to toggle an accessible shortcuts modal, plus `d` to run Doctor and backdrop click-to-dismiss (#18).
- **Expanded `scripts/doctor.py` unit test coverage** (`scripts/tests/test_doctor.py`): covers running vs. stopped container checks, security drift detection, mocked `--check-updates` (newer / equal / unreachable), and fish completion status (#14).

## [0.9.1] - 2026-12-31

### Added

- **Host prerequisite & security diagnostics (`gcage doctor` / `scripts/doctor.py`)**: mirrors Glasstap's `gtap doctor` workflow to check Docker, Git, Python 3.9+, Node.js 20+, `@devcontainers/cli`, optional `cosign`, CLI symlinks/`$PATH`, bash/zsh shell completions, CLI self-integrity manifest, installed vs. latest Glasscage release (`--check-updates`), vendored Glasstap binary SHA-256 integrity, container read-only mount boundaries, running workspace container, security-profile routing helper image (`gcage-sec-helper:*`), `gcage-sec-router`, security drift, and host Glasstap CA. Supports `--json` for agents/scripts and is wired as a **Run Doctor** button in the offline Control Panel hero actions (streaming live output via the Activity Log Drawer).

### Changed

- **Re-vendored official Cosign-signed `Correlens/glasstap v0.6.0` Linux binaries** (`amd64` + `arm64`, commit `7122a88`, verified via `SHA256SUMS.sigstore.json` bundle in `scripts/update-glasstap-bin.sh --from-release v0.6.0`), replacing the earlier local `b2eacbb` build.

### Fixed

- **Switched GHCR SBOM attestation in `.github/workflows/image.yml` to `actions/attest-sbom`** (`v4.1.0`, SHA-pinned) with gzip + keyless Cosign signing when the SPDX JSON exceeds GitHub's 16 MiB attestation limit, and moved `actions/attest-build-provenance` earlier so SLSA provenance is always published.
- **Fixed `features/src/glasstap/` scenario & rate-limit reliability**: added `features/test/glasstap/glasstap_default.sh`, resolved `latest` via the `releases/latest` redirect before `api.github.com`, and namespaced GHCR publish paths under `ghcr.io/chemouri/glasscage/features` and `ghcr.io/chemouri/glasscage/templates`.
- **Updated legacy "Sentinel" / `mitmproxy` / `GLASSGATE_*` doc jargon to Glasstap** across `docs/agy-egress-telemetry-analysis.md`, `SECURITY.md`, `docs/references/sentinel-ui.md` (also correcting the UI bind description from `0.0.0.0` to the container bridge interface), and 11 reference docs under `docs/references/`.

## [0.9.0] - 2026-12-31

### Added

- **Prebuilt multi-arch GHCR image workflow & `gcage up --prebuilt` support** (Q2 / Gate C3): added `.github/workflows/image.yml` to build native `linux/amd64` and `linux/arm64` images on tags (`v*`) and weekly schedules, merge into `ghcr.io/chemouri/glasscage:<tag>` / `:latest`, sign with keyless Sigstore `cosign`, attach an SPDX SBOM (`syft`), and attest SLSA build provenance. Added `.devcontainer/devcontainer.prebuilt.json`, `scripts/prebuilt_config.py`, and `gcage up [--prebuilt|--build]` (automatically using the verified GHCR image when available and uncustomized, verifying `cosign` signatures when installed, and falling back to local builds otherwise).
- **Glasscage Dev Container Template & Glasstap Feature** (Q3): added `src/glasscage/` (`devcontainer-template.json` with `desktop`, `firewallProfile`, and `agents` options, default `nopush://` git push blocking, and loopback port bindings) and `features/src/glasstap/` (installing SHA-256/Cosign-verified `Correlens/glasstap` releases, generating a unique container Root CA at runtime via `postStartCommand`, never bundled), along with `.github/workflows/devcontainers.yml` and unit/container regression tests (`scripts/tests/test_prebuilt_and_devcontainers.py`).

### Changed

- **Refreshed landing-site Control Panel screenshots (`control-panel-tools.png`, `control-panel-vitals.png`) and `1280x640` `docs/site/assets/social-preview.png`** with the new cage-and-gate logo and **Glasstap** (`0.6.0`) branding (replacing stale `0.3.0` / `Glassgate` / old-icon captures), and updated `og:image:width`/`og:image:height` in `docs/site/index.html`.
- **Trimmed transient package-manager caches in `.devcontainer/Dockerfile`** (`--no-cache` on `uv` installs, `apt-get clean` in Qoder/Chrome layers, and final cleanup of `uv`/`pip`/`npm` build caches while keeping Playwright payloads).
- **Documented GHCR pull-vs-build, `cosign verify` / `gh attestation verify`, and Dev Container Template/Feature usage in `README.md`**.

### Fixed

- **Fixed Windows Git Bash `--override-config` path conversion** in `scripts/gcage` (`cygpath -w`) for prebuilt GHCR devcontainer launches.
- **Added Cosign v3 `--bundle` (`SHA256SUMS.sigstore.json`) verification** to `features/src/glasstap/install.sh` and `scripts/update-glasstap-bin.sh` (keeping legacy `.sig`/`.pem` fallback), removed deprecated `cosign attach sbom` from `.github/workflows/image.yml`, and removed disallowed `portsAttributes` from `features/src/glasstap/devcontainer-feature.json`.
- **Isolated `XDG_STATE_HOME` in `scripts/tests/test_installer_and_cli.py`** so host self-integrity manifests never interfere with hermetic unit tests.

## [0.8.1] - 2026-12-31

### Added

- **Expanded `scripts/tests/test_completions.py`** with duplicate-candidate checks, `ui` alias parity, full `gflow`/`vpn` command checks, dynamic `.devcontainer/profiles/*.json` coverage, and unknown-command verification (incorporating useful assertions from PR #13; thanks to `@maxlongartist`).
- **Expanded `docs/demo/` CLI & desktop demo assets**: added `docs/demo/egress-and-secrets.tape` (`status`, `egress status`/`enforce`/`test`, `backup-secrets`/`restore-secrets`) and `docs/demo/record.sh` (45s `ffmpeg`/`x11grab` desktop MP4 + <=5 MB GIF capture helper), and updated `docs/demo/README.md`.

### Changed

- **Tightened `README.md` above-the-fold layout** with the canonical throwaway-workstation pitch, 3-line quickstart, explicit **"What you get / What it is not"** summary (Docker vs. VM, `default_action: allow` unless tightened, OS support), and [Glasstap](https://github.com/Correlens/glasstap) pairing link; updated `llms.txt` to reference `skills/glasstap/SKILL.md` and Glasstap `v0.6.0`.
- **Upgraded and rebranded vendored L7 proxy from Glassgate `0.5.9` to Glasstap `0.6.0`** (`Correlens/glasstap`, `gtap`, `GLASSTAP_*` env vars, `inet glasstap` / `GLASSTAP_*` firewall chains, `/usr/local/share/ca-certificates/glasstap-ca.crt`, and synced `skills/glasstap/SKILL.md`), incorporating Glasstap `0.6.0` security fixes (symlink-safe `O_NOFOLLOW`/`fchown` root config/CA/updater ownership, fail-closed release checksum + Sigstore cosign verification, `gtap ca rotate`, persistent File Vault PIN lockout, configurable `tls_fail_threshold`, and Windows OS-root guard fixes). Compatibility wrappers/symlinks (`glassgate`, `ggate`, `update-glassgate-bin.sh`) and dual-env exports remain in place so existing un-rebuilt containers continue working until rebuilt.

### Fixed

- **Fixed CI `ShellCheck` `SC2034` failure on `main`** by replacing unused `for i` loop variables with `for _` in `scripts/desktop-ctl.sh` and `scripts/docker-root-ctl.sh`.
- **Fixed `scripts/egress-ctl.sh` command/code injection, exit code, and portability bugs** (#8): passed policy paths, hostnames, and process names via `sys.argv` instead of shell-interpolated Python strings; returned exit code `1` for unmatched processes when `default_action` is `block`/`deny`; and replaced GNU-only `sed -i` with an atomic Python updater. Added regression tests in `scripts/tests/test_egress_ctl.py`.
- **Removed remaining `/secrets` fallback paths and doc reference** (C-6) from `scripts/geminiweb-ctl.sh`, `scripts/aistudio2api-ctl.sh`, and `docs/references/gflow.md`.
- **Removed remaining Grover / post-quantum symmetric wording** (C-13) from `control-panel/backend/security.py` and `control-panel/README.md`.

### Security

- **Verified binary/tarball downloads by SHA-256** (C-5): pinned per-arch SHA-256 digests for `git-delta` and `fzf` in `.devcontainer/Dockerfile`; enforced fail-closed GitHub release API `sha256` digest verification for `CLIProxyAPI`, `AIStudio2API`, and `Gemini-Web2API` in `.devcontainer/Dockerfile` and runtime updaters (`scripts/cliproxy-ctl.sh`, `scripts/aistudio2api-ctl.sh`, `scripts/geminiweb-ctl.sh`); and made Ghidra and Temurin JDK 25 updates in `scripts/rea-ctl.sh` fail closed when a release asset lacks a valid SHA-256 digest.
- **Expanded `scripts/check-repo-hygiene.py`** (C-1) to reject tracked `*.crt`, `*.pem`, `*.key`, `*.p12`, and `*.pfx` files as well as PEM certificate and private key blocks (with regression test).
- **Added `git+ssh://` and `git://` to `pushInsteadOf` rules** (C-3) in `.devcontainer/Dockerfile` and added a behavioral test verifying `scripts/link-folder.py` defaults new links to read-only.
- **Tightened `install.sh` and `install.ps1` checkout safety** to guard local commits across tag, SHA, other-branch, and detached-HEAD updates, while capturing the previous `refs/remotes/origin/<ref>` before `git fetch` so normal shallow branch upgrades succeed without false positives.
- **Added `gcage` self-integrity manifest verification** (C-2): `gcage self-install` writes a `0600` SHA-256 manifest outside the repo (`${XDG_STATE_HOME:-$HOME/.local/state}/glasscage/integrity.sha256`, scoped by `# repo_root=`) covering `.devcontainer/brand.env`, `scripts/gcage`, `scripts/gcage-completion.*`, `scripts/*.sh`, `scripts/*.py`, `scripts/desktop-apps/*.conf`, and `control-panel/**/*.py` (excluding `__pycache__` and `tests`); host invocations fail closed on mismatches or unlisted/removed scripts (`GCAGE_ALLOW_DIRTY=1` overrides); `gcage update` refreshes the manifest automatically; and dev checkouts without a manifest fall back to git-dirty checks.
- **Removed the dead legacy `/secrets` mount/restore path from `.devcontainer/post_install.py`** (C-6), keeping `_mark_claude_onboarded()` and the exclusion helpers used by unit tests (host-side `scripts/restore-secrets.sh --seed` remains the sole seeder).

## [0.8.0] - 2026-12-31

### Added

- **Unit tests for `scripts/egress-ctl.sh` and `gcage __complete` shell completions** (`scripts/tests/test_egress_ctl.py`, `scripts/tests/test_completions.py`), running locally without Docker or root privileges (#8, #12).
- **Windows & WSL2 setup and troubleshooting guide** (`docs/references/windows-wsl2.md`), linked from `README.md` prerequisites, Option 3 install, and Documentation & References (#9).
- **Reproducible VHS terminal demo tape** (`docs/demo/overview.tape`, `docs/demo/README.md`) showcasing read-only `gcage` CLI workflows (#11).

### Changed

- **Updated Glasscage brand logo kit (`assets/`)** with the new cage-and-gate mark (C ring with green gate bar and dot), including light, dark, monochrome, wordmark, favicon, app icon, and raster variants. Wired theme-aware logos into `README.md` (`<picture>`), the Control Panel (`control-panel/assets/` + `/assets/favicon.svg` route), and the landing site demo (`docs/site/panel-demo/`), removing the dark-mode CSS `invert()+hue-rotate()` filter hacks.
- **Replaced the landing site (`docs/site/`)** with the streamlined version featuring real Control Panel and virtual desktop screenshots, a 3-step "How it works" section, two focused hero CTAs, plain-language copy, explicit Glassgate linking and FAQ entry, canonical/Open Graph/Twitter metadata with `assets/social-preview.png`, theme-aware SVG favicon and Apple touch icon, a Releases footer link, and deferred scripts.
- **Defaulted linked host repositories (`gcage link add`) to read-only** (`--rw` opts into read-write), and updated `README.md` and `SECURITY.md` to accurately describe read-only overlays, git push blocking, and `default_action: allow`.
- **Updated `install.sh` and `install.ps1`** to support commit SHA refs and refuse overwriting dirty checkouts or local commits unless `--force` / `-Force` is passed.
- **Hardened Control Panel capability tokens to be single-use** with an authenticated local mint endpoint (`/__panel/mint-open`) for `gcage panel` reuse and `url` refresh, and stripped internal `admin_token` from `status --json`.
- **Clarified `agent` vs `cursor-agent` `PATH` collision** (#10) in `docs/references/kimi-and-grok.md` and updated `scripts/cursor-ctl.sh` banner/status output to point users to `cursor-agent` (since `/opt/grok/bin/agent` precedes `/usr/local/bin/agent` on `PATH`).
- **Code hygiene and shell fixes**: split SC2155 `local` declarations and SC2206 array splitting across `cliproxy-ctl.sh`, `desktop-ctl.sh`, `gflow-ctl.sh`, and `display-ctl.sh`; cleared remaining `shellcheck -S warning` (`SC2034`, `SC2336`, `SC2337`, `SC2088`) and `ruff` (`E9,F,B`) findings across scripts, runtime, and tests; gated legacy `scope_nat_proxy_port_returns()` in `sentinel.sh` on Glassgate `< 0.5.9`; renamed `devcontainer.json` from `Claude Code Sandbox` to `Glasscage Sandbox`; trimmed unnecessary "PQ-256"/"PQ-safe" wording in favor of accurate descriptions; and added `shellcheck`, `ruff`, and weekly `docker-build` jobs to `.github/workflows/ci.yml`.

### Security

- **Removed bundled maintainer Glassgate root CA (`.devcontainer/sentinel/bin/glassgate-ca.crt`)** from the repository, `Dockerfile`, `post_install.py`, `update-glassgate-bin.sh`, and `gcage` sync fallback. `gcage` now only syncs the user's own host CA when present and prints its SHA-256 fingerprint. Added a PEM certificate check to `scripts/check-repo-hygiene.py`. *(Users who built images from earlier commits should rebuild with `gcage rebuild` after updating.)*
- **Hardened container-to-host trust boundary**: overlaid `.git/`, `scripts/`, `control-panel/`, `startup.d/`, `virtual-desktop/`, `install.sh`, and `install.ps1` as read-only bind mounts in `.devcontainer/devcontainer.json` and `scripts/link-folder.py`, and removed `chown -R vscode:vscode /workspace` from `.devcontainer/Dockerfile`.
- **Blocked `git push` by default inside the container image** via system git `url."nopush://".pushInsteadOf` rules for `https://`, `http://`, `ssh://`, and `git@`.
- **Pinned all 11 remote installer scripts by SHA-256 (C-5)** via `.devcontainer/bin/verified-install.sh` and `.devcontainer/installer-sha256s.txt` across `.devcontainer/Dockerfile` and runtime `grok`/`kimi`/`kiro`/`cursor` ctl scripts (fails closed on mismatch).
- **Removed persistent `/secrets:ro` bind mount (C-6)** from `.devcontainer/devcontainer.json` and `scripts/link-folder.py`; added host-side `scripts/restore-secrets.sh --seed` invoked by `gcage up` and `gcage rebuild` to populate only missing/uninitialized volumes.
- **Restricted Glassgate Web UI binding (C-7)** off `0.0.0.0` to the container's interface IP in `.devcontainer/sentinel/sentinel.sh` (with `GLASSGATE_UI` iptables guard and `/run/glassgate-ui.bind` discovery in `inspect-glassgate.py`, `rebuild-health.py`, and Control Panel collectors) and in `scripts/security-runtime.py` (`gcage-sec-router` with `sec_ui_guard` nftables chain).

## [0.7.13] - 2026-12-30

### Added

- **`gcage gflow login` now ensures the virtual desktop is running and prints the tokenized noVNC URL, and `gcage gflow logout` clears saved sessions cleanly**: `scripts/gflow-ctl.sh` `cmd_login` checks `display-ctl.sh status` (auto-starting the display stack if stopped) and prints the tokenized `Open URL : http://127.0.0.1:7900/open?token=...` banner before launching Google Chrome on `DISPLAY=:99`; `gcage gflow logout` (registered in `scripts/gcage`, `scripts/gflow-ctl.sh`, `docs/references/gflow.md`, and `skills/gflow/SKILL.md`) delegates to `gflow auth logout` and immediately syncs/prunes `/scratchpad/gflow/backup/` so switching Google accounts (`logout` -> `login`) never resurrects stale profiles.

### Fixed

- **Fixed `gcage gflow login` (and `gflow` browser launches) failing immediately inside the devcontainer with `TargetClosedError` / Chrome sandbox exit code 82**: added `scripts/gflow-chrome-wrapper.sh` (`--no-sandbox --disable-dev-shm-usage`) and exported it via `CHROME_BINARY` in `scripts/gflow-ctl.sh` `load_env()` (also invoked in `cmd_status`) when `CHROME_BINARY` is unset, bypassing `gflow-cli`'s `chromium_sandbox=True` / `ignore_default_args=["--no-sandbox"]` inside unprivileged Docker containers.
- **Fixed four `gflow` integration seams surfaced during pre-release review**:
  - Added `flow.google.com`, `myaccount.google.com`, `generativelanguage.googleapis.com`, `api.openverse.org`, and `api.elevenlabs.io` to the fail-closed `gflow` service `allowed_domains` in `.devcontainer/sentinel/egress.yaml` (previously only `labs.google` was allowlisted while `gflow-cli v0.124.0` routes migrated accounts to `flow.google.com` and verifies sessions via `myaccount.google.com`).
  - Pruned stale `profile_*` directories in `scratchpad/gflow/backup/` inside `scripts/gflow-ctl.sh` `do_backup()` when `gflow auth login` renames `profile_default` to the Google account slug, preventing old unauthenticated `profile_default` copies from being restored alongside the active profile.
  - Defaulted `gcage gflow credits` (with no extra args) to `gflow credits list` instead of failing with Click exit code 2.
  - Expanded `scripts/tests/test_gflow_integration.py` to test the Chrome wrapper, renamed-profile backup pruning, and `flow.google.com` / `myaccount.google.com` egress allowlist entries.

## [0.7.12] - 2026-12-29

### Changed

- **Re-pinned vendored Glassgate Linux amd64/arm64 binaries and runtime pins to `Correlens/glassgate v0.5.9`** (`.devcontainer/sentinel/bin/`, `metadata.json` `sentinel` 0.5.9, commit `22df33c`, verified release SHA256 checksums, synced `skills/glassgate/SKILL.md`): adds the cross-platform fail-closed File Vault daemon/VFS/CLI/Web inspector tab (`ggate vault`, `:8091` vault UI port exemption, opaque-UID picker, `vault_tainted` flow metadata), service exit checks, Windows CFAPI denial/delete fixes, and cross-user uninstall guard.

### Added

- **Integrated `ffroliva/gflow-cli` (`v0.124.0`, extras `[chain,tts]`) as the opt-out `gflow` Google Flow MCP & OpenAI-compatible image gateway** (`INSTALL_GFLOW=1`, `/opt/gflow` venv outside `$HOME`, `google-chrome-stable` on `amd64` with Playwright Chromium fallback on `arm64`, `scripts/gflow-ctl.sh`, `startup.d/29-gflow.sh`, `docs/references/gflow.md`, `skills/gflow/SKILL.md`): exposes Streamable HTTP MCP at `/mcp` and OpenAI-compatible `/v1/models`, `/v1/images/generations`, and `/v1/images/edits` on default port `8008` with dynamic port probing (`8008..8040`) on both host (`pick_gflow_host_port` in `scripts/gcage`) and container (`/shared/logs/gflow.port`), enforces `GFLOW_CLI_DAEMON_TOKEN` on `0.0.0.0`, disables telemetry (`GFLOW_CLI_TELEMETRY=0`, `GFLOW_CLI_UPDATE_CHECK=false`) with Glassgate egress blocks on `gflow-telemetry.ffroliva.workers.dev`, `captcha.haqimi.uk`, and Drive/Docs/Sheets, backs up WAL-safe `gflow.db` plus cache-pruned `profile_*/` auth dirs via a 60s sync loop, and registers `gflow` in `scripts/backup-secrets.sh` / `scripts/restore-secrets.sh` and Control Panel version/PyPI update checking (`control-panel/backend/versions.py`).
- **Added repo-wide `llms.txt`, updated `README.md` and Virtual Desktop MCP discovery (`/llms.txt`, `/skill.md` in `virtual-desktop/bin/desktop_mcp.py`), and expanded `skills/tool-integration/`** to require browser-engine checks, dynamic port seams on both sides, backup/restore inventory updates, Control Panel `RELEASES`/`PROBE` wiring, `.env`/stdout hygiene, isolated sibling-container seam tests, and full docs/`llms.txt`/MCP discovery checks.

## [0.7.11] - 2026-12-29

### Changed

- **Re-pinned vendored Glassgate Linux amd64/arm64 binaries and runtime pins to `Correlens/glassgate v0.5.8`** (`.devcontainer/sentinel/bin/`, `metadata.json` `sentinel` 0.5.8, commit `c1ac1fc`, verified release SHA256 checksums): exact allowlisted IPv4/IPv6 literals now work with `mitigations.block_direct_ip: true` while `blocked_domains` continues to win, allowing a domain on a service auto-clears conflicting exact global/wildcard blocks, one-click **Allow / Block** on ephemeral `net:*` / `bridge:*` container labels defaults to `global` scope instead of creating a narrow per-container-IP shadow service, and blocklist-only services (`allowed_domains: []`) stay fail-closed under `default_action: block`.

## [0.7.10] - 2026-12-29

### Changed

- **Re-pinned vendored Glassgate Linux amd64/arm64 binaries and runtime pins to `Correlens/glassgate v0.5.7`** (`.devcontainer/sentinel/bin/`, `metadata.json` `sentinel` 0.5.7, commit `d04fb4d`, verified release SHA256 checksums): fixes Glassgate's updater `SO_MARK` exemption so **About & Updates -> Check Now** and `ggate update --check` no longer hit self-MITM `tls handshake` failures inside transparent routers (`gcage-sec-router`) or Transparent Host mode, adds SHA-256-verified direct GitHub Release upgrades (`ggate update` / Web UI, guarded against mutating running containers), and adds installed-version detection and interactive update prompts to `install.sh` and `ggate install`.

### Fixed

- **CI test dependencies and live-router isolation** (`.github/workflows/ci.yml`, `scripts/tests/test_security_runtime.py`): installs `PyYAML` in CI for YAML fixture tests and stops runtime unit tests from touching the live `gcage-sec-router` container.

## [0.7.9] - 2026-12-28

### Security

- **Re-pinned Glassgate to `Correlens/glassgate v0.5.6`** (`.devcontainer/sentinel/bin/`, `metadata.json` `sentinel` 0.5.6): v0.5.5 forwarded raw TCP without checking the egress policy, so a routed container could reach any destination over SSH, SMTP, FTP or a database protocol, or with an HTTP request sent after a 300 ms pause; hosts in `ignore_hosts` also skipped the allowlist. v0.5.6 checks every passthrough connection (TLS by SNI, raw TCP by destination IP) before connecting. Verified on `gcage-sec-router`: those probes are now `BLOCKED`, allowlisted HTTPS still works. Raw TCP to a destination that is not allowlisted is now refused; allow it by IP with `gcage security-tool router allow <ip>`. v0.5.6 also stops the router's "Trust System & Browsers CA" action from failing with "Unsupported OS trust store layout" in a container without a trust store, while still installing the CA in containers that have one (the devcontainer).

### Fixed

- **OpenHack pentests no longer start without a route to the router** (`scripts/security-tools/openhack/gcage-docker-shim`, `scripts/security-tools/openhack/engine-patches.json`): the docker shim checks the routing helper image exists before starting a routed container, removes a detached container whose route could not be set instead of leaving it with `Network is unreachable`, and the patched runner entrypoint exits with a remediation message if no default route appears within 30s.
- **OpenHack self-heals after rebuilds and image prunes** (`scripts/security-runtime.py`): `provision` builds the patched pentest images; `start` rebuilds them when missing or stale and restarts a dashboard that is not using the patched engine. The engine marker (`engine-gcage/.gcage-patched`) now records the OpenHack version, a hash of `engine-patches.json` and a hash of the unpacked upstream engine, so a pin bump or patch change can no longer leave a stale engine marked current. Markers written by earlier releases read as stale and are rebuilt once.
- **Decepticon's Compose stack is enforced through `gcage-sec-router`** (`scripts/security-tools/decepticon/`, `scripts/security-runtime.py`): previously only the operator container was routed; `decepticon-postgres`, `decepticon-neo4j` and the rest of the stack sat on ordinary Docker bridges with direct internet access. gcage now pre-creates the stack networks as `--internal` with the router attached, installs a docker shim in `gcage-sec-decepticon` that layers a generated `docker-compose.gcage.yml` (external internal networks, router DNS) over upstream's file, rejects any network or `network_mode` outside the fixture, and points every stack container's default route at the router. Enforcement is bound to a reviewed fixture (`compose-fixture.json`: Decepticon version + `docker-compose.yml` sha256); a different compose file is refused with a remediation message, so a new Decepticon release cannot start its stack outside the router until the fixture is re-reviewed. Existing installs: the first `gcage decepticon start` runs `compose down` (volumes kept) to replace the old bridges.
- **Strix and Decepticon operator containers keep their router default route** (`scripts/security-runtime.py`): both images lack `iproute2`, so the route is set from the helper image; Decepticon's bridge attachment no longer replaces it.
- **`allow` no longer reports hosts it did not add, and no longer restarts the router** (`scripts/security-runtime.py`): with the router running, the allowlist is updated through Glassgate's policy API (validated, backed up, hot-reloaded), so running scans and flow history survive. The policy is parsed (block or flow style, such as `allowed_domains: []` written by the router UI) and read back; an entry that did not land is an error. Hosts are validated (no scheme, port or path). Hosts stay exact by default; `--subdomains` adds `*.host` on both `gcage openhack allow` and `gcage security-tool router allow`, and the command says when subdomains are not covered.
- **IP destinations can be allowlisted** (`scripts/security-runtime.py`): `allow <ip>` previously added the entry but traffic was still refused, because Glassgate's `block_direct_ip` mitigation rejects every IP literal, allowlisted or not, and its transparent rules skip private ranges (`10/8`, `172.16/12`, `192.168/16`) so traffic to a gateway on the Docker bridge was dropped before the proxy saw it. Allowing an IP now turns `block_direct_ip` off (refused unless `default_action: block`, so unlisted IPs stay blocked) and redirects allowlisted private IPs into the proxy through a dedicated `gcage_ipallow` nftables table that is rebuilt from the live allowlist on every allow and router start. The command says that an IP entry covers all ports and cannot be checked against TLS SNI.
- **Decepticon stack trusts the router CA** (`scripts/security-runtime.py`): the generated compose override mounts a CA bundle (system roots plus the router CA) into every service and points `SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`, `CURL_CA_BUNDLE`, `NODE_EXTRA_CA_CERTS` and `GIT_SSL_CAINFO` at it. Before this, every HTTPS call from the stack failed verification against the decrypting router and showed up as `TLS_ERROR (tls handshake eof)`, for example LangGraph's `api.smith.langchain.com` and Neo4j's `udc.neo4j.com`. The bundle is rewritten on every start so a router CA rotation reaches the stack.
- **Routing helper image is content-addressed and its build failure is explained** (`scripts/security-runtime.py`, `scripts/security-tools/openhack/gcage-docker-shim`): `gcage-sec-helper:<hash of its Dockerfile>` replaces the fixed `:1` tag so recipe changes reach existing installs, and an offline or rate-limited build stops with the cause and next step instead of a traceback.
- **`doctor`, `status`, `list`, `check-drift` and the Control Panel report routing problems** (`scripts/security-runtime.py`, `scripts/gcage`, `control-panel/assets/app.js`): `gcage strix doctor` and `gcage decepticon doctor` are enabled; checks cover the operator default route, the helper image, the OpenHack engine and shim, and for Decepticon the compose shim, the fixture match and every stack container's networks and route. `gcage rebuild` ends with `check-drift`, and the Security card shows warnings with a **Repair** button.
- **`check-drift` no longer crashes on Python 3.9–3.11** (`scripts/security-runtime.py`): `Path.exists()` raised `PermissionError` under Decepticon's root-owned 0700 state directory before Python 3.12. Route checks also no longer raise on a slow `docker exec`.

## [0.7.8] - 2026-12-27

### Added

- **Kuna static `musl` decompiler wired into REA** (`scripts/rea-ctl.sh`, `.devcontainer/Dockerfile`, `.devcontainer/devcontainer.json`): dual-arch (`amd64`/`arm64`) release download over HTTPS TLS 1.2+ from `Noelo-Lab/kuna` with SHA-256 verification, Apache-2.0 `LICENSE`/`NOTICE` preserved under `/opt/kuna/`, symlink at `/usr/local/bin/kuna`, `REA_KUNA_COMMAND=/opt/kuna/kuna` auto-persistence, optional `KUNA_VERSION` pin, and on-demand `gcage rea provider-install kuna`.
- **`skills/rea/SKILL.md`** and a 4-step **Quick Start** in `docs/references/rea.md` (with host `gcage exec rea config --set` commands for user-supplied IDA/Kuna) so both humans and agents discover REA setup and provider provisioning immediately.
- **Persistent Devin MCP config** (`/home/vscode/.config/devin/mcp_config.json`) added to `scripts/_secret_paths.sh` so `devin`'s REA registration survives container rebuilds.

### Fixed

- **`REA_PWNTOOLS_PYTHON` build failure in `INSTALL_REA=1` layer** (`.devcontainer/Dockerfile`, `scripts/rea-ctl.sh`): removed the invalid `rea config --set "REA_PWNTOOLS_PYTHON=..."` call (it is an env var, not a persistable `rea config` key), exported `ENV REA_PWNTOOLS_PYTHON="/opt/rea-pwntools/bin/python"`, wrote `/etc/profile.d/rea-pwntools.sh`, verified imports at build time, and passed it to `rea setup` so MCP registrations inherit it. Also hardened the Kuna release JSON lookup under `set -euo pipefail`.
- **Automatic MCP registration drift healing** (`scripts/rea-ctl.sh`): `cmd_ensure()` (called by `startup.d/44-rea.sh`) now detects stale or missing REA MCP registrations via `rea doctor --format json` and runs `rea setup --yes --all-detected`, and every `provider-install` refreshes MCP registrations automatically so users never hit leftover `_npx/<hash>` `config_drift` after a rebuild.

## [0.7.7] - 2026-12-26

### Added

- **Non-SUID `pkexec(1)` compatibility shim (`.devcontainer/bin/pkexec-shim.sh`)** installed at `/usr/local/bin/pkexec` (`0755`) and symlinked at `/usr/bin/pkexec` via `dpkg-divert` (wired in both `.devcontainer/Dockerfile` and `.devcontainer/post_install.py`). Lets Linux installers that hardcode `pkexec` (such as `npx rea-agents@latest setup` / Hopper) work out of the box inside headless containers without systemd/`polkitd` by delegating to `sudo -n` (hopping through root for `(root) NOPASSWD: ALL` sudoers rules when `--user` is specified), preserving `PKEXEC_UID` and exact exit codes (returning `127` on auth/option errors), and running `apt-get update` first only when `apt-get`/`apt install` requests repo packages with empty `/var/lib/apt/lists`.
- **Explicit `xauth` package** in `.devcontainer/Dockerfile` and `virtual-desktop/bin/install-packages.sh` so X11 desktop installers never rely on transitive dependencies.
- **Opt-in `rea` (`rea-agents`) integration in the `security` profile** (`INSTALL_REA=0` default in `.devcontainer/tools.env`, included in `.devcontainer/profiles/security.json` and excluded from `default.json`): global `/opt/npm-global` install, pinned `/opt/rea-pwntools` Python 3.13 venv (`pwntools==4.15.0`, `pyelftools==0.33`, `unicorn==2.1.2`), Hopper demo on `amd64`, on-demand `provider-install` for Ghidra 12.x + Temurin JDK 25 / JADX 0.8.0 (SHA-256 verified) / IDA / Kuna, `scripts/rea-ctl.sh`, `startup.d/44-rea.sh`, fail-closed `rea` rule in `.devcontainer/sentinel/egress.yaml`, `~/.config/rea/` persistence in `scripts/_secret_paths.sh` and `scripts/backup-secrets.sh`, `gcage rea` CLI + `gcage upgrade` wiring, Control Panel version check & update job (`collectors.py` / `versions.py`), and `docs/references/rea.md`.
- **X11 display inventory & orphan reaper (`gcage display list` / `gcage display clean-orphans [--dry-run]`)** in `virtual-desktop/bin/display-ctl.sh` to detect and safely reap idle orphaned non-`:99` `Xvfb` processes (PPID 1, zero X clients) and stale sockets while leaving `:99` untouched.

### Changed

- **Updated `README.md`, `docs/references/security-agents.md`, and `docs/site/`** (landing page + interactive Control Panel demo) to document REA in the `security` profile, on-demand provider provisioning, Control Panel status/update checks, and `gcage display list | clean-orphans`.
- **Scoped `sentinel.source` in `metadata.json`** to the Glassgate runtime files (`.devcontainer/sentinel/bin/`, `sentinel.sh`, `bypass.js`, `rewrites.yaml`) so policy edits in `.devcontainer/sentinel/egress.yaml` track cleanly under the `egress` component without bumping the vendored Glassgate version.

## [0.7.6] - 2026-12-26

### Changed

- **Re-pinned vendored Glassgate Linux amd64/arm64 binaries and runtime pins to the official `Correlens/glassgate v0.5.5` release**
  (commit `1ed1d69`, verified release SHA256 checksums). Brings bounded
  transient HTTP/transport retries (`408`/`429`/`500`/`502`/`503`/`504`/`529`
  with `Retry-After` support and fail-fast on hard quota-exhausted `429`s) to
  AI LLM completions, live NDJSON tool/status streaming (`POST /api/ai/chat/stream`)
  with real-time `RUN` -> `OK`/`ERR` badges and a **Retry** button + preserved
  partial tool traces on errors, fixed `mask_secrets` / `allow_unmasked`
  wiring and configured `max_tokens`/`temperature` propagation, cleared the
  stale `"AI LLM Engine is OFF"` Control Center banner when enabled, and fixed
  the `Raw LLM Inspector` `LLM ERROR` badge.

## [0.7.5] - 2026-12-25

### Changed

- **Default `install.sh`, `install.ps1`, and `gcage update` to the latest stable release tag (`vX.Y.Z`).**
  `install.sh` and `install.ps1` now resolve `latest` (excluding pre-release
  tags such as `-rc1`/`-beta`, with fallback to `main` if untagged) and handle
  detached-tag upgrades cleanly without `git pull --ff-only` failures; pass
  `--ref main` / `-Ref main` (or `GLASSCAGE_REF=main`) for unreleased `main`.
  `gcage update` now upgrades detached tag checkouts to the latest stable
  release tag automatically and supports explicit `--release` and `--main`
  flags while keeping `git pull --ff-only` on active branches.
- **Refreshed `README.md`, `docs/site/`, `docs/references/`, and `metadata.json` for `v0.7.4`+ workflows.**
  Removed stale `sslkeylog.log` and `devc` references, documented decrypted L7
  PCAP inspection (`gcage inspect --record`) and `/var/lib/sentinel/`
  backup/restore boundaries, and added `coder`/`security` presets to the
  landing site and interactive panel demo.

## [0.7.4] - 2026-12-25

### Changed

- **Re-pinned vendored Glassgate Linux amd64/arm64 binaries and runtime pins to the official `Correlens/glassgate v0.5.4` release**
  (commit `713a6c2`, verified release SHA256 checksums). Resolves the `v0.5.3`
  live/container security audit findings (`L-01`..`L-05`, `C-01`..`C-07`) —
  including cross-origin LLM draft key protection, proxy self-loop `508`
  rejection, transparent `:8443` direct-TCP EOF gating, `0700`/`0600` state/log
  permissions, strict `Host`/`Origin` enforcement, and non-root `status`/`doctor`
  handling — plus direct-IP upstream SAN mirroring (Alibaba/Qoder HTTPDNS),
  per-TLS-ClientHello-profile passthrough isolation, and parent-directory
  `0600` operational log ownership for `daemon.log` and `egress-violations.log`.
- **Migrated `gcage inspect` and `gcage sentinel stream` to Glassgate's live decrypted L7 API & PCAP Session Recorder.**
  Added Python 3.9 stdlib-only `scripts/inspect-glassgate.py` (REST + RFC 6455
  WebSocket + L7 PCAP recording endpoints, reading the root-only `ui.token`
  strictly inside the container) and updated `scripts/inspect-traffic.sh`,
  `scripts/gcage`, and `.devcontainer/sentinel/sentinel.sh` to support
  `--stats`, `--stdout`, `--record [secs]`, `--file`, live Wireshark over
  decrypted L7 PCAP with terminal stream fallback, and expanded `sentinel.sh`
  CLI passthrough (`rewrites`, `fixtures`, `dissectors`, `ai`, `about`) —
  removing the legacy `sslkeylog.log` and `raw_traffic.pcap` pipeline.
- **Added `libnss3-tools` (`certutil`) to `.devcontainer/Dockerfile`** so
  `glassgate ca install` can populate Chromium/Electron NSS trust stores
  (`~/.pki/nssdb`) instead of warning about missing `certutil`.
- **Added Glassgate (`/var/lib/sentinel`) config, AI settings, and custom env-var backup/snapshot/restore.**
  Added Python 3.9 stdlib-only `scripts/sentinel-env-sync.py`, extended
  `scripts/_secret_paths.sh`, `scripts/backup-secrets.sh`,
  `scripts/restore-secrets.sh`, and `.devcontainer/post_install.py` to back up
  and restore `/var/lib/sentinel` runtime/AI configs (`config.yaml`,
  `semantic_rules.yaml`, `fingerprints.json`, `dissector_rules.json`,
  `dissectors/`, `protos/`, `templates/`, custom `creds/` files) and
  `/var/lib/sentinel/sentinel.env` (`0600 root:root`) while strictly excluding
  root-only `ui.token` and `ca/` (`ca.key`), and updated
  `.devcontainer/sentinel/sentinel.sh` with a safe `eval`-free loader for
  `/var/lib/sentinel/sentinel.env` inside `run_sentinel_root()`.
- **Replaced deprecated `docker stop --time` with `--timeout`** in
  `scripts/rebuild-rollout.py`.

### Fixed

- **Control Panel resilience, verdict classification, version probing, and wizard playbooks:**
  - `control-panel/backend/collectors.py` (`read_egress_summary`) wraps
    `egress.yaml` and `egress-violations.log` reads in `OSError`/`PermissionError`
    guards with a bounded `docker exec -u 0` fallback when the host user cannot
    read a `0600` container-owned log.
  - `control-panel/backend/actions.py` (`test_egress_domain`) classifies
    `Default: allow` as `allowed` and `Default: block`/`deny` as `blocked`
    instead of `unknown`.
  - `control-panel/backend/versions.py` detects installed `omniroute`
    (`/opt/npm-global/lib/node_modules/omniroute/package.json`) and `cliproxy`
    (`cli-proxy-api --version` banner fallback) versions reliably.
  - `control-panel/assets/app.js` updates Safe Wizards playbooks for decrypted
    L7 inspection (`gcage inspect`, `--stats`, `--stdout`, `--record 15`,
    `gcage sentinel stream all`) and the verified `kimi web` command
    (`--host 0.0.0.0 --port 58627 --no-open --allowed-host 127.0.0.1:58628 --allowed-host localhost:58628`).
- **Desktop, Display, Security, Skills & CLI fixes:**
  - `virtual-desktop/bin/desktop-input.sh` wraps `wmctrl` in `cmd_windows` and
    `cmd_focus` with a safe `xprop`/`xdotool` fallback so `gcage display windows`
    and `--json` never crash with `SIGSEGV` (`RC=139`).
  - `scripts/desktop-ctl.sh` exports `SSL_CERT_FILE`, `NODE_EXTRA_CA_CERTS`,
    `REQUESTS_CA_BUNDLE`, and `CURL_CA_BUNDLE` when
    `/etc/ssl/certs/ca-certificates.crt` is present (preserving explicit
    overrides) so desktop apps such as `qoder-ide` trust the Glassgate CA.
  - `scripts/security-runtime.py` handles top-level `gcage security-tool list`
    and emits valid JSON for the router and all security-tool containers.
  - `scripts/gcage` (`autostart status`) exits `0` with an install hint when
    the systemd user unit is not installed.
  - Normalized `skills/tool-integration/SKILL.md` to `0644` and added
    `chmod -R a+rX` in `skills/sync-skills.sh` for cross-UID readability.
  - Updated stale `devc cliproxy` hints in `scripts/cliproxy-ctl.sh` to
    `gcage cliproxy`.
- **Multi-user operational log & directory guards:**
  - `.devcontainer/sentinel/sentinel.sh` (`ensure_shared_files`) aligns newly
    created `/shared/logs` (`0755`), `/shared/captures`, `egress.yaml`, and
    `rewrites.yaml` ownership to the parent `/shared` owner when run as root.
  - `scripts/egress-ctl.sh` (`cmd_status`, `cmd_logs`) falls back to `sudo`
    when `egress-violations.log` is `0600` owned by a different UID.

### Security

- **Excluded disposable logs, DB backups, stale PID files, and command-host snapshots from secret backup/restore.**
  Added `SECRET_EXCLUDED_DIRS` (`logs`, `call_logs`, `db_backups`,
  `toolhost/native-runcommand-snapshots`) and `SECRET_EXCLUDED_SUFFIXES`
  (`.pid`) to `scripts/_secret_paths.sh` and enforced them in
  `scripts/backup-secrets.sh`, `scripts/restore-secrets.sh`, and
  `.devcontainer/post_install.py`.
- **Automatic `block_dns_tunneling: true` migration for pre-`v0.4.0` `shared/egress.yaml` files.**
  `.devcontainer/sentinel/sentinel.sh` now backfills `block_dns_tunneling: true`
  under `mitigations:` on `start`/`restart` when the key is missing (never
  overriding an explicit `block_dns_tunneling: false`).
- **Automatic drift check for pre-`v0.7.3` sibling security-tool containers.**
  Added read-only `scripts/security-runtime.py check-drift` and wired it into
  `gcage up` and `gcage upgrade` to warn when running `gcage-sec-*` containers
  remain attached to `bridge`, `gcage-sec-openhack-ui` lacks `range=`, or
  `gcage-sec-router` is not running.

## [0.7.3] - 2026-12-25

### Changed

- Updated vendored Glassgate Linux amd64/arm64 binaries and runtime pins to
  v0.5.3, with verified release checksums. Includes CLI `ggate rewrites` live
  daemon reload (`GG-18`), `ggate rewrites list` `[LOCAL HTTP <status>]` /
  `[SINKHOLE 200]` formatting (`GG-19`), and deferred Web UI AI enable-toggle
  persistence with unsaved-changes indicators (`GG-15`).

### Security

- **Disabled TigerVNC TCP listener when using the RFB Unix socket (`LIVE-01`).**
  `virtual-desktop/bin/display-ctl.sh` now passes `-rfbport -1 -nolisten tcp`
  alongside `-rfbunixpath ... -rfbunixmode 384`, closing the unauthenticated
  `0.0.0.0:5999` / `[::]:5999` RFB port left open by TigerVNC defaults.
- **Hardened `novnc-gate.py` request parsing and `/cdp/` + `/inspector/` proxies (`CODE-01`, `CODE-02`).**
  `do_POST` now validates `Host`, `Origin`, and authentication before reading
  request bodies and rejects `Transfer-Encoding`, non-integer, negative, and
  oversized `Content-Length` headers (`400`/`413`). `/cdp/` and `/inspector/`
  routes now enforce `Origin` checks, forward `POST`/`PUT` bodies, and reject
  non-loopback or non-`ws` debugger WebSocket URLs.
- **Enforced container DNS lockdown and removed unscoped NAT proxy-port bypasses (`LIVE-03`).**
  `.devcontainer/sentinel/sentinel.sh` now prefers a newer vendored Glassgate
  binary over a stale `/usr/local/bin/glassgate`, removes unscoped
  `--dport <proxy_port> -j RETURN` NAT exemptions (loopback and mark `0x1337`
  remain exempted), and enforces `GLASSGATE_DNS` when
  `block_dns_tunneling: true` (refreshed on VPN DNS swaps in `scripts/vpn-dns.sh`).
- **Restricted OpenHack UI relay and cleaned up failed security-tool provisions (`LIVE-02`, `LIVE-04`).**
  `scripts/security-runtime.py` now deletes a partially provisioned
  `gcage-sec-*` container on error before `_isolate_to_router_network()` finishes,
  and binds the `gcage-sec-openhack-ui` `socat` relay with `range=<bridge_gw>/32`
  so peer containers on Docker `bridge` cannot reach `:55903`.
- **Redacted query credentials and added log rotation (`CODE-03`).**
  `novnc-gate.py` redacts `?token=`, `?vd_sid=`, and `?csrf=` in logs and
  throttles noisy `200 /session` polls and idle request timeouts.
  `display-ctl.sh` (`0600`, 10 MiB cap) and `scripts/aistudio2api-ctl.sh`
  (20 MiB cap) rotate oversized logs.
- **Validated `gecko_launch` URLs (`CODE-04`) and locked `gate.stats` (`CODE-05`).**
  `virtual-desktop/bin/desktop_mcp.py` restricts `gecko_launch` to `http`/`https`
  URLs without control chars or leading `-` and passes `--` to
  `scripts/desktop-browser.sh`. Synchronized `gate.stats` mutations and
  documented the opt-in `claude-yolo` alias in `SECURITY.md`.
- **Hardened repository hygiene and release guards.** Hard-ignored `docs/qa/`
  and `.agents/` (purged from history), and added CI guards in
  `scripts/check-repo-hygiene.py` and `scripts/tests/test_arch_guards.py`
  enforcing local-artifact exclusion and per-component `metadata.json`
  version bumps on release.
- **Removed world-writable host temp directory in `scripts/security-runtime.py` (`_ensure_pentest_docker`).**
  Stopped calling `os.chmod(tmp, 0o777)` and bind-mounting the host temp dir into
  the throwaway `ubuntu:26.04` downloader container. The downloader now writes
  `docker-buildx` to a container-local `/out` directory, copies it into a
  private `0o700` host `TemporaryDirectory` via `docker cp`, validates that
  exactly one regular `docker-buildx*.deb` file (rejecting symlinks and
  unexpected entries) was produced before `dpkg -i`, and unconditionally removes
  the uniquely named downloader container in a `finally` block.

### Fixed

- **Guarded `~/.bashrc` completion fallback (`GC-06`).** `scripts/gcage` now
  writes `[[ -r "<path>" ]] && source "<path>" || true` inside the
  `# >>> gcage completion >>>` block so moving or removing
  `~/.local/share/glasscage` produces zero shell startup errors.
- **Detached-tag and Docker-less portability in `scripts/tests` (`GC-07`).**
  Updated `test_install_sh_prompts_missing_deps_and_prints_ordered_next_steps`
  to clone into a scratch repository with an explicit `main` branch instead of
  assuming the checked-out repo has a local `main` branch, and kept
  `runtime.ui_url()` inside the mocked `_container_state` block in
  `test_ui_port_is_persisted_and_reused` so the unit test suite passes on
  detached tag checkouts and hosts without Docker installed.

## [0.7.2] - 2026-12-25

### Changed

- Updated vendored Glassgate Linux amd64/arm64 binaries and runtime pins to
  v0.5.1, with verified release checksums. Includes corporate TLS trust,
  upstream proxy chaining, HTTP/2 HEAD fixes, CLI improvements, and AI Inspector UX fixes.

## [0.7.1] - 2026-12-24

### Fixed

- **Windows PowerShell 5.1 crash & Git Bash shim handling in `install.ps1` (`GC-05`).**
  Replaced the UTF-8 em-dash (`U+2014`) that Windows PowerShell 5.1 misparsed
  as a closing Windows-1252 quote (`ParserError: MissingEndCurlyBrace`), and
  rewrote the generated `.cmd` shims to use flat `if errorlevel` / `goto`
  control flow instead of parenthesized `%ERRORLEVEL%` / `%WSL_REPO%` blocks
  without delayed expansion. Fixed the missing Git Bash case so shims never
  emit empty `if exist ""` lines, discover Git Bash dynamically at runtime
  (plus relative to `git.exe` at install time), and print exact remediation
  (`wsl --install`, `winget install --id Git.Git -e --source winget`, and a
  note that MinGit lacks `bash.exe`) without needing to re-run `install.ps1`.
  Added an ASCII-only CI guard for tracked `*.ps1` files.
- **Global `gcage` workspace auto-discovery & consistent check ordering (`GC-01`, `GC-02`).**
  `checked_workspace_folder()` now falls back to the installed checkout root
  (`$SCRIPT_DIR/..`) when invoked with no explicit path argument outside a
  checkout, while strictly validating explicit paths. All subcommands now
  resolve and validate the workspace before checking `devcontainer` CLI or
  Docker.
- **macOS host portability in `scripts/gcage` and Control Panel tests.**
  Replaced GNU `sed -i -E` in `gcage tools enable|disable` with a portable
  temp-file `sed -E` rewrite, added a `shasum -a 256` fallback when
  `sha256sum` is absent, guarded `timeout` in `cmd_down`, and fixed
  `control-panel/tests/test_tool_updates.py` for macOS `/tmp` -> `/private/tmp`
  symlink resolution.

### Changed

- **Aligned minimum Python requirement to 3.9+ (`GC-04`).** Updated `install.sh`,
  `install.ps1`, `README.md`, and `docs/site/index.html` from Python 3.10+ to
  3.9+ to match stock macOS Python 3.9.6, and added an AST compatibility guard
  in `scripts/tests/test_arch_guards.py`.
- **Documented cloud VM / remote Docker setup (`GC-06`).** Noted nested
  virtualization constraints and `DOCKER_HOST=ssh://...` / `docker context`
  alternatives in `README.md`.

## [0.7.0] - 2026-12-24

### Added

- **Virtual Desktop Streamable HTTP `/mcp` server and authenticated Electron CDP proxy
  (`/cdp/<app>/...`)** in `virtual-desktop/bin/novnc-gate.py` and
  `virtual-desktop/bin/desktop_mcp.py`, following Glassgate's `/mcp` pattern:
  - `POST /mcp` (JSON-RPC 2.0) and `GET /mcp` (discovery) protected by
    `Authorization: Bearer <token>` (or controller cookie), plus unauthenticated
    `/llms.txt` and `/skill.md` discovery docs (no secrets).
  - Exposes 29 tools across X11 computer-use (`display_screenshot`, `display_click`,
    `display_move`, `display_drag`, `display_scroll`, `display_type`, `display_key`,
    `display_windows`, `display_focus`, `display_resize`, `display_clipboard`,
    `display_record`), allowlisted desktop app lifecycle (`desktop_apps_list`,
    `desktop_app_control`), cross-toolkit **AT-SPI2 accessibility** (`a11y_tree`,
    `a11y_action`, `a11y_set_text` for GTK, Qt, Firefox, and LibreOffice),
    **Gecko / Camoufox Marionette** (`gecko_launch`, `gecko_navigate`,
    `gecko_evaluate`, `gecko_click_selector`, `gecko_type_selector`,
    `gecko_screenshot`), and Electron CDP (`cdp_list_targets`, `cdp_evaluate`,
    `cdp_screenshot`, `cdp_click_selector`, `cdp_type_selector`), with strict
    boundary isolation rejecting CLI-only operations (`token_rotate`,
    `revoke_sessions`, shell exec).
  - Direct authenticated HTTP + WebSocket proxy for both Electron CDP
    (`http://127.0.0.1:7900/cdp/<app>`) and WebKitGTK/Tauri Inspector
    (`http://127.0.0.1:7900/inspector/<app>`, `DESKTOP_WEBKIT_INSPECTOR_PORT`),
    rewriting `ws://127.0.0.1:<port>/...` to the host gateway while keeping
    per-app debuggers loopback-only inside the container.
  - Added `at-spi2-core`, `gir1.2-atspi-2.0`, and `python3-gi` to the desktop
    packages and wired `at-spi-bus-launcher`, `GTK_MODULES=gail:atk-bridge`,
    `QT_ACCESSIBILITY=1`, and `DEVC_BROWSER_MARIONETTE_PORT` across
    `display-ctl.sh`, `desktop-ctl.sh`, and `desktop-browser.sh`.
  - Added `gcage display mcp [--cdp <app>] [--json]` (`display-ctl.sh mcp`) to
    print a ready-to-paste `.mcp.json` snippet or Playwright `connect_over_cdp`
    config.

### Fixed

- **The VPN kill switch no longer blocks egress while the tunnel is up.** The
  gateway allowlist used to be the `remote` of the alphabetically-first profile
  in the state dir, so a cached profile for another country guarded an address
  nobody was using and the `REJECT` ate the live gateway's keepalives - the
  switch killed the tunnel it was meant to protect. It now permits the gateway
  openvpn is actually dialling plus the gateways of the connected location
  (`vpn-ctl.sh __allowlist [location]` prints the result).
- VPN state no longer follows `$HOME`. `sudo` resets `HOME` to `/root` in this
  image, so a `sudo vpn-ctl.sh killswitch on` built the chain from a directory
  with no profiles and no allowlist - rejecting every packet - while the panel
  read the user's prefs and reported the switch as off. State is pinned to
  `/home/vscode/.riseup-vpn`.
- `down`, `switch` and `update` no longer clear the kill switch setting, and the
  chain is armed before openvpn dials instead of after it connects, so an armed
  switch no longer rejects the reconnect that would have lifted the block.
- `VPNKILL6` extends the switch to IPv6 where the container has a v6 uplink,
  which it previously leaked past.
- Tunnel DNS is re-asserted when `resolv.conf` stops pointing into the tunnel,
  and restored only once no tun device is left, so lookups no longer hang with
  the VPN perfectly healthy.
- The control panel reports the kill switch from the kernel
  (`iptables -C OUTPUT -j VPNKILL`) instead of from the preference, and exposes
  the preference separately in both the API and the Web UI (showing Active vs.
  Re-arms on connect and letting you turn a saved preference off while
  disconnected).
- Hardened VPN kill switch transitions: `vpn up` no longer disarms an active
  kill switch when already connected or when switching/reconnecting with fresh
  provider material (avoiding plaintext leak gaps during `switch`/reconnect),
  `gateway_allowlist` matches `openvpn` by process `comm` regardless of full
  binary path or flag order, and gateway iptables rules are scoped to
  OpenVPN's `UDP/1194` transport instead of all ports.
- **Glassgate no longer stalls HTTPS after VPN route transitions**: `vpn-ctl.sh`
  refreshes Glassgate after `tun0` comes up or tears down so upstream pooled
  HTTP/1.1 and HTTP/2 sockets bound to the previous interface IP do not
  blackhole previously visited hosts (such as `icanhazip.com` or LLM APIs).

## [0.6.0] - 2026-12-19

### Added

- **OpenHack** (openhackai/OpenHack v2.1.1, AGPL-3.0) AI source scanner and
  pentest harness, integrated as an opt-in security tool (`INSTALL_OPENHACK`,
  `gcage profile security`). It runs in the operator container
  `gcage-sec-openhack` behind the Glassgate router, with a checksum-pinned
  release, `gcage openhack provision|start|stop|status|url|doctor|logs|
  add-project|scan|backup|restore|update|dispose`, a skill and
  `docs/references/openhack.md`.
- The web dashboard is published on host loopback only, on a free port probed at
  first start (saved, printed by `status`/`url`, never hardcoded), through a
  `gcage-sec-openhack-ui` relay, and linked from the control panel security card.
- Update lifecycle: `gcage openhack update [--confirm]` and `gcage upgrade` check
  the latest release, verify the published SHA-256, rewrite the pin and
  re-provision, refusing while a scan or pentest is running. In-app self-update
  and telemetry are off.

- OpenHack **router preflight** (`router_allow` in `openhack.json`) seeds the router
  allowlist on `provision`/`start` with one restart; `gcage openhack allow <host>`
  adds per-engagement hosts.
- `gcage openhack build-images`: vendored engine patches (`engine-patches.json`)
  put the `docker` routing shim and the router CA into OpenHack's runner and agent
  images and prebuild them under the tags OpenHack expects, so the engine and the
  egress proxy it starts go through `gcage-sec-router` and no build happens at
  first pentest.
- Plugin JSON gains `update.policy` (`vendored` | `managed`). OpenHack is vendored:
  `gcage openhack update` and `gcage upgrade` only report; the pin ships with a
  Glasscage release.

### Fixed

- OpenHack pentests failed with `unknown flag: --progress`: the operator now ships
  `docker-buildx`.

### Security

- OpenHack's engine container and egress proxy are placed on `gcage-sec-net`
  behind `gcage-sec-router` by a `docker` wrapper (operator and patched runner
  image), like the other tools. Image builds still run on the host daemon and are
  not routed; see `docs/references/openhack.md`.

## [0.5.0] - 2026-12-19

### Added

- **One `tool-integration` skill** for adding an optional tool. It detects the
  profile (coding CLI, AI gateway, desktop GUI app, security launcher), asks when
  the request is ambiguous, and routes to a per-profile module plus a shared
  build / verify / remove checklist. Replaces `desktop-ui-tools`.
- **Integrate a Tool** card in the control panel `#integrations`, replacing the
  separate Desktop App, Openbox Menu and AI CLI / Gateway cards. The profile you
  pick shows only the fields that apply; `/api/integrations` now returns the
  profile list derived from the tool catalog.
- **AGENTS.md repository rules, enforced in CI** by
  `scripts/tests/test_arch_guards.py`: no attribution trailers, the newest
  changelog release matches `metadata.json`, referenced panel/skill paths exist,
  tool integration goes through `tool-integration`, and state-changing panel
  actions refresh the UI.

### Changed

- **Glassgate 0.5.0** vendored binaries (amd64/arm64) and agent skill: Match &
  Act rewrites (replace, block, local HTTP responses, sinkhole) and loadable
  protocol plugins.
- Landing page (`docs/site/`) rewritten in plain language with live
  per-process egress evidence; clean layout and an accessible menu down to
  320px, guarded in `test_arch_guards.py`.
- Integration prompts hand the agent the skill, the profile's module and the
  values entered, instead of restating the checklist.
- Prompt-builder fields are grouped under headings, at most two per row, with
  URLs and commands at full width.

### Removed

- `skills/desktop-ui-tools/`: its content already lives in
  `docs/references/desktop-apps.md` and `scripts/desktop-apps/AGENTS.md`; the
  Openbox hex-colour quoting rule moved into the docs.

### Fixed

- The panel refreshes after a job ends (e.g. `vpn up`) without a hard reload: a
  probe that started before the job can no longer refill the cleared cache,
  out-of-order poll replies are dropped, an ended event stream closes its
  connection so the browser reconnects and re-reads jobs, and a follow-up
  refresh catches services that report ready late.
- Integration prompts no longer reference the nonexistent
  `PROFILE_FULL_ON` / `PROFILE_LEAN_OFF`; the host-webapp `curl -w` format is no
  longer split by a literal newline.
- Installers: `install.sh` prompts for missing dependencies and prints ordered
  next steps; `install.ps1` checks WSL distros.
- `gcage status` and `gcage profile` work from outside the checkout; the
  `lean` preset loads even when an unrelated profile is misconfigured, and
  profiles switch tools on by their `tools` list.
- `scripts/_tools.sh` is Bash 3.2 compatible (macOS) and registers `t3-code`.
- AIStudio2API and Gemini-Web2API write Camoufox `policies.json` as soon as the
  runtime is downloaded, so it trusts Glassgate's CA on first launch
  (`SEC_ERROR_UNKNOWN_ISSUER`).

## [0.4.0] - 2026-12-14

### Security

- **The virtual desktop now requires authentication.** noVNC was served by a bare
  `websockify` static server: `http://127.0.0.1:7900/vnc.html` returned the client
  and `/websockify` answered `101` with no credential, so any local process or
  browser tab that knew the port had full input on the desktop while the rest of
  the sandbox was token-protected. It is now fronted by
  `virtual-desktop/bin/novnc-gate.py` (stdlib only):
    - `GET /open?token=...` exchanges the `0600` capability token for a
      role-bound `HttpOnly; SameSite=Strict` HMAC session cookie (`--view-only`
      links are confined to viewer role server-side and cannot claim control);
      the token never appears in a page, a redirect target or a log line.
    - Every static asset, `/session`, `/control` and the `/websockify` upgrade
      requires that cookie; the upgrade additionally requires a same-origin
      `Origin` and a signed per-tab client id (`403` otherwise).
    - Strict `Host` allowlist (anti DNS-rebinding), per-client CSRF on `/control`,
      constant-time comparisons, bounded per-peer failure tracking with `429`
      lockout, and rate-limited `401 /websockify` reconnect logging.
    - TigerVNC/`x11vnc` listen on a `0600` Unix socket instead of a TCP port
      (`x11vnc` passes `-rfbport 0` under `umask 0077`, and fallback `Xvfb` uses
      `-nolisten tcp`), so there is no unauthenticated RFB or X11 TCP listener.
    - `DISPLAY_REQUIRE_AUTH` is gone: authentication is not optional any more.
      `gcage display token [--rotate] [--revoke-sessions]` and `gcage display url`
      are the CLI side channel for humans and agents (`--revoke-sessions`
      hot-rotates `display-gate.key` to invalidate active cookies and tab ids).
- **Egress & sibling-runtime boundary hardening.**
  - In-container Glassgate defaults to `--all-ports`, enables
    `block_dns_tunneling: true` in `.devcontainer/sentinel/egress.yaml`, and
    applies an `ip6tables` non-loopback IPv6 egress guard (`GLASSGATE_V6`).
  - Sibling security-tool containers (`gcage-sec-strix`, `gcage-sec-decepticon`)
    disconnect from Docker's default `bridge` network after provisioning so
    outbound traffic routes exclusively through `gcage-sec-router`, and `status`
    never reports `scan_ready: true` when raw `/var/run/docker.sock` is mounted.
  - Pinned GitHub Actions to full 40-char commit SHAs, scoped `pages: write` to
    the deploy job, pinned Dockerfile `FROM` images by `@sha256:` digest, added
    `.github/dependabot.yml`, and documented the untrusted-data prompt-injection
    boundary in `AGENTS.md`.

### Added

- **Virtual desktop manual (`docs/references/virtual-desktop.md`)** covering the
  new invocation end to end: token -> cookie exchange, `gcage display url` /
  `display token [--rotate]`, the single resize owner and "Take control", agent
  automation recipes (CLI token side channel + Playwright/CDP), standalone
  Compose use, environment variables, and a troubleshooting table.
- Bash/zsh completion for `gcage display url --view-only --host` and
  `gcage display token --rotate` (`scripts/gcage __complete`).
- Version bumped to `0.4.0` (`display` 0.6.0, `cli` 0.4.0, `control-panel`
  1.0.1, `skills` 0.3.1) because the desktop URL and auth model changed.

### Fixed

- **Extra browser windows no longer fight over the desktop size.** Each window
  used to negotiate its own `SetDesktopSize`, so two tabs (or a tab plus a second
  browser) resized the XRandR desktop back and forth continuously, making apps
  like Qoder re-layout and the view blink. The gateway now enforces a single
  owner of input and remote resize, drops `KeyEvent`, `PointerEvent` (including
  7-byte `ExtendedPointerEvent`), `ClientCutText`, `xvpOp`, `SetDesktopSize` and
  QEMU key events from viewers *server side*, coalesces controller resizes
  (350 ms with trailing-edge flush), and the in-page pill exposes "Take control"
  for controller-capable windows. Closing the owner promotes the remaining
  window back to control.
- Standalone `virtual-desktop/Dockerfile` now invokes `novnc-inject.py` so
  noVNC >= 1.5 builds on Ubuntu 26.04 load the clipboard bridge and control pill.
- `scripts/desktop-ctl.sh` (`gcage desktop <app> login|status|open`) now resolves
  the tokenized link via `display-ctl.sh url` instead of printing bare `/vnc.html`.
- The Control Panel desktop buttons now mint a tokenized link through
  `gcage display url` instead of linking `http://127.0.0.1:7900/`.
- `display stop` is scoped to its own `NOVNC_PORT`, so stopping one display
  stack no longer kills another stack's gateway.
- Static assets reached through the injected-script symlinks are served again
  (the gateway serves the noVNC tree itself, with `Cache-Control: no-cache`).

## [0.3.0] - 2026-12-14

Initial public release of Glasscage.

### Added

- **Self-built Ubuntu 26.04 devcontainer workstation**
  - Builds locally with zero third-party devcontainer image dependencies, read-only `.devcontainer/` mount, and isolated per-tool scratchpad directories under `/scratchpad/`.
  - Host repositories are mounted explicitly via `gcage link add <path>` (read-only host `~/.gitconfig` for commit attribution; pushing from inside the container is disabled by default).
  - Every optional tool is gated behind `.devcontainer/tools.env` with git-ignored `.devcontainer/tools.local.env` overrides and profile presets (`gcage profile lean|default|security|full`).
- **Host CLI (`glasscage` / `gcage`) & One-Line Installers**
  - Unified host lifecycle CLI with bash and zsh tab completion (`install.sh` for macOS/Linux, `install.ps1` for Windows PowerShell, plus source install).
  - Automatic loopback host-port probing for local gateway services (starts at standard port, steps up only if busy, and reuses the container's existing binding on restart/rebuild).
  - Bidirectional single-port bridges (`gcage host-port` and `gcage forward`) bound strictly to `127.0.0.1`.
- **Offline Local Web Control Panel (`control-panel/`)**
  - Runs strictly on `127.0.0.1` with zero external fonts, scripts, or CDNs (`default-src 'none'` CSP), strict `Host` header allowlist, 256-bit capability token -> `HttpOnly; SameSite=Strict` HMAC-SHA3-256 session cookie, per-session CSRF + Origin checks, and optional Post-Quantum hybrid TLS 1.3 (`gcage panel --tls`, `X25519MLKEM768`).
  - Live CPU, memory, disk, and process telemetry, service controls, tool switchboard, egress policy tester, safe copy-paste CLI wizards, and skill-grounded integration prompts.
- **Portable Virtual Desktop (`virtual-desktop/`)**
  - Built-in TigerVNC + noVNC web desktop on `http://127.0.0.1:7900/` (with `Xvfb + x11vnc` fallback), dynamic browser-window resizing, Openbox window manager, clickable `tint2` dock, clipboard bridge, and CLI automation (`gcage display screenshot|record|click|type|windows|resize`).
  - Generic desktop app controller (`gcage desktop`) driven by single-file configs in `scripts/desktop-apps/*.conf` with isolated Chrome DevTools ports.
  - Also usable standalone via `virtual-desktop/docker-compose.yml`.
- **Transparent Network Inspection & Egress Policy (Glassgate `0.2.1`)**
  - Dual-arch Linux binaries (`amd64` + `arm64`) with SHA-256 verification and transparent TLS inspection on `127.0.0.1:8090`.
  - Global and per-process egress allowlists and blocklists (`/shared/egress.yaml`), URI/path filtering, DNS lockdown (`UDP:53`), and QUIC/HTTP3 (`UDP:443`) + IPv6 transparent bypass prevention.
  - Unified Match & Replace and Find & Block engine (`/shared/rewrites.yaml`, `glassgate` rewrites CLI) plus Wireshark/PCAP export (`gcage inspect`).
- **Credentials, Skills & Open-Source Hygiene**
  - Docker named volumes paired with atomic host backups (`gcage backup-secrets` / `gcage restore-secrets`) and WAL-safe SQLite snapshots so logins survive rebuilds and deleted tokens stay deleted.
  - Local agent skill sync (`gcage sync-skills`) including the upstream Glassgate runbook (`skills/glassgate/SKILL.md`, refreshable via `scripts/update-glassgate-bin.sh --sync-skill`).
  - Apache-2.0 `LICENSE`, `NOTICE`, `SECURITY.md`, `CONTRIBUTING.md`, GitHub issue/PR templates, CI validation + repository hygiene guard (`scripts/check-repo-hygiene.py`), and a 100% offline project site (`docs/site/`) with GitHub Pages deployment workflow.
