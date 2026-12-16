# Managed Security Tools & Glassgate Router

`gcage security-tool` manages **operator-owned Docker CLI containers** (`gcage-sec-strix`, `gcage-sec-decepticon`)
and a dedicated **Glassgate egress router** (`gcage-sec-router`) outside the general coding-agent devcontainer.

## Network Topology (Why a Separate Router Container?)

1. **No shared loopback with your main devcontainer**: Sharing `--network container:<main-devcontainer>` would
   expose unauthenticated loopback services inside the main devcontainer (VNC `:5900/:7900`, IDE CDP `:9335-9337`)
   to untrusted pentest sandboxes.
2. **Isolated `--internal` bridge (`gcage-sec-net`, `10.234.0.0/24`)**: Spawned worker containers attach strictly
   to `gcage-sec-net`, which has **no host NAT and no direct internet route**. Direct `curl` / raw IP traffic
   fails at the kernel level (`Network is unreachable`).
3. **Fail-closed Glassgate Router (`gcage-sec-router`, `10.234.0.2`)**:
   - Attached to `gcage-sec-net` (`10.234.0.2`) and outbound `bridge`.
   - Runs Glassgate v0.5.0 with `--transparent --containers --all-ports`, `nftables` `prerouting` interception,
     `dnsmasq` on `10.234.0.2:53`, and `policy drop` on raw `FORWARD`.
   - Publishes its Glassgate Web UI on host loopback **`http://127.0.0.1:8092/`** (token-gated).
   - Default policy (`scratchpad/security-tools/router/egress.yaml`) is `default_action: block` (allowlist only).
   - If `gcage-sec-router` stops, all security sandboxes immediately lose all network connectivity.

## CLI Usage

```sh
# Router control & live traffic inspection
./scripts/gcage security-tool router status
./scripts/gcage security-tool router start|stop|restart
./scripts/gcage security-tool router url              # tokenized Glassgate Web UI (127.0.0.1:8092)
./scripts/gcage security-tool router flows            # recent ALLOWED / BLOCKED flows
./scripts/gcage security-tool router allow example.com

# Provision & manage Strix / Decepticon
./scripts/gcage security-tool strix list
./scripts/gcage security-tool strix provision --confirm
./scripts/gcage security-tool strix status|version|help|start|stop
./scripts/gcage security-tool strix scan --target http://example.com -m quick -n --max-turns 5

./scripts/gcage security-tool decepticon provision --confirm
./scripts/gcage security-tool decepticon status|version|help|start|stop
```

`scan` automatically wires `OPENAI_API_BASE` / `LLM_API_KEY` to your running devcontainer's OmniRoute gateway
(`dva/swe-2-flash-medium` by default when unset) and routes spawned worker containers on `gcage-sec-net`
through `gcage-sec-router` (`10.234.0.2`).

## Control Panel Web UI

The **Services & Desktop** page in the Glasscage Control Panel displays the **Security Sandbox Router & Isolated Tools**
card with live router health, firewall status, recent flow count, one-click **Open Glassgate** (tokenized `:8092`),
and Start / Stop / Provision controls for both the router and each tool.
