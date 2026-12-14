# /shared

Bind-mounted at `/shared` in the container and visible on the host, so capture
artefacts can be opened in host tools (Wireshark) while the container writes
them.

```
shared/
  egress.yaml   Egress policy and allowlist for Glassgate - edit this one
  captures/     pcaps, TLS keylog, curated per-filter pcaps
  logs/         Process output: glassgate, tcpdump, startup + pidfile
```

## There is no copy of the code here

The sentinel scripts run in place from `.devcontainer/sentinel/`, which is
mounted read-only - executing from a read-only mount is fine, and it means
there is exactly one copy of every script and no way to edit the wrong one.
`/usr/local/bin/sentinel` is a symlink to that source for the same reason, so
edits take effect immediately (restart the daemon to pick up changes:
`gcage sentinel ui restart`).

## config.yaml is yours

It's seeded from `.devcontainer/sentinel/config.yaml` the first time the
container is created and then left alone - add capture filters or retune the
guards here and they survive rebuilds. Delete it to get the defaults back.

The tracked copy in `.devcontainer/sentinel/config.yaml` is the default that
ships with the repo; changing that one only affects fresh setups.

## captures/ and logs/ are sensitive

Runtime output, recreated on every start, and git-ignored. `captures/` holds
decrypted traffic, cookies and tokens, and `captures/sslkeylog.log` decrypts
every capture it covers - treat it exactly as sensitively as `secrets/`.
