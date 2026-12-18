# Contributing to Glasscage

Thanks for helping improve Glasscage! The repository is built around clean modular seams so new agents, gateways, desktop apps, and egress policies can be added without modifying unrelated components.

## Repository Seams

| What you want to add | Files to touch | Reference |
| --- | --- | --- |
| **New CLI agent or gateway** | `.devcontainer/Dockerfile` (gated behind `ARG INSTALL_<TOOL>=1`), `.devcontainer/tools.env`, `scripts/_tools.sh`, `scripts/<tool>-ctl.sh`, `startup.d/<nn>-<tool>.sh`, `scripts/_secret_paths.sh`, `scripts/link-folder.py` (`CORE_MOUNTS`), `.devcontainer/sentinel/egress.yaml` | `scripts/cliproxy-ctl.sh`, `scripts/kimi-ctl.sh` |
| **New desktop GUI / IDE app** | `.devcontainer/Dockerfile` (unpack into `/opt/<app>`), `scripts/desktop-apps/<app>.conf`, `.devcontainer/tools.env`, `.devcontainer/devcontainer.json` + `CORE_MOUNTS`, `.devcontainer/sentinel/egress.yaml` | `skills/tool-integration/references/use-case-desktop-gui.md`, `scripts/desktop-apps/openwork.conf` |
| **New Openbox menu launcher** | `scripts/desktop-apps/openbox-menu.d/<name>.xml` (zero rebuild) | `skills/tool-integration/references/use-case-desktop-gui.md` |
| **New egress policy rule** | `.devcontainer/sentinel/egress.yaml` | `docs/egress-whitelist-architecture.md` |
| **New agent skill** | `skills/<skill-name>/SKILL.md` | `skills/sentinel-network-monitor/SKILL.md` |

## Hard Rules for PRs

1. **Never expose ports on `0.0.0.0`**: All host-facing ports must bind `127.0.0.1`.
2. **Keep every optional tool toggleable**: Gate Dockerfile install layers behind `ARG INSTALL_<TOOL>=1` and honor `tool_skip_if_disabled <tool>` in `startup.d/` hooks.
3. **Never commit personal paths or secrets**: Keep personal repo links in gitignored `links/`, local tool overrides in `.devcontainer/tools.local.env`, and credentials in `secrets/`.
4. **Fail-closed egress**: Every newly integrated agent or gateway should include a scoped process rule in `.devcontainer/sentinel/egress.yaml`.
5. **Keep Control Panel & landing site 100% offline**: Zero external CDN scripts, stylesheets, fonts, or telemetry.

## Running Checks Locally

```bash
# Shell syntax checks
bash -n scripts/gcage scripts/*.sh .devcontainer/startup.sh .devcontainer/sentinel/sentinel.sh startup.d/*.sh

# Python compile & Control Panel unit tests
python3 -m py_compile .devcontainer/post_install.py scripts/link-folder.py scripts/traffic-stats.py control-panel/devc_panel.py control-panel/backend/*.py
python3 -m unittest control-panel/tests/test_backend.py

# Repository hygiene check
python3 scripts/check-repo-hygiene.py
```

## Pull Request Process

1. Fork the repository and create a feature branch (`git checkout -b feat/my-change`).
2. Keep commits focused and update relevant docs (`README.md`, `docs/references/`, `CHANGELOG.md`).
3. Run the local checks above and ensure CI passes.
4. Open a pull request describing the motivation, threat-model impact (if any), and verification steps.
