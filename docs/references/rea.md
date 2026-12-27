# REA (Reverse Engineer Anything)

`rea-agents` provides a local CLI and MCP server (~288 tools) for reverse engineering binaries, Electron/JS apps, APKs, WASM, firmware, and web bundles. It belongs to the **`security` profile** (`INSTALL_REA=0` by default in `.devcontainer/tools.env`).

## Quick Start (Host Terminal)

If you already have a running container (or after enabling `INSTALL_REA=1`), run these in order from your **host terminal**:

```bash
# 1. Install or upgrade rea-agents globally (avoids npx cache drift/prompts)
gcage rea update

# 2. Provision optional analysis engines as needed
gcage rea provider-install kuna        # Fast static musl decompiler (~90 MB, amd64 + arm64)
gcage rea provider-install ghidra      # Ghidra 12.x + Temurin JDK 25 (~3 GB free needed)
gcage rea provider-install jadx        # Optional: Android APK -> Java (~2 GB free needed)

# 3. Refresh agent MCP registrations and verify
gcage rea setup --yes --all-detected
gcage rea providers
gcage rea doctor
```

Restart whichever AI agent you use (Claude Code, Devin, Cursor, etc.) after step 3 so it reloads the updated `rea` MCP server.

## Layout

| Path | Purpose |
| --- | --- |
| `/opt/npm-global/bin/rea` | Global `rea-agents` install (outside `$HOME`, no `npx` cache drift) |
| `/opt/rea-pwntools/` | Python 3.13 venv (`pwntools==4.15.0`, `pyelftools==0.33`, `unicorn==2.1.2`) |
| `/opt/hopper/bin/Hopper` | Hopper Disassembler demo (`amd64` only, ~70 MB) |
| `/opt/kuna/kuna` | Kuna static `musl` decompiler (`amd64` + `arm64`, Apache-2.0 `LICENSE` + `NOTICE`, symlinked to `/usr/local/bin/kuna`) |
| `/opt/ghidra/` + `/opt/jdk-25/` | Optional Ghidra 12.x + Temurin JDK 25 (provisioned on demand) |
| `/opt/jadx/` | Optional `jadx-headless-mcp` 0.8.0 JAR (SHA-256 verified, on demand) |
| `~/.config/rea/` | Provider config JSON (persisted via `scripts/_secret_paths.sh`) |
| `/scratchpad/rea/` | Working directory and backup snapshots |
| `/shared/logs/rea.log` | Update and provider provisioning log |

## Enabling & Updating

```bash
# Enable in security profile (or individually) and rebuild
gcage profile security
# or:
gcage tools enable rea
gcage rebuild

# Update live from CLI (also available from Control Panel -> Tools & Profiles)
gcage rea update
```

`gcage rea update` installs `rea-agents@latest` into `/opt/npm-global`, refreshes MCP registrations (`rea setup --yes --all-detected`), preserves configured provider paths, and runs `rea doctor`.

## Analysis Providers (On-Demand Provisioning)

| Provider | Default | Disk | Command |
| --- | --- | --- | --- |
| **Hopper** (free demo, 30-min cap, `amd64` only) | Bundled with `INSTALL_REA=1` | ~70 MB | `gcage rea provider-install hopper` |
| **pwntools** (`inspect-binary-layout`) | Bundled with `INSTALL_REA=1` | ~176 MB | `gcage rea provider-install pwntools` |
| **Kuna** (static `musl`, Apache-2.0, `amd64` + `arm64`) | Bundled with `INSTALL_REA=1` | ~90 MB | `gcage rea provider-install kuna` |
| **Ghidra 12.x + JDK 25** (free OSS, headless) | Opt-in on demand | ~3 GB free needed | `gcage rea provider-install ghidra` |
| **JADX 0.8.0** (Android APK -> Java) | Opt-in on demand | ~2 GB free needed | `gcage rea provider-install jadx` |
| **IDA Pro MCP** | Opt-in (user-supplied) | — | `gcage exec rea config --set REA_IDA_MCP_CONFIG=/path/to/ida.json` |

To point REA at a pre-existing Kuna binary instead of installing the latest release, run:

```bash
gcage exec rea config --set REA_KUNA_COMMAND=/path/to/kuna
```

Check provider health at any time:

```bash
gcage rea status
gcage rea providers
gcage rea doctor
```

## Notes

- **Kuna design & engine choice:** Glasscage downloads the official static `musl` release from `Noelo-Lab/kuna` over HTTPS TLS 1.2+, verifies the release SHA-256 digest, preserves Apache-2.0 `LICENSE` and `NOTICE` under `/opt/kuna/`, and wires `/usr/local/bin/kuna` + `REA_KUNA_COMMAND`. Pin a release via `KUNA_VERSION` (build arg or env var). Use **Kuna** for fast ELF/PE/Mach-O decompilation; prefer **Ghidra** on raw firmware images or PowerPC VLE.
- **Privileges (`pkexec`):** REA's Linux installer calls `pkexec` (never `sudo`). Glasscage ships a non-SUID compatibility shim at `/usr/local/bin/pkexec` (diverted at `/usr/bin/pkexec`) that delegates to passwordless `sudo`.
- **Displays (`:99` vs private `Xvfb`):** `:99` is Glasscage's persistent virtual desktop (`Xtigervnc :99`). REA spawns its own private `Xvfb` per Hopper session and cleans it up on exit. Inspect or clean unrelated orphaned `Xvfb` servers with `gcage display list` and `gcage display clean-orphans`.
- **Large Rust binaries:** Ubuntu 26.04's `/bin/ls` is the Rust `uutils` binary (~15k procedures). If Hopper hits its default `120000` ms startup timeout, raise `hopper.startup_timeout_ms` to `300000`.
- **Egress policy:** `.devcontainer/sentinel/egress.yaml` defines a fail-closed `rea` rule for `Hopper` and `rea` (allowing `registry.npmjs.org`, `www.hopperapp.com`, and GitHub/Adoptium/PyPI release hosts for updates and on-demand providers). Note that Glassgate matches `/proc/<pid>/comm`; CLI `rea` invokes `node` and Hopper invokes `Hopper`.
