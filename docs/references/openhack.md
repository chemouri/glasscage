# OpenHack (`openhack`)

AI source-code scanner and pentest harness with a local web dashboard.
Upstream: <https://github.com/openhackai/OpenHack> (AGPL-3.0-only from v2.1.0;
v2.0.0 and earlier are MIT). Opt-in: `gcage profile security`, switch
`INSTALL_OPENHACK` in `.devcontainer/tools.env`.

## What it is, and why it is shaped like Strix and Decepticon

OpenHack ships as one standalone binary (Bun runtime, dashboard assets and
pentest engine inside). Source scans need only a model provider. **Pentests need a
Docker daemon**: the engine runs in its own container and pulls three images
(engine, agent sandbox with browser and tools, egress proxy). The devcontainer has
no Docker socket by design, so, like the other security tools, the real thing runs
in an operator container managed from the **host**:

| Piece | Where | Notes |
| --- | --- | --- |
| `/usr/local/bin/openhack` stub | devcontainer image (`INSTALL_OPENHACK`) | prints how to reach the real tool |
| `scripts/openhack-ctl.sh` | devcontainer | PATH stub check, reads the host state file (`status`, `url`, `logs`, `version`, `home`) |
| `startup.d/43-openhack.sh` | devcontainer | runs `openhack-ctl.sh ensure`, skipped when the switch is `0` |
| `gcage-sec-openhack` | host Docker | pinned binary mounted read-only, docker socket, on `gcage-sec-net` only |
| `gcage-sec-openhack-ui` | host Docker | dual-homed relay that publishes the dashboard on **host loopback** |
| `gcage-sec-router` | host Docker | Glassgate egress router shared with Strix/Decepticon |
| state | `scratchpad/security-tools/openhack/` | `.openhack/` (keys, scans, findings), `backup/`, `logs/`, `ui.port`, `state.json` |

Pin: `scripts/security-tools/openhack.json` (version 2.1.1, per-arch SHA-256 of
the release tarball, equal to upstream's published `.sha256`). The binary
self-updates by default; here that is switched off (`updateCheck off`,
`OPENHACK_NO_UPDATE_CHECK=1`, read-only mount) so the reviewed pin cannot drift
mid-engagement. Telemetry is off (`OPENHACK_TELEMETRY=off`). The optional hosted
sign-in (`OPENHACK_ACCOUNT=1`, `*.openhack.com`) is not enabled and the hosts are
blocked in the sentinel rule.

## Commands (run on the host)

```bash
gcage openhack provision --confirm   # first time: router, operator, dashboard, relay
gcage openhack status                # JSON: container, isolation, ui_port, ui_url, ui_healthy
gcage openhack url                   # http://127.0.0.1:<port>/   (also: gcage openhack ui)
gcage openhack doctor                # dependency / container / gateway / loopback checks
gcage openhack start|stop|restart   # restart = dashboard + relay only (seconds); stop = whole operator container
gcage openhack logs
gcage openhack add-project ~/src/app # copy a source tree where the container can see it
gcage openhack scan [dir] [--openai|--anthropic|--codex ...]   # CLI scan; args pass through
gcage openhack backup | restore [--force]
gcage openhack build-images          # patched, router-aware pentest images (prebuild)
gcage openhack preflight             # seed the router allowlist with baseline hosts
gcage openhack allow <host>...       # add exact target / model hosts, live (add --subdomains for *.host)
gcage openhack update                # vendored: reports pinned vs latest only
gcage openhack dispose --confirm     # removes both containers, keeps scratchpad state
```

Inside `gcage shell`, `/workspace/scripts/openhack-ctl.sh status|url|logs|version|home`
read the same state.

### The dashboard port

Nothing is hardcoded. At first start the runtime asks the kernel for a free
loopback port, saves it in `scratchpad/security-tools/openhack/ui.port`, runs the
dashboard on it, and prints it from `status`, `url` and `provision`. The same
number is used in the operator container, on the relay and on the host because
OpenHack rejects any request whose `Host` header is not `127.0.0.1:<its own
port>` (HTTP 403, verified). If the saved port is later taken by something else it
is re-probed.

Healthy looks like: `status` shows `ui_healthy: true`, `curl
http://127.0.0.1:<port>/api/health` returns `{"app":"openhack","version":"2.1.1",...}`.

**No token.** OpenHack's dashboard has no login. It is published on host loopback
only (`-p 127.0.0.1:<port>:<port>`), never `0.0.0.0`. Do not forward that port
beyond the host. The control panel's security card shows an **Open dashboard**
button for a running tool.

## Using it

1. `gcage openhack url`, open it, connect a provider (OpenAI/Anthropic API key, or
   a custom OpenAI-compatible endpoint such as OmniRoute). Keys are saved in
   `.openhack/`, not in git.
2. Source scan: `gcage openhack add-project <dir>`, then choose
   `scratchpad/security-tools/openhack/projects/<dir>` in the dashboard folder
   picker (the container cannot see your other host paths).
3. Pentest: create an engagement for a target you are **authorized** to test. Every
   request carries `X-OpenHack-Engagement: <id>`.

## Egress and isolation (read this)

- The operator container is attached to `gcage-sec-net` (`--internal`, no NAT)
  only; its default route and DNS point at `gcage-sec-router`, whose policy is
  `scratchpad/security-tools/router/egress.yaml` (default block). Allow what you
  use: `gcage security-tool router allow api.openai.com` (and `api.anthropic.com`,
  `ghcr.io`, `registry-1.docker.io`, `auth.docker.io`,
  `production.cloudflare.docker.com`, `github.com`,
  `objects.githubusercontent.com`, `release-assets.githubusercontent.com`).
- `.devcontainer/sentinel/egress.yaml` has an `openhack` service (process comm
  `openhack`) for in-devcontainer use; the stub makes no requests.
- **Everything OpenHack starts follows the same seam.** The operator's `docker`
  and the `docker` inside OpenHack's runner image are the same wrapper
  (`scripts/security-tools/openhack/gcage-docker-shim`): a container created or run
  with no `--network` (the engine/runner container and the egress proxy) goes on
  `gcage-sec-net` with the router as DNS and default gateway (set by a short-lived
  `gcage-sec-helper:<hash>` container). The agent keeps its per-job `--internal` network
  and reaches the world only through that proxy:
  `agent -> OpenHack proxy (scope allowlist) -> gcage-sec-router (domain allowlist)`.
  The model call from the engine is routed too. It is a routing seam, not a
  boundary: the docker socket is still host-root equivalent (`SECURITY.md`).
- **The router inspects TLS**, so the runner and agent images trust the router's CA
  (baked in at build time from the live router). If the router is ever recreated
  with a new CA, run `gcage openhack build-images` again.
- **Prebuilt, patched images.** `gcage openhack build-images` unpacks OpenHack's
  engine, applies the vendored patches (`scripts/security-tools/openhack/
  engine-patches.json`: shim + CA into the runner image, CA into the agent image;
  every anchor must match exactly once or the build stops), builds the three images
  under the tags OpenHack computes itself (content hash; the tag algorithm is
  ported in the runtime and verified against the tags OpenHack built), and restarts
  the dashboard with `OPENHACK_PENTEST_ENGINE` pointing at the patched copy
  (`scratchpad/security-tools/openhack/engine-gcage/`). OpenHack then finds the
  images present and never builds. Builds run on the host daemon at install time
  (pinned, reviewed Dockerfiles; not engagement traffic) and are not routed.
- **Preflight allowlist.** `provision` and `start` seed the router with the tool's
  baseline hosts from `router_allow` in `openhack.json` (OpenAI, Anthropic, GitHub,
  Docker registries) through the router's policy API (validated and hot-reloaded,
  no router restart, so running scans keep their connections); `gcage openhack
  preflight` re-runs it. Hosts that depend on you (your target, your model
  endpoint) are added with `gcage openhack allow <host>...`. Each host is exact:
  `allow example.org` does not cover `www.example.org`. Pass `--subdomains` to
  also add `*.example.org` (which matches every subdomain and the bare host), or
  list the subdomains you are authorized to test. The command reads the active
  policy back and fails if an entry did not land. Note that image pulls and builds
  happen on the host daemon, so those registry entries matter only for anything the
  operator itself fetches.

## Update policy: vendored

`update` in `openhack.json` is `vendored`. The binary pin, the engine patches and
the images change only with a Glasscage release: upstream is picked up, the patches
and images are re-validated, and the new pin ships in the release. `gcage openhack
update` only reports pinned vs latest; `gcage upgrade` skips it. A release bump
must keep `engine-patches.json` in step (`engine_version` must equal the pin and
every anchor must still match once, otherwise `build-images` refuses), then
`gcage openhack build-images`. Tools that can safely update themselves from the
web or CLI use `"update": {"policy": "managed"}`; the runtime then verifies the
published checksum, rewrites the pin and re-provisions.

## Backup and restore

`gcage openhack backup` writes `scratchpad/security-tools/openhack/backup/openhack-home.tgz`
(mode 0600, owned by the host user) containing provider keys, scans, findings and
notes. `scripts/_secret_paths.sh` lists that `backup/` directory so
`backup-secrets.sh` carries it into `secrets/`. `restore` fills missing files
(`--force` overwrites) and restarts the dashboard.

## After a host reboot

Both containers restart (`unless-stopped`) but the dashboard process inside the
operator does not: run `gcage openhack start`.

## Removing

Set `INSTALL_OPENHACK=0` (no stub layer, no startup hook, no `gcage upgrade`
step). State and backups stay; flipping it back restores everything. Rename or
drop only by updating `TOOL_NAMES`, the Dockerfile layer, `startup.d/43-openhack.sh`,
`scripts/openhack-ctl.sh`, the `_secret_paths.sh` pair, the egress rule, the
`gcage` wrapper and this file together.

## License note

AGPL-3.0-only: the binary is used unmodified, as a separate process, with
license notices preserved inside the release archive. Nothing is vendored in this
repository.
