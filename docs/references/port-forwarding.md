## Port forwarding, both directions

Neither direction works out of the box, but for quite different reasons - which
is why they are two separate commands rather than one. Reaching your host *from*
the container is genuinely firewalled (ufw blocks the docker bridge). Reaching
the container *from* your host isn't blocked at all; it just has no stable
address, because Docker fixes port maps at container-create time. Work out which
one you want first:

| You want | Direction | Command | Reach it at |
| --- | --- | --- | --- |
| Your host's dev server visible to an agent in the container | host → container | `gcage host-port add 8000` | `http://host.docker.internal:8000` *(inside)* |
| A server running in the container visible in your browser | container → host | `gcage forward add 7900` | `http://localhost:7900` *(on the host)* |

Both open one named port at a time rather than a range (`host-port defaults` is
the one shortcut, and only for the usual dev-server ports), and the relays behind
both die with a host reboot. `gcage forward persist` is the exception, because it
writes config instead of starting a process.

**`localhost` means different machines on each side.** Inside the container it
is the container; on your host it is the host. Nearly every "the app is down"
report in here is actually this.

### Host → container: reaching an app running on your host

The container cannot reach your host at all by default: ufw blocks the docker
bridge, so `http://localhost:8000` on the host is invisible from inside. That
default is worth keeping.

To open exactly one port:

```
./scripts/gcage host-port defaults          # 3000 4200 5000 5173 8000 8080 8081 9000
./scripts/gcage host-port defaults --clean  # close them again
./scripts/gcage host-port add 8000          # reach it at http://host.docker.internal:8000
./scripts/gcage host-port remove 8000
./scripts/gcage host-port list
./scripts/gcage host-port clean             # remove every relay and rule it created
```

`defaults` covers the usual dev-server ports in one sudo prompt. Everything
else stays shut until asked for - each open port is a hole through the host
firewall. Agents are told which ports are open and to ask you for others
(see the `host-webapp-access` skill).

It starts a `socat` relay bound to the bridge IP only and adds a ufw rule
scoped to that one port from the bridge subnet. Your app keeps listening on
`127.0.0.1` - it never gets exposed to the LAN, which is what binding it to
`0.0.0.0` would do. Nothing survives a host reboot.

**Don't reach for `--network=host`.** Besides giving the container your whole
network stack, sentinel's iptables rules would then be rewriting traffic on
the *host*, not in a namespace.

Host traffic opened this way still goes through the transparent proxy, so it
shows up in `gcage inspect` like anything else - which is useful when the thing
you're debugging is your own app.

### Container → host: a container app in your host browser

This direction is *not* firewalled - the ufw rule above only blocks container →
host, so your host can already reach the container on the docker bridge. What
is missing is a stable address: `devcontainer.json`'s `appPort` publishes the
ports the sandbox owns (`8317+` auto-probed for CLIProxyAPI, `20128`, `58628`, `7900`, `8090`), but **Docker fixes port maps
at create time**, so publishing anything new normally costs a rebuild.

`gcage forward` does it on the running container instead:

```
./scripts/gcage forward add 7900          # http://localhost:7900 -> container:7900
./scripts/gcage forward add 3000 3001     # remap when the host port is taken
./scripts/gcage forward list              # what's live, and whether it's stale
./scripts/gcage forward remove 7900
./scripts/gcage forward clean
```

#### Worked example: a noVNC screen from the container

1. Something is listening inside the container - here the authenticated noVNC
   gateway `novnc-gate.py --port 7900`. Confirm it:

   ```
   gcage exec ss -lnt | grep 7900
   ```

2. Forward it. The relay reports whether anything answered:

   ```
   ./scripts/gcage forward add 7900
   [+] Forwarding 127.0.0.1:7900 -> 172.17.0.2:7900 (relay pid 433398)
   [+] Answering now - HTTP 200 at http://127.0.0.1:7900/
   ```

3. Open the authenticated link on the host. The desktop gateway refuses bare
   URLs, so fetch a tokenized one first:

   ```
   ./scripts/gcage display url    # http://127.0.0.1:7900/open?token=...
   ```

4. Optional - make it permanent, so no relay is needed after the next rebuild:

   ```
   ./scripts/gcage forward persist 7900
   ./scripts/gcage forward unpersist 7900
   ```

#### Making it survive a rebuild

`persist` writes the map into the `appPort` array in `devcontainer.json`:

```
"appPort": [ "127.0.0.1:8318:8317", "127.0.0.1:20128:20128",
             "127.0.0.1:58628:58627", "127.0.0.1:7900:7900" ]
```

It edits that array as text, the way `link-folder.py` edits `mounts`, because
`devcontainer.json` is JSONC and a `json.dump` round-trip would strip every
comment in the file. It applies from the **next rebuild**; until then the live
relay covers the same port, so there is nothing to do in between.

#### How it works, and two things to know

The relay is just:

```
socat TCP-LISTEN:<host-port>,bind=127.0.0.1  ->  <container-ip>:<port>
```

- **It binds `127.0.0.1`, not `0.0.0.0`** - the same choice `appPort` makes. A
  container port often has nothing in front of it (a noVNC screen with no
  password, a dev server, a debugger), and `0.0.0.0` would hand it to the whole
  LAN.
- **The container's bridge IP changes every time the container is recreated.**
  You *can* browse straight to `http://172.17.0.2:7900`, but that address dies
  with the next `gcage rebuild`. `gcage forward list` compares each relay's
  recorded target against the live IP and says so, rather than leaving you with
  a relay that listens happily and connects to nothing:

  ```
  127.0.0.1:7900 -> 172.17.0.99:7900  (relay pid ...)   [STALE: container is now 172.17.0.2 - re-add this one]
  ```

Relays die with a host reboot, same as `host-port`. `persist` is the part that
survives, because it isn't a process.

#### If a forward doesn't answer

- `gcage forward list` says `[STALE]` → the container was recreated; re-add it.
- Nothing listening in the container → `gcage exec ss -lnt | grep <port>`. The
  relay starts anyway and begins working when your app comes up.
- The app binds `127.0.0.1` *inside* the container → the relay targets the
  container's bridge IP, so a loopback-only bind is unreachable. Bind `0.0.0.0`
  inside the container; the relay keeps it off your LAN. (This is exactly why
  `kimi web` needs `--host`.)
- Host port already taken → `gcage forward add <port> <other-host-port>`.

### Browser testing (Playwright)

The image doesn't ship browsers yet. When you add Playwright, install it
inside the container (`npx playwright install --with-deps chromium`) and drive
it headless - screenshots and video work fine headless and need no X server.
Point it at `http://host.docker.internal:<port>` after `gcage host-port add`.

Two things worth knowing before you get there: Chromium needs a large
`/dev/shm` (add `--shm-size=1g` to `runArgs`, or run with
`--disable-dev-shm-usage`), and browser traffic is captured and decrypted by
sentinel like everything else, so a Playwright run doubles as a network trace
of your app.

