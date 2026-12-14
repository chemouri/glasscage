# Security runtime wiring checks (2026-12-12)

No scanner assessment or paid multi-agent run was started. Current devcontainer
`b6ecf0fffaf8` remained running; the two offline security VMs were not networked.

## Devin model API: verified

- Direct authenticated Devin CLI with `swe-2-flash-medium` returned `WIRING_OK`.
- Existing OmniRoute rejected that model with `unknown_devin_model` because its
  compiled catalog discovery no longer matched the newer webpack export shape.
- `omniroute-devin-catalog.py` supports the named export and reviewed anonymous
  module shape, parses balanced arrays, accepts JSON model data only, preserves
  file modes and atomically replaces catalog content. Validation is not disabled.
- Catalog sync discovered four chunks and 1,274 live account models.
- A separate gateway process, using a SQLite backup and isolated state on port
  20138, returned `WIRING_OK` for `dva/swe-2-flash-medium` (27 prompt + 3 output
  tokens reported). The existing gateway was not restarted.
- In-memory catalogs in the existing gateway remain unchanged until its restart.

## Full Glassgate daemon: policy verified, network boundary NOT accepted

A disposable internal Docker network, local HTTP echo target and bundled pinned
Glassgate v0.2.1 full daemon were used. The lightweight policy-disabled `router`
mode was not used. Explicit configuration set `proxy_bind: 0.0.0.0` and disabled
TLS-error passthrough. Global policy used enforce mode, default block, allowed
host `target` only.

Observed from a separate client:
- Allowed request through proxy: HTTP 200.
- Forbidden domain through proxy: HTTP 403.
- Gateway stopped: proxied request failed (HTTP 000 / connection failure).
- Direct same-network request to target: HTTP 200 — **boundary failure**.

The gateway and target containers/network were removed. This topology must not
be used for scanners. Required correction: separate worker and target networks,
external gateway-only routing and host/VM-controlled deny rules; verify direct
IP/DNS/UDP/IPv6 and router-stop behavior before attaching security VMs.

A stale persisted `daemon.pid` referring to PID 1 also prevented a newly created
gateway container from starting until the isolated test pidfile was removed.
A production launcher needs explicit owned-state recovery; never delete another
running instance's state.

## Still blocked

Guest Docker workers, Decepticon Compose services, secure model relay exposure,
gateway-only VM routing, target isolation, end-to-end scans and UI runtime controls.
The operator must not mark these tools scan-ready based on version/help or the
successful model connectivity request. Use an owned local vulnerable application,
not an arbitrary public site lacking explicit testing authorization.
