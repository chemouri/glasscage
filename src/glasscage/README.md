# Glasscage Agent Workstation Template

Applies a disposable Glasscage devcontainer configuration to any repository, complete with the signed [Glasstap](https://github.com/Correlens/glasstap) L7 egress firewall feature, loopback-only port bindings (`127.0.0.1`), default `git push` blocking (`nopush://`), and optional TigerVNC/noVNC desktop tooling.

## Usage

```bash
devcontainer templates apply -t ghcr.io/chemouri/devcontainer-templates/glasscage \
  -a '{"desktop": true, "firewallProfile": "enforce", "agents": "claude"}'
```

## Options

| Option | Type | Default | Description |
| --- | --- | --- | --- |
| `desktop` | boolean | `true` | Install TigerVNC + noVNC + Openbox desktop packages |
| `firewallProfile` | string | `"enforce"` | Glasstap policy mode (`enforce`, `audit`, `strict`) |
| `agents` | string | `"claude"` | Agent preset label (`claude`, `claude,codex`, `minimal`) |
