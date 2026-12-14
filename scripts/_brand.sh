#!/usr/bin/env bash
# Internal branding loader & ASCII banner helper.
# Reads .devcontainer/brand.env (plus optional untracked .devcontainer/brand.local.env)
# so product name, primary CLI, short aliases, repo URL, and banner live in one place.

_brand_repo_root() {
  if [[ -n "${REPO_ROOT:-}" && -d "$REPO_ROOT/.devcontainer" ]]; then
    printf '%s\n' "$REPO_ROOT"
    return
  fi
  local here
  here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  printf '%s\n' "$here"
}

load_brand() {
  local root env_file line k v
  root="${1:-$(_brand_repo_root)}"
  BRAND_NAME="${BRAND_NAME:-Glasscage}"
  BRAND_CLI="${BRAND_CLI:-gcage}"
  BRAND_ALIASES="${BRAND_ALIASES:-glasscage devc}"
  BRAND_TAGLINE="${BRAND_TAGLINE:-Isolated, transparent workstation for CLI and desktop AI tools}"
  BRAND_REPO="${BRAND_REPO:-https://github.com/chemouri/glasscage}"
  BRAND_AUTHOR="${BRAND_AUTHOR:-chemouri}"
  BRAND_BANNER="${BRAND_BANNER:-1}"

  for env_file in "$root/.devcontainer/brand.env" "$root/.devcontainer/brand.local.env"; do
    [[ -f "$env_file" ]] || continue
    while IFS= read -r line || [[ -n "$line" ]]; do
      [[ -z "$line" || "$line" =~ ^[[:space:]]*# ]] && continue
      if [[ "$line" =~ ^[[:space:]]*(BRAND_[A-Z0-9_]+)[[:space:]]*=[[:space:]]*(.*)$ ]]; then
        k="${BASH_REMATCH[1]}"
        v="${BASH_REMATCH[2]}"
        v="${v%\"}" ; v="${v#\"}"
        v="${v%\'}" ; v="${v#\'}"
        printf -v "$k" '%s' "$v"
      fi
    done < "$env_file"
  done
}

# Print the primary CLI name followed by each unique alias (one per line).
brand_cli_names() {
  local seen=" " name
  for name in "${BRAND_CLI:-gcage}" ${BRAND_ALIASES:-}; do
    [[ -n "$name" ]] || continue
    if [[ "$seen" != *" $name "* ]]; then
      printf '%s\n' "$name"
      seen+="$name "
    fi
  done
}

# Format CLI + aliases for display, e.g. "glasscage / gcage".
brand_cli_label() {
  local out="" name
  while IFS= read -r name; do
    [[ -n "$name" ]] || continue
    if [[ -z "$out" ]]; then
      out="$name"
    else
      out+=" / $name"
    fi
  done < <(brand_cli_names)
  printf '%s' "$out"
}

# Printable ASCII banner. If .devcontainer/brand-banner.txt exists, prints it
# (expanding ${BRAND_NAME}, ${BRAND_CLI}, ${BRAND_ALIASES}, ${BRAND_TAGLINE}, ${BRAND_REPO});
# otherwise prints the built-in box banner.
print_brand_banner() {
  local root custom
  root="${1:-$(_brand_repo_root)}"
  load_brand "$root"
  [[ "${BRAND_BANNER:-1}" == "1" ]] || return 0
  custom="$root/.devcontainer/brand-banner.txt"
  if [[ -f "$custom" ]]; then
    python3 - "$custom" "$BRAND_NAME" "$BRAND_CLI" "$BRAND_ALIASES" "$BRAND_TAGLINE" "$BRAND_REPO" <<'PY'
import sys
p, name, cli, aliases, tag, repo = sys.argv[1:7]
txt = open(p, encoding="utf-8", errors="replace").read()
txt = (txt
       .replace("${BRAND_NAME}", name)
       .replace("${BRAND_CLI}", cli)
       .replace("${BRAND_ALIASES}", aliases)
       .replace("${BRAND_TAGLINE}", tag)
       .replace("${BRAND_REPO}", repo))
sys.stdout.write(txt if txt.endswith("\n") else txt + "\n")
PY
    return 0
  fi

  local upper label
  upper="$(printf '%s' "$BRAND_NAME" | tr '[:lower:]' '[:upper:]')"
  label="$(brand_cli_label)"
  cat <<EOF
  +-------------------------------------------------------------------+
  |  [G]  ${upper}  (${label})
  |       ${BRAND_TAGLINE}
  |       ${BRAND_REPO}
  +-------------------------------------------------------------------+
EOF
}
