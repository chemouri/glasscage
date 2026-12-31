# Glasstap Dev Container Feature

Installs [Glasstap](https://github.com/Correlens/glasstap) (`glasstap` / `gtap`) into any Dev Container, verifies its SHA-256 checksum (and Cosign signature when `cosign` is present), generates a **fresh unique Root CA at container start** (never bundled), and launches the L7 proxy/firewall via `postStartCommand`.

## Usage

```json
{
  "features": {
    "ghcr.io/chemouri/devcontainer-features/glasstap:1": {
      "version": "latest",
      "transparent": true,
      "ui_port": "8090"
    }
  }
}
```

## Options

| Option | Type | Default | Description |
| --- | --- | --- | --- |
| `version` | string | `"latest"` | Release tag (`latest` or e.g. `v0.6.0`) |
| `transparent` | boolean | `true` | Enable transparent TCP interception + DNS/QUIC/IPv6 bypass guards |
| `ui_port` | string | `"8090"` | Glasstap Web UI listen port |
