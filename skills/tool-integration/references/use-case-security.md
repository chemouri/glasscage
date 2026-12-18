# Use case — security launcher

Read `docs/references/security-agents.md`, `docs/security-tools-dind-loopback-probes.md`,
`scripts/security-runtime.py`, `scripts/strix-ctl.sh` and
`scripts/decepticon-ctl.sh` before writing anything.

## Fixtures it needs (more than any other profile)

- **An operator container**, not a host binary: `gcage-sec-<tool>`, with its
  compose files and launcher under `/opt/<tool>` and a pinned release plus
  checksum.
- **A compose network bridge** created idempotently on every invocation by
  `scripts/security-runtime.py` (`_ensure_<tool>_bridge`) — never by hand.
- **Loopback/dind viability**: probes launched in the container must reach the
  host-side services they expect; the dind loopback doc records the URL shapes
  and the `_ensure_*_bridge` compensations.
- **Credentials on a volume** (`~/.<tool>`) and `_secret_paths.sh` pairs; a
  `login` flow (token, browser, device code) and a documented login note.
- **Egress policy for the probe targets** and for the tool's own API, tested
  with a denied destination from *inside* the container.
- **`profile security` opt-in**: the switch and startup hook must be able to
  leave the launcher and its containers out of the image and out of `up`.
- **A `doctor`** that prints dependency, container and gateway checks, with its
  expected output written down.

## Steps

1. Research the upstream (install vector, compose files, license and intended
   use, auth, submit/telemetry endpoints, where findings are written).
2. Dockerfile layer + pinned version/checksum; state volume; secrets pairs.
3. `scripts/<tool>-ctl.sh`:
   `ensure|start|stop|restart|status|logs|login|doctor|version|backup|restore|update`
   and the bridge call before anything that needs the network.
4. Egress rules for the tool and target; verify denial and logging.
5. If it has a UI: publish the port, surface it from `gcage <tool> url|ui`, and
   document what a healthy probe looks like.
6. Verify: fresh start, `doctor` green, one benign scan end to end, backup
   restore, switch `0` leaves no container behind; inspect probe traffic with
   `skills/sentinel-network-monitor/SKILL.md`.

## Pitfalls

- Trusting loopback inside a container: `127.0.0.1` there is the container, not
  the gateway — use the bridge name the runtime creates.
- Un-pinned offensive tooling that self-updates mid-engagement.
- Credentials baked into the image layer; findings written to a path that is
  not backed up.
- A target scope that exists only in prose — record it in the plan and the docs.
