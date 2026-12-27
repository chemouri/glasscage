# Security-testing agents: Strix, Decepticon & OpenHack

Two offensive-security agents on the same seam as the other CLIs, **opt-in**
(shipped off in `.devcontainer/tools.env`): enable them with

```bash
gcage profile security   # default set + strix + decepticon on
gcage rebuild
```

(`gcage profile full` also enables everything else; `lean`/`default` keep
them off.)

### Isolated Operator Architecture

Both tools spawn Docker worker sandboxes (`ghcr.io/usestrix/strix-sandbox`, `decepticon-sandbox`).
To protect your main workspace:

- **Host Docker socket is NOT mounted inside your devcontainer**: Running `strix` or `decepticon` directly inside a devcontainer terminal (`gcage shell`) will report `DOCKER NOT INSTALLED` because the devcontainer has no Docker daemon access by design.
- **Run scans from the host CLI or Control Panel**:
  - `gcage strix scan --target <target>`
  - `gcage decepticon scan --target <target>`
  - Or click **Scan** in the Control Panel (**Services & Desktop** -> **Security Sandbox Router & Isolated Tools**).
- **Network Isolation**: Scans run in dedicated CLI containers (`gcage-sec-strix`, `gcage-sec-decepticon`) attached to the `--internal` bridge `gcage-sec-net` (`10.234.0.0/24`) and route through `gcage-sec-router` (Glassgate v0.5.5). Outbound traffic is fail-closed.

Only run these tools against systems you own or have written authorization
to test.

## Strix (`strix`) — usestrix/strix

Open-source AI pentesting agent. Installed into operator CLI container `gcage-sec-strix`.

```bash
gcage security-tool strix status
gcage security-tool strix version
gcage strix scan --target http://example.com -m quick -n --max-turns 3
```

Results land in `scratchpad/security-tools/strix/strix_runs/`. OmniRoute models (like `dva/swe-2-flash-medium`) auto-wire when `OPENAI_API_BASE` is unset.

## Decepticon (`decepticon`) — BitterSecurity/Decepticon

Autonomous red-team agent. Installed into operator CLI container `gcage-sec-decepticon`.

```bash
gcage security-tool decepticon status
gcage security-tool decepticon version
gcage decepticon scan --target http://example.com
```

Control: `gcage decepticon` (same subcommand set as strix), `gcage upgrade`
support. Sentinel entry `decepticon`: decepticon.red, GitHub releases, LLM
providers, OAuth hosts, Docker registries, LangSmith allowed.

## OpenHack (`openhack`) — openhackai/OpenHack

AI source scanner and pentest harness with a web dashboard, in operator container
`gcage-sec-openhack`. Full guide: [openhack.md](openhack.md).

```bash
gcage openhack provision --confirm
gcage openhack url      # dashboard on a probed free loopback port
gcage openhack doctor
```

## REA (`rea`) — Reverse Engineer Anything (`rea-agents`)

Local CLI and MCP server (~288 tools) for reverse engineering binaries,
Electron/JS apps, APKs, WASM, and firmware. **Opt-in** (`INSTALL_REA=0` by
default, enabled by `gcage profile security` and excluded from `default`).
Unlike the operator-container tools above, REA runs inside the devcontainer
under a fail-closed Glassgate egress rule (`rea` + `Hopper`).
Full guide: [rea.md](rea.md).

```bash
gcage rea status
gcage rea providers
gcage rea update                        # Global npm update + MCP refresh + doctor
gcage rea provider-install kuna         # Static musl decompiler (amd64 + arm64)
gcage rea provider-install ghidra       # Opt-in on demand (also: jadx, pwntools, hopper)
```

Hopper demo (`amd64` only, ~70 MB), the pinned `pwntools` venv (~176 MB), and
Kuna static `musl` (dual-arch, SHA-256 verified, Apache-2.0) ship with
`INSTALL_REA=1`; Ghidra 12.x + JDK 25 and JADX stay on demand. See
`skills/rea/SKILL.md` for agent operator guidance.

## Privacy

The container-wide telemetry opt-outs in `containerEnv`
(`DO_NOT_TRACK=1`, `OTEL_SDK_DISABLED=true`, …) apply to these too; set
`TRACELOOP_API_KEY` only if you want Strix's tracing (its host is blocked in
the sentinel policy by default).
