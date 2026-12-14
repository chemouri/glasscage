# Vulnerability baseline

Accepted (known, deliberately tolerated) vulnerability findings for this
repository, checked by the security gate on every ship. Zero rows means zero
findings are accepted: a finding that is not in this table blocks the ship.

## Scan scope

The OSV lockfile scan covers the repository tree (`include: ["**"]`) **minus**
two directories, configured in [`.agents/design-system.json`](../../.agents/design-system.json):

- `scratchpad/**` — agent working directories and tool logs. The lockfiles
  that show up here are throwaway experiment scaffolding pulled in by agents
  (sample apps, stub repos, tool downloads), not anything this repository
  ships or builds. They churn constantly and their advisories are noise.
- `links/**` — bind mounts of the user's *other* repositories, shared
  deliberately. Each of those repos owns its own dependency policy and
  baseline; scanning them from here would double-report findings against
  trees this project cannot fix.

Everything this project actually ships — the sandbox image
(`.devcontainer/`), the `scripts/` tooling and the docs — stays in scope.

**Expect `exit 3` ("vacuous scan") from `security_gate.py scan` here — it is
the correct verdict, not a regression.** This repository ships no lockfiles of
its own: the sandbox is bash/Python scripts plus a container image, and the
only lockfiles the default scope ever discovered were the scratchpad
experiments excluded above. A dependency scan of nothing cannot pass, so the
gate refuses the silent pass; the real coverage for this repo is the SAST
(opengrep) and secrets (gitleaks) gates, which run on every ship regardless.
If a real lockfile ever lands in the tree (e.g. a Node-based tool), it enters
scope automatically and the scan stops being vacuous.

## Accepted findings

| ID | Package or location | Severity | Decision | Date |
| --- | --- | --- | --- | --- |

None. Keep it that way: to accept a finding, add a row with the advisory ID,
`<ecosystem>:<package>@<lockfile>`, severity, a decision with a reason, and a
review/expiry date (`YYYY-MM-DD`). Wildcards in id, ecosystem or package are
forbidden; expired rows block the ship.
