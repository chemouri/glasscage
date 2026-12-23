## Egress VPN (RiseupVPN)

`gcage vpn` puts the container's traffic behind [RiseupVPN](https://riseup.net/en/vpn)
— free, no account, open source ([LEAP/bitmask-vpn](https://0xacab.org/leap/bitmask-vpn)),
and run by an activist collective on donations since 1999 rather than by a
company. It autostarts on container start and defaults to **Amsterdam**.

```
gcage vpn status        # connected? which country? what egress IP?
gcage vpn list          # the provider's countries
gcage vpn switch Paris  # move the exit (a unique prefix works: 'ams')
gcage vpn down          # drop the tunnel, back to your real IP
gcage vpn up            # and back again
gcage vpn update        # re-fetch gateway list + CA + client certificate
gcage vpn check         # can the agent CLIs still reach their APIs from here?
gcage vpn autostart off # stop it coming up on every container start
gcage vpn logs tail
```

### "Connected" but nothing loads

Worth knowing before you debug your own machine: **an individual gateway can
complete the handshake and then forward nothing.** Riseup's Amsterdam gateway
did exactly this in August 2026 — `openvpn` reported `Initialization Sequence
Completed`, `tun0` got an address, and the gateway even answered DNS on
`10.42.0.1`, while no packet reached the internet past it.

The tell is that traffic **to** the gateway works and traffic **through** it
does not:

```
gcage exec dig +short @10.42.0.1 example.com   # answers  -> tunnel is fine
gcage exec dig +short @1.1.1.1  example.com   # times out -> the gateway is not forwarding
```

`gcage vpn check` shows the same thing more briefly: `tunnel: up` with
`egress IP: unknown`.

**`gcage vpn up` now handles this itself.** A tun device with an address is not
treated as success: after connecting it checks that an external host actually
sees a new exit IP, and if not it moves to the next gateway in that location.

```
[vpn] WARN: vpn06-ams.riseup.net connected but forwards no traffic - no egress
[vpn] trying the next Amsterdam gateway: vpn13-ams.riseup.net (2/3)
[vpn] RiseupVPN connected - Amsterdam (NL) via vpn13-ams.riseup.net
[vpn] egress IP : 212.83.165.160
```

Three gateways are tried before giving up (`VPN_MAX_GATEWAY_TRIES`); a location
can have as many as nine and trying them all would take minutes. If all three
fail, switch location. The first attempt is the same gateway the old
single-shot code would have chosen, so a healthy connect costs nothing extra.

The OpenVPN log is host-readable at `scratchpad/vpn/logs/openvpn.log`, so you
can `tail` it directly without going through the container.

One line in `gcage vpn check` reads alarmingly and is fine: `default route`
still names `eth0` while the tunnel is up. `redirect-gateway` does not replace
the default route, it installs `0.0.0.0/1` and `128.0.0.0/1`, which are more
specific and win. `actual path out` on the next line is the one to read.

### Why this one

The category is nearly empty, for a structural reason: **somebody has to pay for
exit bandwidth**, and anyone giving it away free without logging, ads or resale
is a donation-funded nonprofit. The survey:

| Candidate | Free | Community-backed | Country choice | Verdict |
| --- | --- | --- | --- | --- |
| **RiseupVPN** | yes | activist collective, donations | 6 locations | **chosen** |
| CalyxVPN | yes | US 501(c)(3) | fewer exits | same LEAP API — drop-in |
| Tor (`ExitNodes {nl}`) | yes | nonprofit + volunteers | yes | best runner-up; LLM APIs block it, no `tun` |
| Lantern | yes | **US-government funded** | **none** | also makes free users exit nodes |
| VPN Gate | yes | university + volunteers | many | **logs ≥ 3 months** |
| 9 dVPNs (Nym, Mysterium, Orchid, …) | **all paid** | incentivised strangers | varies | exits run by strangers are worse, not better |
| ProtonVPN free | yes | a company | 3 countries | needs an account |
| Mullvad / IVPN | **paid** | company | yes | fails "free" |

Calyx runs the *same LEAP API*, so `VPN_PROVIDER_API` is the only thing that
changes to switch. LEAP is also self-hostable if you ever want a private exit.

### No GUI client — the API does it all

Riseup's LEAP API hands out everything needed to drive plain `openvpn`,
**anonymously, with no account**:

```
POST $API/cert                     -> client certificate + key (~5 weeks)
GET  $API/config/eip-service.json  -> gateways, locations, openvpn settings
GET  https://black.riseup.net/ca.crt
```

The `.ovpn` is generated from the provider's *own* `openvpn_configuration`
block, so a cipher change on their side doesn't leave a stale hand-written
config behind. `ensure` refreshes anything stale on every container start, and a
watchdog renews the certificate when it drops under 7 days and reconnects if the
tunnel dies. That is the "certs and configs auto-update from their server" part.

### It does not blind sentinel

Worth being explicit, because the sandbox's whole premise is full visibility:

```
app (vscode) --REDIRECT--> glassgate (root, decrypts) --default route--> tun0 --> Riseup
openvpn (root, UDP/1194) --------------------------------------------------> direct
```

The `GLASSGATE` nat chain matches `-p tcp` and `RETURN`s on `mark match 0x1337`
(Glassgate's own outbound `SO_MARK`). The tunnel is UDP, so it never enters the
TCP redirect chain, while Glassgate's own upstream connections follow the
default route into the tunnel. **The VPN changes the exit IP; every prompt and
reply is still visible in `gcage inspect`.**

### Four things that will bite you

- **One gateway failing is not the VPN failing.** See "Connected but nothing
  loads" above: switch location before you debug anything else.

- **A shared exit IP can get you blocked.** Anthropic, xAI, Moonshot and Google
  routinely rate-limit or block known VPN ranges. If Claude Code, kimi, grok or a
  gateway starts failing, the exit IP is the first suspect — `gcage vpn check`
  probes all four APIs and tells you, `gcage vpn down` is the immediate fix,
  `gcage vpn autostart off` the permanent one.
- **DNS would break without the hook.** The container resolves via
  `169.254.254.53` and your LAN router; `redirect-gateway` sends both into the
  tunnel, where the provider cannot reach your private LAN. `vpn-dns.sh` swaps
  `/etc/resolv.conf` for the gateway's pushed resolvers on connect and restores
  it on disconnect — including after a hard kill. This also stops name lookups
  reaching your router.
- **Riseup is donation-funded**, ~$60/person/year by their own estimate, run by
  volunteers for people who need it. An always-on agent sandbox is a heavier user
  than a person. [Donate](https://riseup.net/en/donate), and think about whether
  bulk LLM traffic belongs on their infrastructure.

### Kill switch (off by default)

`gcage vpn killswitch on` adds a `VPNKILL` OUTPUT chain permitting loopback,
`tun+`, the docker bridge and UDP/1194 to the gateways of the location you are
connected to, rejecting the rest — separate from Glassgate, never touching it.
The bridge stays open deliberately, or the published ports and every
`gcage forward` relay would die with the tunnel. `VPNKILL6` mirrors it on IPv6,
but only when the container has a global v6 address or a v6 default route; with
neither there is nothing to block and no chain is created.

The allowlist is the gateway openvpn is *actually* dialling (read from its own
argv) plus the other gateways of that location, because a reconnect rotates and
fails over. It is deliberately not "every profile in the state dir": that would
permit plaintext egress to countries you are not using. Each gateway rule is
scoped to OpenVPN's transport and port (`UDP/1194`), so non-tunnel traffic to
gateway IPs stays blocked.

Setting and enforcement are kept apart, which matters in two places:

- `down` drops the rules so direct egress works when you intentionally
  disconnect, while keeping the setting so the next connect re-arms it. Only
  `killswitch off` turns it off for good. `switch` re-points the chain at the
  new country's gateways *before* the old tunnel goes down and keeps the chain
  armed continuously across the move (no plaintext refresh/IP probe gap).
- the chain is armed *before* openvpn dials, not after it connects. Otherwise an
  armed switch rejects the handshake that would have lifted the block — a
  deadlock where every reconnect fails.

It is off by default for one reason: a dropped VPN then means no container
networking at all, both gateways included. Your state lives in
`/home/vscode/.riseup-vpn`, never under the invoking `$HOME` — a `sudo` run
resets `HOME` to `/root`, and an allowlist built from a directory with no
profiles in it blocks the tunnel along with everything else.

### Requirements

A `tun` device, which Docker does not expose by default —
`"--device=/dev/net/tun"` in `runArgs`. `NET_ADMIN`/`NET_RAW` were already
granted. Like every device mapping it is fixed at container-create time, so **it
applies from the next rebuild onward**; before that `vpn-ctl.sh` detects the
absence, explains it, and exits 0 without touching anything.

