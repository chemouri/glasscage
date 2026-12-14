# startup.d

Drop-in scripts run at every container start, after the sandbox's own services
(sentinel, multica daemon) are up. This is the place to add your own startup
commands - don't edit `.devcontainer/startup.sh`, which is maintained by the
repo and will change under you.

## Rules

- Any `*.sh` in this directory is run with `bash`, in sorted filename order -
  use a numeric prefix (`10-`, `20-`, ...) when order matters.
- Output goes to the terminal and is appended to `/shared/startup.log`.
- A non-zero exit is logged as a warning and does **not** stop the other
  scripts or block the container from starting.
- Scripts run as `vscode`, with `sudo` available.
- **Make them idempotent.** They run on every start, not just on create.

## Example

`startup.d/10-my-service.sh`:

```bash
#!/bin/bash
# Start a dev server, but only if it isn't already up.
pgrep -f "my-dev-server" >/dev/null && exit 0
nohup my-dev-server --port 3000 >/tmp/my-dev-server.log 2>&1 &
```

## When these actually run

`postStartCommand` in `devcontainer.json` invokes the orchestrator, and that
only fires when the **devcontainer CLI** starts the container - `devc up`,
`devc rebuild`, or VS Code reopening the folder. A raw `docker restart` or
`docker start` bypasses the devcontainer lifecycle entirely and will **not**
run any of this.

For "start at system boot", install the host autostart unit, which runs
`devc up` on login and therefore goes through the proper lifecycle:

```
./scripts/devc autostart install
```
