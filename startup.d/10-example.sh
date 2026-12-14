#!/bin/bash
# Example drop-in - proves the mechanism works and shows the expected shape.
# Safe to delete. Keep your own scripts idempotent: they run on every start.
echo "hello from startup.d (running as $(whoami) in $(pwd))"
