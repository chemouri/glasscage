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
3. **Research before writing.** Install method, pinned version, auth, ports,
   data dirs, egress hosts, license; record them in `docs/references/<tool>.md`.
4. **Apply the use case:**
   [coding CLI](references/use-case-coding-cli.md),
   [AI gateway](references/use-case-ai-gateway.md),
   [desktop GUI](references/use-case-desktop-gui.md),
   [security](references/use-case-security.md).
5. **Build and prove** with [the base checklist](references/base-checklist.md):
   every step, then its Verify and Remove sections.

## Troubleshooting

- `status` red after `up`: stale switch or non-idempotent hook; see
  `/shared/startup.log`.
- Login lost or egress blocked: the `_secret_paths.sh` pair;
  `/shared/logs/egress-violations.log`.
