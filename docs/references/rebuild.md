# Safe rebuild and rollout

`gcage rebuild` (including the Control Panel's Rebuild action) now builds
before touching the running container or host port relays.

1. **Build** the candidate image with current tool switches. Download or build
   failure leaves the current container and relays untouched.
2. **Preflight** the candidate in a disposable container with no network,
   production volumes, or published ports. Freeze the resolved configuration
   and named-volume IDs; do not rebuild during cutover.
3. **Switch**: stop—but retain—the old container. Take cold tar snapshots of
   its named volumes, then release the relays and start the candidate.
4. **Readiness**: wait for enabled tool binaries, desktop/noVNC, gateway
   listeners, Glassgate, and autostarted desktop CDP endpoints. Require two
   passing samples. `GCAGE_REBUILD_TIMEOUT=180` controls the readiness budget.
5. **Commit or rollback**: remove the old container only after readiness and
   relay restoration succeed. On candidate failure, remove it, restore the
   cold named-volume snapshots, restart the old container if it was running,
   and restore relays. Failure returns a non-zero exit even when rollback
   succeeds, so the Web UI reports it rather than calling it a successful build.

## Limits and recovery

- This is **not zero downtime**. Cold snapshots and exclusive host port
  ownership require a cutover interruption. Large volumes increase it.
- Readiness proves installed binaries and local service endpoints—not provider
  authentication, inference, or every application workflow.
- Bind-mounted repositories, `/shared`, `/scratchpad`, and other host folders
  are **not rewound**. Startup can write there; only named volumes are restored.
- The old container's writable layer is retained intact for rollback. Its named
  volumes must not have concurrent writers outside this sandbox during cutover.
- Snapshot files may contain credentials: the run directory is `0700`, archives
  are `0600`, under `scratchpad/gcage/rebuild/<run>/`. They are gitignored and
  retained for diagnosis. Remove old run directories deliberately after you
  no longer need recovery; they consume disk space.
- One rebuild per workspace is allowed. The lock is advisory; do not run a
  competing Docker lifecycle command during rollout.
- SIGINT/SIGTERM trigger rollback after cutover. SIGKILL, host power loss, Docker
  daemon failure, or disk failure cannot guarantee automatic recovery. An
  incomplete rollback reports the retained container ID and snapshot directory
  for manual recovery. Do not prune those resources before investigation.
- Dockerfile/image devcontainers are supported; Compose rollouts are refused.
- The Web UI and CLI use the same rollout helper and stream the same phases.

## Ubuntu base

The guest is Ubuntu **26.04 LTS**, pinned to a reviewed multi-architecture
`devcontainers/base:ubuntu26.04` image digest. The standalone desktop uses
`ubuntu:26.04`. The build context is the repository root, with a deny-by-default
`.dockerignore` that sends only image inputs—not secrets, captures, or scratchpad.

Changing Ubuntu versions is not proof of zero vulnerabilities. Continue updating
base digests and packages, scanning the built image, and reviewing scanner results.
The host kernel is shared with Docker and is not upgraded by rebuilding the guest.
