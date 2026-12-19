---
name: openhack
description: Use when asked to scan source code or pentest an authorized web app with OpenHack, open its dashboard, check or update its pinned release, or troubleshoot `gcage openhack`. Not for Strix or Decepticon.
---

# OpenHack operator

OpenHack (openhackai/OpenHack) runs in the host-side operator container
`gcage-sec-openhack`, **not** in the devcontainer (no Docker here by design).
Read `docs/references/openhack.md` before changing anything.

## From inside the devcontainer

```bash
/workspace/scripts/openhack-ctl.sh status   # pin, dashboard URL, state paths
/workspace/scripts/openhack-ctl.sh url      # http://127.0.0.1:<probed port>/ (on the host)
/workspace/scripts/openhack-ctl.sh logs
```

Everything that needs Docker (`provision`, `start`, `stop`, `doctor`, `scan`,
`backup`, `restore`, `build-images`, `preflight`, `allow`) is `gcage openhack <action>` run by the **user on the
host**. Ask them to run it; do not look for a Docker socket.

## Rules

- Only target systems the user owns or has written authorization to test; record
  scope in the plan. Never scan third-party hosts to "try it".
- The dashboard has no login and is host-loopback only. Never publish it on
  `0.0.0.0` or forward it to a LAN.
- Do not hardcode its port; read it from `status`/`url` (probed free port).
- Update policy is **vendored**: the pin in `scripts/security-tools/openhack.json`,
  the engine patches (`scripts/security-tools/openhack/engine-patches.json`) and the
  images change only with a Glasscage release. A bump must keep the patches valid
  (`engine_version` = pin, anchors match once) and be followed by
  `gcage openhack build-images`.
- Add per-engagement hosts with `gcage openhack allow <host>...`; the baseline
  hosts are seeded by `provision`/`start`/`preflight`.
- Pentest containers are routed through `gcage-sec-router` by the operator's
  `docker` wrapper; `docker build` steps are not. Allow the target host in the
  router first (`gcage security-tool router allow <host>`).
- Provider keys live in `scratchpad/security-tools/openhack/.openhack/`; never
  copy them into tracked files.
