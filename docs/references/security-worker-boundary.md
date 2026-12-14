# Security worker boundary: Strix and Decepticon (planning)

Status: **not provisioned or functionally validated**. CLI installation does not
prove that worker creation or scanning is safe. No host Docker socket or DinD
will be added to the general Glasscage devcontainer.

## Release-source findings

See [security tool release-source study](security-tool-study.md) for Strix v1.8.1
and Decepticon v2.2.2, exact source commits, API/Compose evidence, and deployment
recommendation. Dedicated disposable VM first; sibling-worker admission requires
an adapter and live Glassgate fail-closed tests. Neither is provisioned yet.

## Managed isolated runtime

Strix now has an operator-owned offline VM plugin: see
[security-tool plugins](security-tool-plugins.md). This is separate from installing
its CLI in the general sandbox. Provision, status, start/stop, version/help and
dispose are available; scans remain blocked pending the external Glassgate
network boundary and guest worker-runtime tests.

## Required study before implementation

For each pinned vendor release, inspect the actual worker/Compose definitions
and record: required Docker API operations, images and digests, bind mounts,
capabilities, network modes, published ports, nested container requirements,
secret propagation, update behavior, cancellation and resource cleanup.

Determine whether the tool can operate with externally provisioned workers.
If it requires unrestricted Docker API control, do not pretend a generic socket
proxy is a sufficient boundary. Either adapt its worker interface, or run the
entire tool in a dedicated disposable VM with its own runtime.

## Proposed boundary (subject to vendor compatibility)

- A **host-side maintainer/operator launcher**, outside the coding-agent sandbox,
  owns provisioning, approved image pulls and lifecycle. Never hand Docker API
  credentials or `/var/run/docker.sock` to the general devcontainer.
- Workers are disposable siblings on a **dedicated internal network per run**,
  or within a disposable VM when stronger isolation is required. No host network,
  privileged containers, Docker socket, broad host binds, or unrelated targets.
- A dedicated pinned **Glassgate** router is the only outbound route. Agent,
  model relay and worker traffic must all pass through it; monitoring only the
  main devcontainer would miss sibling traffic. No implicit Docker default bridge
  path, direct DNS, QUIC, IPv6 or alternative route around the router.
- Worker CA trust is provisioned deliberately. Cert pinning/uninspectable
  protocols require explicit policy: never silently bypass inspection. A flow
  can be recorded without decrypted content; label that limitation honestly.
- Host-side image pulls are separate traffic: use approved digest-pinned images,
  record pulls and apply host-side monitoring if required. Worker routing cannot
  retroactively inspect Docker daemon registry traffic.
- Auth/model secrets stay scoped to the agent or relay, not every worker. Each
  run has bounded CPU, memory, PIDs, disk, lifetime and model spend.
- Results leave through an operator-owned export directory, not arbitrary host
  writes. Logs/captures can contain credentials and target data: restrict access,
  redact reports and define retention. No real secrets in canary fixtures.

## Mandatory acceptance tests

1. Allowed local test-target/model requests succeed and appear in Glassgate.
2. Forbidden domains and synthetic request/response canaries are blocked, with
   attribution linking flow, worker and run. Never use real stolen credentials.
3. Direct IP, custom DNS, alternate ports, QUIC, IPv6 and cross-run network access
   cannot escape the boundary. Inspect container routes and firewall behavior.
4. Stop/kill Glassgate: outbound worker traffic fails closed. Stopping workers
   cancels work; cancellation removes only owned resources.
5. Agent prompts cannot request host mounts, privileged mode, socket access,
   arbitrary images, network reconfiguration or unapproved targets.
6. Missing model credentials fail clearly without paid calls. Paid testing needs
   explicit provider/budget approval. Scan only an owned disposable local target.
7. Rebuild/restart/update cannot silently attach workers to an unmonitored network.
8. Provisioning, health, cancellation and teardown have automated regression tests.

## Maintenance gates

Maintain an approved image digest list and tested vendor version matrix. Recheck
worker definitions on every upgrade. Label installations **not ready for scans**
until runtime-boundary checks pass. Separate operator provisioning actions from
agent scan actions in CLI/UI; never equate installed binaries with ready workers.

## Decisions still needed

- Rootless sibling workers versus dedicated VM (recommend VM if tool demands
  unrestricted Docker control or workload isolation exceeds network containment).
- Compatible external-worker interfaces for each tool; otherwise adaptation scope.
- Local test target, model provider and spending limit for end-to-end validation.
- Capture retention and whether blocked/uninspectable protocols should abort runs.
