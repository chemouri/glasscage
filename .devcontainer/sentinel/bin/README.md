# Vendored Glassgate Binaries

This directory holds self-contained prebuilt Linux release binaries of
[Glassgate](https://github.com/Correlens/glassgate) so hosts on both
**x86_64 (`amd64`)** and **Apple Silicon (`arm64`)** can build and run this
devcontainer offline without a Rust toolchain or cross-compiler installed.

- `glassgate-linux-amd64` / `.sha256` — stripped ELF binary (Ubuntu 24.04+ / Debian Bookworm+ compatible)
- `glassgate-linux-arm64` / `.sha256` — same, for `arm64` Docker hosts (Apple Silicon)
- `VERSION` — upstream release version (or `<version>+<short_sha>` when built from main)
- `glassgate-ca.crt` — bundled public Root CA cert (never `ca.key`)
- `LICENSE.glassgate` / `NOTICE.glassgate` — upstream Apache-2.0 license and attribution notice

Every refresh below also syncs the upstream agent runbook (`skills/glassgate.md`)
into `skills/glassgate/SKILL.md` so in-container agents stay up to date with new
Glassgate CLI flags, Find & Block rules, MCP tools, and REST endpoints.

## Refreshing binaries and upstream skill

Pull checksum-verified release artifacts (`x86_64` + `arm64`) and sync the skill via `gh`:

```bash
./scripts/update-glassgate-bin.sh --from-release latest
```

Or build both `amd64` and `arm64` directly from a local `glassgate` checkout
inside Docker (`rust:1.100-bookworm` + `gcc-aarch64-linux-gnu`):

```bash
./scripts/update-glassgate-bin.sh --build-docker ~/workspace/GitHub/glassgate
```

To refresh **only** `skills/glassgate/SKILL.md` without rebuilding binaries:

```bash
./scripts/update-glassgate-bin.sh --sync-skill
```
