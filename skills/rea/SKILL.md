---
name: rea
description: Use when asked to install, update, troubleshoot, or check REA (rea-agents) and its analysis providers (Hopper, pwntools, Kuna, Ghidra, JADX, IDA) in Glasscage, or run `gcage rea`. Not for the reverse-engineering workflow itself (use `reverse-engineer-anything`).
---

# REA Operator (Glasscage)

REA (`rea-agents`) runs inside the devcontainer (profile: `security`, `INSTALL_REA=0` by default) under a fail-closed Glassgate rule (`rea` + `Hopper`).
Read `docs/references/rea.md` for full layout, disk sizes, and caveats.

## From the host terminal (newbie quick start)

```bash
gcage rea update                       # 1. Install/upgrade rea-agents globally + refresh MCPs
gcage rea provider-install kuna        # 2. Kuna static musl decompiler (amd64/arm64, SHA-256 verified)
gcage rea provider-install ghidra      # 3. Ghidra 12.x + Temurin JDK 25 (~3 GB free needed)
gcage rea provider-install jadx        # 4. Optional: Android APK -> Java (~2 GB free needed)
gcage rea setup --yes --all-detected   # 5. Refresh agent MCP registrations
gcage rea providers && gcage rea doctor
```

Restart any open AI agent after `setup` so it picks up the new providers.

## From inside the devcontainer

```bash
/workspace/scripts/rea-ctl.sh status
/workspace/scripts/rea-ctl.sh providers
/workspace/scripts/rea-ctl.sh doctor
/workspace/scripts/display-ctl.sh list
/workspace/scripts/display-ctl.sh clean-orphans --dry-run
```

## Rules & boundaries

- **Kuna vs. Ghidra:** Use **Kuna** for fast offline ELF/PE/Mach-O decompilation (no glibc warnings via the static `musl` build). Prefer **Ghidra** for raw firmware images, PowerPC VLE, and deep cross-reference work.
- **Hopper (`amd64` only):** Uses REA's own private `Xvfb` — never start a second server on `:99` (that is Glasscage's live `Xtigervnc :99` desktop). If large Rust binaries (like Ubuntu 26.04 `/bin/ls`) hit the 120s timeout, raise `hopper.startup_timeout_ms`.
- **Global install over `npx`:** Use `gcage rea update` (installs to `/opt/npm-global`) instead of mixing `npx rea-agents@latest` and `npx rea-agents`, which causes `_npx/<hash>` `config_drift` warnings.
- **User-supplied providers:** For IDA Pro, run `gcage exec rea config --set REA_IDA_MCP_CONFIG=/path/to/ida-mcp.json`.
- **Persistence:** `~/.config/rea/` is backed up to `secrets/rea/config/`; `/opt/*` trees survive `down`/`up` and are rebuilt with `INSTALL_REA=1`.
