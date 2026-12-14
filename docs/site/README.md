# Glasscage Site (`docs/site/`)

Static, 100% offline project website for Glasscage, including self-hosted fonts, an interactive CLI simulator, and a synced Control Panel preview (`docs/site/panel-demo/`).

## Local preview

```bash
python3 -m http.server 41980 --bind 127.0.0.1 --directory docs/site
# Open http://127.0.0.1:41980/
```

## Static hosting

Serve `docs/site/` directly from GitHub Pages or any static file host. Everything is self-contained inside `docs/site/` with zero external dependencies.
