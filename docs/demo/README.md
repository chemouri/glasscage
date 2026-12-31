# Terminal Demos

This directory holds reproducible [VHS](https://github.com/charmbracelet/vhs)
tape scripts that showcase read-only `gcage` CLI workflows. Generated GIF/MP4
assets are intentionally not committed here to keep the repository lightweight.

## Prerequisites

Install VHS along with its runtime dependencies (`ttyd` and `ffmpeg`):

```bash
# macOS / Linux (Homebrew)
brew install vhs

# Or via Go
go install github.com/charmbracelet/vhs@latest
```

See the [VHS installation guide](https://github.com/charmbracelet/vhs#installation)
for other platforms and package managers.

## Regenerating the demo locally

From the repository root, run:

```bash
vhs docs/demo/overview.tape
```

This writes `docs/demo/overview.gif` using the layout, font, and timing defined
in [`overview.tape`](overview.tape).

## Recording hygiene

- Stick to read-only commands (`gcage banner`, `--help`, `profile show`,
  `status`, `egress status`).
- Before sharing or embedding a rendered GIF, verify that no local usernames,
  hostnames, file paths, local IPs, tokens, or `secrets/` contents appear in
  the recording.
