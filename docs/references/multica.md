## multica runtime registrations

Every container generation used to register a fresh pair of runtimes with the
multica backend, because the runtime name derives from the device name and
that defaults to the container hostname - a new random ID on every rebuild.
The old ones stayed listed as `offline` and accumulated.

`MULTICA_DAEMON_DEVICE_NAME` is now set to the workspace folder name, so the
daemon reuses the same records across rebuilds instead of creating new ones
(verified: the runtime IDs stay identical, only the display name changes).

`.devcontainer/multica-gc.sh` runs after the daemon starts and clears whatever
earlier rebuilds left behind. By default it only removes offline runtimes whose
device matches *this* sandbox - other machines of yours are legitimately
offline most of the time and are not its business:

```
.devcontainer/multica-gc.sh --dry-run        # show what it would remove
.devcontainer/multica-gc.sh --all-offline    # every offline runtime, any device
.devcontainer/multica-gc.sh --cascade        # also those with agents still bound
```

`--cascade` archives the agents bound to a runtime and cancels their queued
tasks, so it stays opt-in; without it such runtimes are reported and skipped.

