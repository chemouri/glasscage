---
name: host-webapp-access
description: Reach a web app running on the USER'S HOST machine from inside this devcontainer - use when asked to open, test, screenshot, curl or browse an app the user describes as running on their host/machine/laptop, or when http://localhost:PORT inside the container returns connection refused or times out. Also use before pointing Playwright or any browser at a host app.
---

Inside this container, `localhost` is the container itself. An app the user is
running on their own machine is **not** reachable at `localhost:PORT`, and by
default is not reachable at all: the host's `ufw` firewall blocks the Docker
bridge. A request to it hangs and then times out (`000`), which looks like the
app is down when it isn't.

## Decide quickly

1. Is the app running **inside this container**? Then plain `localhost:PORT`
   is correct - this skill doesn't apply. Check with
   `ss -tlnp 'sport = :PORT'`.
2. Otherwise it's on the host. Use `http://host.docker.internal:PORT`
   (equivalently `http://172.17.0.1:PORT`) - **never** `localhost`.

## Ports that are usually already open

These are opened together by `gcage host-port defaults`, so on a set-up machine
they often just work - try before asking for anything:

```
3000  4200  5000  5173  8000  8080  8081  9000
```

Nothing else is reachable. That's deliberate: each open port is a hole through
the host firewall, so the rest stay shut until the user opens one.

## Check whether the port is already open

```bash
curl -sS -m 5 -o /dev/null -w '%{http_code}\n' http://host.docker.internal:PORT/
```

- A real status code (200, 302, 404...) - you're through, carry on.
- `000` / timeout - the port isn't open yet. Continue below.

## Opening a port needs the user

The command runs **on the host** and needs `sudo`. This container has no
`docker` and no `ufw`, so **you cannot do this yourself** - don't try, and
don't work around it.

Say plainly which port you need and why, and give them the exact command to
paste. For a port outside the default set:

> Port 7777 isn't exposed to the container, so I can't reach your app. Please
> run this on your host, from the repo root:
>
> ```
> ./scripts/gcage host-port add 7777
> ```
>
> Tell me when it's done and I'll retry.

If they'd rather open the whole common set at once:
`./scripts/gcage host-port defaults`.

Then re-run the `curl` check. If it still fails, the likely cause is the app
not actually listening on `127.0.0.1:PORT` on the host - ask them to confirm
with `ss -tlnp 'sport = :PORT'`.

To close ports afterwards: `./scripts/gcage host-port remove PORT`, or
`./scripts/gcage host-port defaults --clean` / `host-port clean` to close
everything the tool opened.

## Never suggest these

- **`--network=host`** - hands the container the host's whole network stack,
  and lets this sandbox's iptables rules rewrite traffic on the *host*.
- **Rebinding the app to `0.0.0.0`** - exposes it to the whole LAN. The
  `host-port` relay deliberately keeps it on `127.0.0.1` and exposes it only
  to the Docker bridge.

## Browsers and Playwright

Point the browser at `http://host.docker.internal:PORT`, not `localhost`.

- Run headless for automated Playwright scripts, or use the virtual X11 display (`DISPLAY=:99`, `gcage display browser http://host.docker.internal:PORT`, `xdg-open`) for interactive inspection on noVNC (`http://127.0.0.1:7900/vnc.html`).
- Chromium wants a large `/dev/shm`; the container allocates `--shm-size=2g`, and Electron/Chromium wrappers pass `--disable-dev-shm-usage`.
- Browser traffic goes through `glassgate` like everything else, so a
  browser run is also a decrypted network trace - see the
  `sentinel-network-monitor` skill and `gcage inspect`.
