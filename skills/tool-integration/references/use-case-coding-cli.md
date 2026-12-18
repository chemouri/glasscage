# Use case — coding CLI / agent

Canonical: `scripts/kimi-ctl.sh`, `scripts/grok-ctl.sh`,
`docs/references/kimi-and-grok.md`. Base checklist applies unchanged.

## Fixtures it needs

- A named volume for credentials (`~/.<tool>`) plus `_secret_paths.sh` pairs.
- `/scratchpad/<tool>` as the host working directory, `/shared/logs/<tool>.log`.
- A login note in `status`, the help block and the docs — device code, browser
  sign-in or token paste, whichever the upstream supports.
- A published port only when the CLI serves a web UI (Kimi `58628`), and the
  host URL printed from `gcage <tool> url`.

## Steps

1. Research: package manager, pinned version, auth flow, data dirs, quota API.
2. `INSTALL_<NAME>` layer in the Dockerfile; binary on `PATH`.
3. `scripts/<tool>-ctl.sh` with
   `start|stop|restart|status|logs|backup|restore|update|version|home`.
4. Quota/limit sync as a pidfile loop (`sync_running` / `start_sync` /
   `cmd_sync_loop`), re-armed by `start`, never a cron entry.
5. Add it to `devc upgrade`; pin when a release breaks the CLI.
6. Verify with the base checklist's final section.

## Pitfalls

- Logging the token into `/shared/logs`; the login note must name the file, not
  the secret.
- A sync loop that spawns twice — guard on the pidfile.
- Assuming `--version` is safe for every CLI.
