# Security tools: operator containers and Compose host-loopback probes

The Decepticon and Strix operator containers (`gcage-sec-decepticon`,
`gcage-sec-strix`) run the launchers *inside* a container while the Compose
stacks they manage run as **sibling containers on the host daemon** (the
containers mount `/var/run/docker.sock`; there is no nested Docker daemon).
This document records the network-namespace mismatch that follows from that
pattern, what `scripts/security-runtime.py` currently does about it, and the
upstream findings filed against BitterSecurity/Decepticon.

## The mismatch

`docker-compose.yml` publishes the stack on the Docker **host's** loopback:

```yaml
ports:
  - "127.0.0.1:${NEO4J_HTTP_PORT:-7474}:7474"
  - "127.0.0.1:${LANGGRAPH_PORT:-2024}:2024"
```

The launcher resolves only the *ports* from the environment and hardcodes
the host as `127.0.0.1`:

- `cmd/legacy_credentials.go` — `rotateNeo4jPassword`:
  `http://127.0.0.1:<NEO4J_HTTP_PORT>/db/system/tx/commit`
- `internal/health/health.go` — `ProbeLangGraph`: `http://127.0.0.1:<LANGGRAPH_PORT>`
- `cmd/logs.go` — `decepticon logs langgraph` builds the same URL

On a normal host install those publishes and the launcher share one loopback
and everything works. Inside the operator container `127.0.0.1` is the
container's own loopback, so every probe fails with `connection refused`
while the stack itself is healthy. The Postgres rotation is unaffected
(it shells out to `docker exec psql`).

## Current behavior in glasscage

`Runtime._ensure_decepticon_bridge` (scripts/security-runtime.py) compensates
idempotently on every `gcage decepticon` invocation:

1. Attaches the operator container to the Compose network
   (`<project>_decepticon-net`) once it exists.
2. Runs loopback forwarders inside the container:
   `socat TCP-LISTEN:7474,bind=127.0.0.1,fork,reuseaddr TCP:neo4j:7474`
   and the same for `2024 -> langgraph:2024`.
3. A watcher retries the bridge while the tool runs, because on a fresh
   install the Compose network only appears mid-boot (after the launcher's
   own `compose up`).

This is a deployment shim. `docker exec -d` forwarders survive the gcage
process and are re-established on the next invocation after a container
restart.

## Expected `gcage decepticon doctor` output

- `config`, `auth`, `docker`, `docker_daemon`, `compose`: **ok** (seeded
  config at `<root>/.decepticon/.env`, gateway credentials from the
  environment or OmniRoute detection).
- `langgraph`: **failed (EOF)** while the full stack is not booted — the
  forwarder accepts the connection but the langgraph container is not
  running. Flips to ok once `gcage decepticon` completes `[5/5]`.
- `opscontrol`, `blue_sensor`, `blue_monitor`: optional checks; they report
  the absence of host-side endpoints, not faults.

## Upstream findings (BitterSecurity/Decepticon)

### 1. Host-side probes hardcode 127.0.0.1 — issue draft

Filed as an issue (body below; created via
`gh issue create --repo BitterSecurity/Decepticon --title "Launcher: operator-container (DinD socket) deployments cannot reach Compose host-loopback probes" --body-file <this-file>`):

> **Summary.** When the launcher runs inside an operator container that
> mounts the Docker socket and drives Compose on the host daemon (sibling
> containers), every host-side probe to `127.0.0.1` fails: Compose publishes
> the stack's ports on the Docker host's loopback, which is not the launcher
> container's network namespace.
>
> **Affected code (v2.2.2, still present on main).**
> `cmd/legacy_credentials.go` (`rotateNeo4jPassword`) hardcodes
> `http://127.0.0.1:<NEO4J_HTTP_PORT>/db/system/tx/commit`;
> `internal/health/health.go` (`ProbeLangGraph`) and `cmd/logs.go` hardcode
> `http://127.0.0.1:<LANGGRAPH_PORT>`. The ports are configurable, the host
> is not.
>
> **Symptoms.** `rotate Neo4j password: dial tcp 127.0.0.1:7474: connect:
> connection refused` (retried on every start; the Postgres rotation succeeds
> via `docker exec psql`); `decepticon doctor` reports `langgraph: failed`
> while the stack is healthy; `decepticon logs langgraph` cannot stream.
>
> **Suggested direction.** Probe-host env overrides mirroring the port
> overrides: `DECEPTICON_LANGGRAPH_HOST` and `DECEPTICON_NEO4J_HOST`, default
> `127.0.0.1` — no behavior change for normal host installs; operator
> containers join the Compose network and point the probes at the service
> DNS names (`langgraph`, `neo4j`).
>
> **Reproduction.** `docker run -d --name op -v /var/run/docker.sock:/var/run/docker.sock ubuntu:26.04 sleep infinity`,
> install the Docker CLI and Compose v2 inside, set up a Decepticon home and
> run `decepticon start`: the stack comes up on the host daemon and the
> launcher fails its own readiness/rotation probes.
>
> **Workaround currently deployed.** The launcher container is attached to
> the Compose network and loopback forwarders bridge the probes
> (`socat TCP-LISTEN:7474,bind=127.0.0.1,fork,reuseaddr TCP:neo4j:7474` and
> `:2024 -> langgraph:2024`). Functional, but a deployment shim the env
> overrides would make unnecessary.

### 2. huh v2.0.3 forms always render the light ramp

Decepticon 2.2.2 pins `charm.land/huh/v2 v2.0.3`, which never issues the
OSC 11 background request, so the `isDark` value it feeds `ThemeFunc` is
structurally false. Every themed form (onboard wizard, engagement creation,
scope suggestions, remove confirmations, update/consent prompts) renders the
light ramp on dark terminals — white input fills with low-contrast typed
values. There is no environment variable huh honors for this.

Proposed fix (task branch, not merged): `fix/huh-form-dark-detection-20261212`
— resolve the canvas synchronously before the program starts (`COLORFGBG`
first, then `lipgloss.HasDarkBackground`, dark on query failure), via a
`ui.DecepticonFormTheme()` wrapper used by all nine form call sites.
Changelog entry recorded under Unreleased per the repo's contribution
contract.

## Shipping plan

1. Upstream: open the issue above; the theme fix rides the normal
   PR → merge → release flow (per `RELEASE.md`, a merged PR does not itself
   authorize a release).
2. Glasscage: when a release ships, update `scripts/security-tools/decepticon.json`
   (`version`, `release_base`, both architecture `sha256` values), then
   `gcage decepticon dispose --confirm && gcage decepticon provision --confirm`.
   The config seed, operator defaults, and the loopback bridge re-apply
   automatically on the first invocation.
3. Until then, the pinned 2.2.2 binary keeps the light-ramp forms; the
   gcage-side suppressions (wizard, telemetry, star, update prompts) keep
   them out of the normal flow, leaving only deliberate engagement creation
   and `decepticon login` affected.
