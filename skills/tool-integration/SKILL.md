---
name: tool-integration
description: |-
    Use when adding, wiring, or removing an optional tool in this sandbox — a headless coding CLI, a local AI gateway, a GUI desktop app, or a security launcher like Strix/Decepticon. USE FOR shipping a tool behind tools.env with its control script, egress rule and gcage surface. DO NOT USE FOR: an already-integrated tool, unrelated coding tasks, new projects.
---

# Tool integration

**WORKFLOW SKILL** INVOKES: repo files and the Glasscage CLI. FOR SINGLE OPERATIONS: use the matching use-case module.

## Steps

1. **Detect the profile.**
   - **coding CLI/agent**: binary or npm/pip tool, terminal UX, token login.
   - **AI gateway**: serves `/v1/models`, owns an API key, has a WebUI.
   - **GUI desktop app**: Electron/Qt/GTK, needs X11, has a URL protocol.
   - **security launcher**: own container, attacks a target, compose files.
2. **Confirm or ask.** State the profile and evidence. If no tool is named, two
   fit, or fixtures differ (security → operator container, GUI → desktop
   mount), ask one question with options.
3. **Research before writing.** Install method, pinned version, auth, dynamic
   port requirements, browser engine compatibility (Camoufox is Firefox/Gecko -
   never assume it replaces Chrome/Chromium), data dirs, telemetry & egress
   hosts, MCP endpoints, and license; record them in `docs/references/<tool>.md`.
4. **Apply the use case:**
   [coding CLI](references/use-case-coding-cli.md),
   [AI gateway](references/use-case-ai-gateway.md),
   [desktop GUI](references/use-case-desktop-gui.md),
   [security](references/use-case-security.md).
5. **Wire Control Panel & discovery** (never leave `Version unknown` or missing
   agent discovery): update `control-panel/backend/actions.py`,
   `control-panel/backend/versions.py` (`UI_UPDATE_TOOLS`, `RELEASES`, and
   `PROBE`), `control-panel/backend/collectors.py`, `README.md`, `llms.txt`,
   `skills/<name>/SKILL.md`, and `virtual-desktop/bin/desktop_mcp.py` when
   adding an MCP surface.
6. **Build and prove** with [the base checklist](references/base-checklist.md):
   every step, isolated sibling-container seam tests (so the user's running
   container is never restarted), full test suites, and release metadata prep.

## Troubleshooting

- `status` red after `up`: stale switch or non-idempotent hook; see
  `/shared/startup.log`.
- Login lost or backup guard red: check `scripts/_secret_paths.sh`,
  `scripts/backup-secrets.sh`, and `scripts/restore-secrets.sh`.
- `Version unknown` in Control Panel: add direct metadata file probing (or
  fast CLI probe) and an upstream source (`github`, `npm`, `pypi`, `qoder`) in
  `control-panel/backend/versions.py`.
- Egress blocked unexpectedly: verify `/proc/<pid>/comm` and
  `/shared/logs/egress-violations.log` (note `/shared/egress.yaml` is seeded
  once from `.devcontainer/sentinel/egress.yaml`).
