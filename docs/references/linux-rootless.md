# Linux Rootless Docker & Podman Compatibility Notes

Glasscage targets standard rootful **Docker Engine** on Linux (or Docker Desktop
/ OrbStack on macOS and WSL2). You can run Glasscage on **rootless Docker** or
**Podman**, but user-namespace UID/GID remapping, kernel capability scoping, and
socket paths introduce predictable caveats covered here.

## Quick Comparison

| Runtime | Support Level | Key Caveats |
| --- | --- | --- |
| **Docker Engine (rootful)** | Primary / Full | Recommended on Linux; full `NET_ADMIN`/`NET_RAW`, `iptables`, `/dev/net/tun`, and `ufw` host bridge support |
| **Rootless Docker** | Best-effort | Needs `DOCKER_HOST` (`$XDG_RUNTIME_DIR/docker.sock`), UID mapping on bind mounts, and slirp4netns/pasta networking awareness |
| **Podman (`podman.sock`)** | Experimental / Limited | `@devcontainers/cli` expects Docker-compatible CLI/socket; `userns=keep-id` differs from Docker; `--device=/dev/net/tun` and `iptables` rules need rootless `netavark`/`aardvark` or slirp4netns checks |

---

## 1. Socket Detection (`XDG_RUNTIME_DIR/docker.sock` & `DOCKER_HOST`)

`gcage`, `scripts/doctor.py`, and `@devcontainers/cli` invoke `docker` directly.
When running rootless Docker, the daemon listens on your per-user runtime socket
rather than `/var/run/docker.sock`:

```bash
export DOCKER_HOST="unix://${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/docker.sock"
docker info
gcage doctor
```

Or select the rootless Docker CLI context once:

```bash
docker context ls
docker context use rootless
```

If `gcage doctor` reports `Docker CLI found, daemon unreachable`, check `systemctl --user status docker` and verify `DOCKER_HOST` or `docker context show` in the same shell.

For **Podman**, `@devcontainers/cli` shells out to `docker` by default. You can point `docker` to Podman's compatibility socket (`systemctl --user enable --now podman.socket`) with:

```bash
export DOCKER_HOST="unix://${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/podman/podman.sock"
```

---

## 2. `NET_ADMIN`, `NET_RAW`, and `iptables` / `nftables` Inside User Namespaces

`.devcontainer/devcontainer.json` requests:

- `--cap-add=NET_ADMIN`
- `--cap-add=NET_RAW`
- `--device=/dev/net/tun`

### What works in rootless user namespaces

Inside a rootless container, the Linux kernel grants `CAP_NET_ADMIN` and
`CAP_NET_RAW` **scoped to the container's own network namespace** (it does not
grant network admin privileges in the host network namespace). Modern Linux
kernels (5.11+ with `nf_tables` / `iptables-nft`) allow Glasstap
(`.devcontainer/sentinel/sentinel.sh`) to manage its in-container `GLASSTAP` /
`GLASSTAP_DNS` / `GLASSTAP_UI` chains inside that namespace.

### Known caveats

1. **Legacy `iptables` (`iptables-legacy`) vs `iptables-nft`**: On older host
   kernels or distros where `xtables` legacy modules are unavailable inside an
   unprivileged user namespace, `iptables` calls inside the container may fail
   with `Permission denied` or `can't initialize iptables table 'nat'`. Ensure
   `ip_tables` / `nf_tables` kernel modules are loaded on the host and prefer a
   kernel >= 5.11.
2. **RiseupVPN (`--device=/dev/net/tun`)**: Rootless Docker/Podman containers
   often cannot open `/dev/net/tun` unless the user has read/write access on the
   host `/dev/net/tun` and the runtime permits passing the device node. When
   `/dev/net/tun` is absent inside the container, `scripts/vpn-ctl.sh` detects
   it and stays cleanly inactive without breaking container startup.
3. **`gcage host-port` vs rootless networking**: `scripts/host-port.sh`
   assumes the standard rootful `docker0` bridge (`172.17.0.1` / `172.17.0.0/16`)
   and `sudo ufw`. Rootless Docker (`slirp4netns` / `rootlesskit`) and Podman
   (`pasta` / `slirp4netns`) do not route through `docker0` the same way, so
   `host-port.sh` bridge relays may require setting `DEVC_BRIDGE_IP` /
   `DEVC_BRIDGE_NET` or using rootful Docker Engine when host-app bridging is
   needed.

---

## 3. UID/GID Mapping on Bind-Mounted `/links`, `/shared`, and `/scratchpad`

Rootless Docker and Podman remap UIDs via `/etc/subuid` and `/etc/subgid`:

- **Root inside the container (`uid=0`)** maps to your **host user UID** (e.g. `1000`).
- **Non-root container user (`vscode`, `uid=1000`)** maps to a **subordinate UID**
  (e.g. `101000`) on the host.

This has two practical consequences for Glasscage bind mounts:

1. **Host-created files on `/scratchpad` and `/shared`**: Files owned by your
   host UID appear owned by `root` (`0`) inside a rootless container, so `vscode`
   (`uid=1000` inside) may hit `Permission denied` writing to `/scratchpad/*` or
   `/shared/*` unless permissions allow it or the runtime preserves UID `1000`.
2. **Read-write `/links/<name>` repos (`gcage link add ... --rw`)**: New files
   written by `vscode` inside `/links/<name>` will appear owned by your mapped
   subuid (e.g. `101000`) on the host. Keep linked repositories read-only (the
   default) whenever possible, and keep `gcage link list` under `/links` for
   inspection.

On **Podman**, `--userns=keep-id` maps your host UID directly to UID `1000`
inside the container if configured, whereas rootless **Docker** does not expose
an equivalent per-container flag without daemon-wide `userns-remap` configuration.

---

## 4. Podman-Specific Caveats

- **DevContainer CLI compatibility**: `@devcontainers/cli` relies on Docker CLI
  flags (`--mount`, `--cap-add`, `--add-host=host.docker.internal:host-gateway`).
  Set `DOCKER_HOST` to Podman's socket or pass `--docker-path podman` when
  testing directly with `devcontainer`.
- **`host.docker.internal:host-gateway`**: Older Podman builds handle
  `host-gateway` differently from Docker Engine; Podman 4.7+ supports
  `host.containers.internal` / `host-gateway` resolution, while `slirp4netns`
  vs `pasta` networking affects loopback reachability.
- **Security profile sidecar (`gcage-sec-router`)**: `scripts/security-runtime.py`
  creates isolated Docker networks (`--internal`), mounts `/var/run/docker.sock`
  for `strix`/`decepticon`/`openhack`, and expects standard Docker Engine bridge
  semantics. Use rootful Docker Engine (or a dedicated Linux VM) when running
  `gcage profile security`.

---

## 5. Verification Checklist

```bash
# 1. Confirm socket and daemon reachability
echo "DOCKER_HOST=${DOCKER_HOST:-<default>}"
docker info --format '{{.SecurityOptions}}'

# 2. Run Glasscage host diagnostics
gcage doctor

# 3. Check container and Glasstap status after startup
gcage status --json
gcage sentinel status
```
