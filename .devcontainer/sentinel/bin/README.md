# Vendored Glasstap Binaries

This directory holds self-contained prebuilt Linux release binaries of
[Glasstap](https://github.com/Correlens/glasstap) so hosts on both
**x86_64 (`amd64`)** and **Apple Silicon (`arm64`)** can build and run this
devcontainer offline without a Rust toolchain or cross-compiler installed.

- `glasstap-linux-amd64` / `.sha256` — stripped ELF binary (Ubuntu 24.04+ / Debian Bookworm+ compatible)
- `glasstap-linux-arm64` / `.sha256` — same, for `arm64` Docker hosts (Apple Silicon)
- `VERSION` — upstream release version (or `<version>+<short_sha>` when built from main)
- `LICENSE.glasstap` / `NOTICE.glasstap` — upstream Apache-2.0 license and attribution notice

Every refresh below also syncs the upstream agent runbook (`skills/glasstap.md`)
into `skills/glasstap/SKILL.md` so in-container agents stay up to date with new
Glasstap CLI flags, Find & Block rules, MCP tools, and REST endpoints.

## Refreshing binaries and upstream skill

Pull checksum-verified (and cosign-verified when `cosign` is installed) release artifacts (`x86_64` + `arm64`) and sync the skill via `curl` / `gh`:

```bash
./scripts/update-glasstap-bin.sh --from-release latest
```

Or build both `amd64` and `arm64` directly from a local `glasstap` checkout
inside Docker (`rust:1.100-bookworm` + `gcc-aarch64-linux-gnu`):

```bash
./scripts/update-glasstap-bin.sh --build-docker ~/workspace/GitHub/glasstap
```

To refresh **only** `skills/glasstap/SKILL.md` without rebuilding binaries:

```bash
./scripts/update-glasstap-bin.sh --sync-skill
```
