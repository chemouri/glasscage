# Security tool release-source study

This is a **source review, not a successful provisioning or assessment run**.
Reviewed public release sources on 2026-12-12. No credentials, model calls, scans,
Docker socket mounts or worker containers were provisioned.

## Evidence versions

| Tool | Release | Source commit |
|---|---|---|
| Strix | v1.8.1 | `0ac7e0ee646a00a29edbd771ef265141e39dc207` |
| Decepticon | v2.2.2 | `d839e0ab97f554c7b8ad0b16173def499bd24d5f` |

Sources: `https://github.com/usestrix/strix/tree/v1.8.1` and
`https://github.com/BitterSecurity/Decepticon/tree/v2.2.2`.
Current development branches were inspected separately, then the release tags
were checked out for these findings. Development-only behavior is not assumed
available in release images. Image digests have not yet been selected/verified.

## Strix: Docker-controlled worker creation

Evidence in `strix/runtime/docker_connection.py`:
- `resolve_docker_endpoint()` selects `DOCKER_HOST`, Docker context, or default socket.
- `connect_docker()` creates a Docker SDK client. TLS options are supported.

Evidence in `strix/runtime/backends.py` and `docker_client.py`:
- `StrixDockerSandboxClient` creates and deletes workers through Docker API.
- Missing images are pulled dynamically; source pin does not imply image pin.
- `STRIX_DOCKER_SANDBOX_NETWORK` selects a network and removes published ports.
- Workers receive `NET_ADMIN` and `NET_RAW` automatically.
- `host.docker.internal` is mapped to host-gateway automatically.
- Manifest requirements can enable `/dev/fuse`, `SYS_ADMIN` and
  `apparmor:unconfined`. Local-source configuration can add bind mounts.
- `STRIX_DOCKER_SANDBOX_DEVICES` can forward host devices.
- CPU, memory and PID caps are optional; unset means unbounded.
- Container logs are rotated by default and run labels can be applied.

**Conclusion:** stock Strix cannot be treated as a socket-free external-worker
client just by selecting a custom network. A controller with unrestricted Docker
API can create an escape worker. A generic Docker socket proxy that permits
container creation is not a sufficient authorization boundary.

**Recommended first deployment:** dedicated disposable VM with its own Docker
runtime, approved image digests and a Glassgate-controlled egress boundary outside
worker control. No host workstation socket or general Glasscage credentials.
An eventual sibling-worker implementation needs a typed broker/adapter enforcing
image, mount, capability, network and resource policy on every create operation.
Raw `NET_ADMIN` workers must not be the authority controlling their own egress.

## Decepticon: HTTP worker transport, unsafe stock Compose for our boundary

Evidence in `packages/decepticon/decepticon/backends/factory.py`:
- The former Docker-exec transport is removed from the agent backend.
- Per-run `sandbox_url`/`sandbox_token` or `SANDBOX_URL`/`SANDBOX_TOKEN` select
  an HTTP worker; trusted OpenShell resolver support also exists.
- OpenShell admission must come from trusted host state, not agent configuration.
- `http_sandbox.py` sends a bearer token when configured; token use is optional.

Evidence in release `docker-compose.yml`:
- Sandbox worker is reached on HTTP port 9999.
- Worker has `NET_ADMIN`, `NET_RAW` and additional capabilities; memory limit 4G,
  PID limit 4096. Mutable root filesystem and engagement-scoped binds are used.
- `host.docker.internal:host-gateway` is present.
- `sandbox-net` and `decepticon-net` are ordinary bridge networks, not internal.
- CLI service mounts `/var/run/docker.sock` and operator home/workspace paths.
- Model relay and agent/control services use separate infrastructure and worker
  networks. All external paths need coverage, not just sandbox traffic.

**Conclusion:** the HTTP transport provides a plausible operator-provisioned
worker seam, but the stock Compose deployment is not acceptable as-is. Separate
operator orchestration from agent access, omit the socket-bearing CLI service,
require worker authentication, remove host-gateway access and route all workload
external traffic through Glassgate. An externally reachable HTTP worker is an
execution authority; URL/token selection must be restricted to the admitted run.
The released worker's `NET_ADMIN` still favors a dedicated VM first.

Current development branch changes (such as different OpenShell defaults and
capability reductions) must be re-reviewed after release; they are not used as
justification for v2.2.2 readiness.

## Glassgate coverage requirements

A pinned maintainer-provisioned Glassgate engine is required. Do not fetch an
unreviewed release automatically and do not fall back to the old engine.

- VM/host-controlled firewall/network boundary, independent of worker privilege.
- No alternate outbound network attached to a workload or control/model plane.
- Explicit target/provider allowlists; dedicated run/worker attribution.
- DNS, QUIC, IPv6, direct IP, alternate ports and private/control-plane destinations
  tested for escape. Stopping Glassgate must leave workers blocked, not direct.
- CA trust and protocol inspection explicitly tested. Raw TCP and pinned TLS can
  be uninspectable; record or deny by policy, never imply decrypted coverage.
- Docker registry pulls occur in the runtime/operator plane, not worker plane;
  pin and log them, with separate monitoring where needed.
- Glassgate is an L7 policy/monitoring layer, not a replacement for hypervisor,
  Docker API authorization, filesystem or kernel isolation.

## Next bounded implementation

1. Add a dedicated VM/operator launcher specification, resource budgets and
   approved image digests. Decide how the UI reaches the operator without
   exposing Docker or Glassgate admin credentials to coding agents.
2. Build a no-model network harness first, with a local owned echo/test target,
   synthetic canaries and router-failure tests. Prove no unmonitored routes.
3. Provision one tool at a time inside that environment. Version/help checks,
   worker health, token isolation, cancellation and teardown before scans.
4. Run an assessment only after target authorization, model provider and spend
   ceiling are explicitly agreed. Keep security profile status unverified until
   this acceptance suite passes.

`check-security-worker.py` is an offline admission aid for proposed Docker inspect
objects, not a firewall or complete sandbox. It rejects dangerous default shapes
and helps guard launcher regressions; it does not prove runtime routing or isolation.
