## Summary

- Brief summary of what changed and why.

## Checklist

- [ ] Shell scripts pass `bash -n`.
- [ ] Python modules compile and `python3 -m unittest control-panel/tests/test_backend.py` passes.
- [ ] `python3 scripts/check-repo-hygiene.py` passes.
- [ ] Any new host-exposed port binds strictly to `127.0.0.1`.
- [ ] Any new optional tool is gated behind `.devcontainer/tools.env` and has an egress rule in `.devcontainer/sentinel/egress.yaml`.
- [ ] No secrets, personal mount paths, or external CDN references were added.
