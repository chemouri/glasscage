# Qoder CLI and IDE (profile: coder)

The managed slugs are **qoder-cli** and **qoder-ide** (grouped with `t3-code`
in the `coder` profile). Vendor names remain
`qodercli` (CLI), `qoder` (IDE launcher), and `qoder-ide` (IDE ELF).
Both switches ship **off**, including in `default`, `lean`, and `security`.
`full` enables both; `coder` enables the default set plus both Qoder tools
(and T3 Code).

```sh
gcage profile coder                 # or: gcage profile full
gcage tools enable qoder-cli        # CLI only
gcage tools enable qoder-ide        # IDE only
gcage tools disable qoder-cli qoder-ide
gcage rebuild                      # switches affect the next image build
```

## CLI

```sh
gcage qoder-cli login
gcage qoder-cli status
gcage qoder-cli run --help
gcage qoder-cli backup
gcage qoder-cli update
```

The CLI is unpacked to `/opt/qoder-cli`; `qodercli` is on PATH.
`QODER_CONFIG_DIR=/home/vscode/.config/qoder-cli` isolates its credentials
and preferences from the IDE's `~/.qoder`. The named volume and
`/scratchpad/qoder-cli/backup/home` preserve state; executable/plugin caches
are excluded from backups. `DO_NOT_TRACK=1` is set by the controller.
Run `qodercli` directly inside the sandbox or use `gcage qoder-cli run ...`.
No unattended agent or remote-control daemon is started at boot.

## IDE

```sh
gcage qoder-ide start               # same as gcage desktop qoder-ide start
gcage qoder-ide login
gcage display screenshot
gcage qoder-ide status
gcage qoder-ide stop
```

The official Linux `.deb` linked at <https://qoder.com/download> is extracted
(not installed via dpkg) into `/opt/qoder-ide`. Its bundled `bin/qoder`
launcher remains available as `qoder`. The desktop controller launches the
ELF on `DISPLAY=:99`, registers `qoder://` callbacks, adds the Openbox/dock
entry, and exposes CDP at **127.0.0.1:9337** (next allocation after Trae 9335
and OpenWork 9336). Override with `QODER_IDE_CDP_PORT` if needed; no CDP port
is published to the host. Humans use noVNC on port 7900.

`~/.config/Qoder` and `~/.qoder` have separate named volumes and state-only
secret mappings. Backups live in `/scratchpad/qoder-ide/backup/{config,home}`.
Settings are merged on start using a private temporary file and atomic rename:
telemetry off, legacy telemetry/crash reporting off, auto-update disabled.
Non-strict-JSON settings are left intact with a warning. Account-level data
sharing controls must be reviewed after sign-in: telemetry opt-out is not a
promise that inference/indexing never uploads code.

## Releases and egress

`scripts/install-qoder.sh` is shared by the image and runtime updates.
CLI pin: 1.1.111, official per-version manifest SHA256 required.
IDE pin: 1.44.1, reviewed amd64/arm64 SHA256 values. Updating the IDE pin
requires adding reviewed checksums. Build checks use `file` and `readelf`,
**never launch the GUI**. Executable trees are not volume-mounted or included
in `_secret_paths.sh`.

Sentinel rules match vendor process names and allow only listed international
Qoder auth/inference/release hosts and selected marketplace/GitHub hosts.
Unknown destinations fail closed while enforcement is active; Sentry,
PostHog, Umeng and mmstat analytics hosts are explicitly blocked. Interactive
browser OAuth uses the separate `devc-browser` process policy. Additional
provider/extension hosts require deliberate policy review, not blanket
`*.aliyuncs.com` access.
