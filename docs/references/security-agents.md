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
- **Network Isolation**: Scans run in dedicated CLI containers (`gcage-sec-strix`, `gcage-sec-decepticon`) attached to the `--internal` bridge `gcage-sec-net` (`10.234.0.0/24`) and route through `gcage-sec-router` (Glasstap v0.6.0). Outbound traffic is fail-closed.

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

**Router enforcement for Decepticon's own stack.** The launcher starts a Docker
Compose stack (LiteLLM, PostgreSQL, Neo4j, LangGraph, the Kali sandbox, and
opt-in profiles) on the host daemon. gcage keeps all of it behind
`gcage-sec-router`:

- The stack networks (`decepticon_decepticon-net` `10.234.11.0/24`,
  `decepticon_sandbox-net` `10.234.12.0/24`) are created by gcage as
  `--internal`, with the router attached at `.2`. They have no NAT route out.
- A docker shim in `gcage-sec-decepticon` adds a generated
  `docker-compose.gcage.yml` to the launcher's compose calls (networks become
  those external internal ones, DNS is the router), rejects any other network
  or `network_mode`, and sets each container's default route to the router.
- Enforcement is tied to a reviewed fixture,
  `scripts/security-tools/decepticon/compose-fixture.json` (Decepticon version
  and the sha256 of upstream's `docker-compose.yml`). If the compose file differs,
  the stack is refused instead of started unrouted. Bumping the Decepticon pin
  needs a reviewed fixture; a guard test fails otherwise.
- `gcage decepticon doctor` checks the shim, the fixture match and every stack
  container's networks and default route.

- Every stack service gets a CA bundle (system roots plus the router CA) and
  `SSL_CERT_FILE` / `REQUESTS_CA_BUNDLE` / `CURL_CA_BUNDLE` /
  `NODE_EXTRA_CA_CERTS` pointing at it, so HTTPS from the stack is decrypted
  and inspected instead of failing with `TLS_ERROR`.

The stack's LLM traffic goes through the router like everything else, so the
model endpoint must be allowlisted (`gcage security-tool router allow <host>`).

### Allowlisting an IP instead of a hostname

`gcage security-tool router allow 172.17.0.3` (or `gcage openhack allow <ip>`)
works for gateways that have no hostname, such as OmniRoute on the Docker
bridge. Two router changes make that possible, and both are applied for you:

- Glasstap's `block_direct_ip` mitigation is switched off. It rejects every IP
  literal, even allowlisted ones. With `default_action: block` (refused
  otherwise), IPs that are not in `allowed_domains` remain blocked.
- Private IPs (`10/8`, `172.16/12`, `192.168/16`) are redirected into the proxy
  through the `gcage_ipallow` nftables table, because Glasstap's own rules let
  private ranges bypass it and the router's forward-drop then discards them.
  The table is rebuilt from the live allowlist on every `allow` and router start.

An IP entry allows every port on that IP and cannot be checked against TLS SNI,
so prefer a hostname when one exists. To undo, remove the IP in the router UI
and set `block_direct_ip: true` again.

### Raw TCP (SSH, SMTP, databases) through the router

Since Glassgate/Glasstap v0.5.6 every connection the router passes through untouched
(server-speaks-first protocols, non-HTTP bytes, `ignore_hosts` and
auto-passthrough TLS) is checked against the egress policy first. TLS is matched
on its SNI; raw TCP carries no hostname, so it is matched on the destination IP
and is blocked unless that IP is allowlisted (`gcage security-tool router allow
<ip>`, see above). A scan that connects to a target by bare IP, rather than by
hostname, is blocked the same way.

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
under a fail-closed Glasstap egress rule (`rea` + `Hopper`).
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
