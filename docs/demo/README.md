# Terminal & Desktop Demos

This directory holds reproducible [VHS](https://github.com/charmbracelet/vhs)
tape scripts, the compact README CLI walkthrough GIF (`overview.gif`, `< 1 MB`),
and a desktop capture helper (`record.sh`). Larger MP4 desktop recordings are
kept uncommitted to keep the repository lightweight.

## Contents

- [`overview.tape`](overview.tape) & [`overview.gif`](overview.gif) — read-only CLI tour (`banner`, `--help`, `profile show`, `status`, `egress status`, `egress test`, `restore-secrets --help`)
- [`egress-and-secrets.tape`](egress-and-secrets.tape) — focused read-only egress rule check & secret restore tour
- [`record.sh`](record.sh) — records a 45s virtual desktop clip (`:99`) from the running container into `desktop-demo.mp4` and a <=5 MB `desktop-demo.gif`
- [`explainer-video-with-gflow.md`](../references/explainer-video-with-gflow.md) — end-to-end guide for producing narrated, captioned explainer videos inside Glasscage using `gflow` (CLI / MCP), Playwright, and `ffmpeg`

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

## Regenerating locally

From the repository root:

```bash
vhs docs/demo/overview.tape
vhs docs/demo/egress-and-secrets.tape

# Optional: record live desktop (:99) while a container is running
./docs/demo/record.sh
```

## Recording hygiene

- Stick to read-only or non-secret commands (`gcage banner`, `--help`, `profile show`,
  `status`, `egress status`, `egress test`).
- Never run `gcage sentinel url`, `gcage display url`, or `cat secrets/*` while recording.
- Before sharing or embedding a rendered GIF/MP4, verify that no local usernames,
  hostnames, file paths, local IPs, tokens, or `secrets/` contents appear in
  the recording.
