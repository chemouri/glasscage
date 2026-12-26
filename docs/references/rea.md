# REA (Reverse Engineer Anything)

`rea-agents` provides a local CLI and MCP server (~288 tools) for reverse engineering binaries, Electron/JS apps, APKs, WASM, firmware, and web bundles. It belongs to the **`security` profile** (`INSTALL_REA=0` by default in `.devcontainer/tools.env`).

## Layout

| Path | Purpose |
| --- | --- |
| `/opt/npm-global/bin/rea` | Global `rea-agents` install (outside `$HOME`, no `npx` cache drift) |
| `/opt/rea-pwntools/` | Python 3.13 venv (`pwntools==4.15.0`, `pyelftools==0.33`, `unicorn==2.1.2`) |
| `/opt/hopper/bin/Hopper` | Hopper Disassembler demo (`amd64` only, ~70 MB) |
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
| **pwntools** (`inspect-binary-layout`) | Bundled with `INSTALL_REA=1` | ~200 MB | `gcage rea provider-install pwntools` |
| **Ghidra 12.x + JDK 25** (free OSS, headless) | Opt-in on demand | ~3 GB free needed | `gcage rea provider-install ghidra` |
| **JADX 0.8.0** (Android APK -> Java) | Opt-in on demand | ~2 GB free needed | `gcage rea provider-install jadx` |
| **IDA Pro MCP** | Opt-in (user-supplied) | — | `rea config --set REA_IDA_MCP_CONFIG=/path/to/ida.json` |
| **Kuna** (`1.1000`) | Opt-in (user-supplied) | — | `rea config --set REA_KUNA_COMMAND=/opt/kuna/kuna` |

Check provider health at any time:

```bash
gcage rea status
gcage rea providers
gcage rea doctor
```

## Notes

- **Privileges (`pkexec`):** REA's Linux installer calls `pkexec` (never `sudo`). Glasscage ships a non-SUID compatibility shim at `/usr/local/bin/pkexec` (diverted at `/usr/bin/pkexec`) that delegates to passwordless `sudo`.
- **Displays (`:99` vs private `Xvfb`):** `:99` is Glasscage's persistent virtual desktop (`Xtigervnc :99`). REA spawns its own private `Xvfb` per Hopper session and cleans it up on exit. Inspect or clean unrelated orphaned `Xvfb` servers with `gcage display list` and `gcage display clean-orphans`.
- **Large Rust binaries:** Ubuntu 26.04's `/bin/ls` is the Rust `uutils` binary (~15k procedures). If Hopper hits its default `120000` ms startup timeout, raise `hopper.startup_timeout_ms` to `300000`.
- **Egress policy:** `.devcontainer/sentinel/egress.yaml` defines a fail-closed `rea` rule for `Hopper` and `rea` (allowing `registry.npmjs.org`, `www.hopperapp.com`, and GitHub/Adoptium release hosts for updates and on-demand providers). Note that Glassgate matches `/proc/<pid>/comm`; CLI `rea` invokes `node` and Hopper invokes `Hopper`.
