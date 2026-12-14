#!/bin/bash
# Shared helper, sourced by backup-secrets.sh / restore-secrets.sh - not meant
# to be run directly. Locates the running devcontainer for a given workspace
# path: VS Code's Dev Containers extension labels containers with the
# workspace path; fall back to the image name prefix (vsc-<folder>-...) used
# when a container was built from this devcontainer.json but isn't labeled
# (e.g. started via the devcontainer CLI).
find_container() {
  local repo_root="$1"
  local by_label
  by_label="$(docker ps -q --filter "label=devcontainer.local_folder=$repo_root")"
  if [ -n "$by_label" ]; then
    echo "$by_label" | head -1
    return
  fi
  docker ps --format '{{.ID}} {{.Image}}' \
    | awk -v prefix="vsc-$(basename "$repo_root")-" '$2 ~ "^"prefix {print $1; exit}'
}
