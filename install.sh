#!/usr/bin/env bash
# Glasscage installer for macOS and Linux.
# Clones or updates the repository, checks prerequisites, and links the CLI + shell completions.
set -euo pipefail

DEFAULT_REPO="https://github.com/chemouri/glasscage.git"
DEFAULT_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/glasscage"
DEFAULT_REF="latest"

REPO_URL="${GLASSCAGE_REPO:-$DEFAULT_REPO}"
TARGET_DIR="${GLASSCAGE_DIR:-$DEFAULT_DIR}"
REF="${GLASSCAGE_REF:-$DEFAULT_REF}"
NO_DEPS=0
FORCE=0

usage() {
  cat <<'EOF'
Glasscage installer (macOS & Linux)

Usage:
  curl -fsSL https://raw.githubusercontent.com/chemouri/glasscage/main/install.sh | bash
  ./install.sh [options]

Options:
  --dir <path>    Install directory (default: ~/.local/share/glasscage)
  --ref <ref>     Git tag or branch to install (default: latest release; pass 'main' for edge)
  --repo <url>    Git repository URL
  --no-deps       Skip automatic @devcontainers/cli installation
  --force         Allow updating an existing checkout with local changes/commits
  -h, --help      Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dir)
      [[ $# -ge 2 ]] || { echo "Missing value for --dir" >&2; exit 2; }
      TARGET_DIR="$2"; shift 2 ;;
    --ref)
      [[ $# -ge 2 ]] || { echo "Missing value for --ref" >&2; exit 2; }
      REF="$2"; shift 2 ;;
    --repo)
      [[ $# -ge 2 ]] || { echo "Missing value for --repo" >&2; exit 2; }
      REPO_URL="$2"; shift 2 ;;
    --no-deps)
      NO_DEPS=1; shift ;;
    --force)
      FORCE=1; shift ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2 ;;
  esac
done

info()  { printf '[install] %s\n' "$*"; }
warn()  { printf '[install] warning: %s\n' "$*" >&2; }
error() { printf '[install] error: %s\n' "$*" >&2; }

have() { command -v "$1" >/dev/null 2>&1; }

pkg_hint() {
  local pkg="$1"
  case "$(uname -s)" in
    Darwin)
      printf 'brew install %s' "$pkg" ;;
    Linux)
      if have apt-get; then
        printf 'sudo apt-get update && sudo apt-get install -y %s' "$pkg"
      elif have dnf; then
        printf 'sudo dnf install -y %s' "$pkg"
      elif have pacman; then
        printf 'sudo pacman -S --needed %s' "$pkg"
      else
        printf 'install %s using your system package manager' "$pkg"
      fi ;;
    *)
      printf 'install %s' "$pkg" ;;
  esac
}

if ! have git; then
  error "git is required to install Glasscage."
  printf '  Install git first (%s) and re-run.\n' "$(pkg_hint git)" >&2
  exit 1
fi

resolve_ref() {
  local requested="$1"
  if [[ -z "$requested" || "$requested" == "latest" ]]; then
    local latest_tag=""
    latest_tag="$(
      git ls-remote --tags --refs --sort=-v:refname "$REPO_URL" 'v[0-9]*.[0-9]*.[0-9]*' 2>/dev/null \
        | awk '{print $2}' \
        | sed 's|^refs/tags/||' \
        | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' \
        | head -n 1 || true
    )"
    if [[ -n "$latest_tag" ]]; then
      printf '%s\n' "$latest_tag"
    else
      warn "No stable release tag found in $REPO_URL; falling back to 'main'."
      printf 'main\n'
    fi
  else
    printf '%s\n' "$requested"
  fi
}

RESOLVED_REF="$(resolve_ref "$REF")"
IS_SHA=0
if [[ "$RESOLVED_REF" =~ ^[0-9a-fA-F]{7,40}$ ]]; then
  IS_SHA=1
fi
IS_TAG=0
if [[ "$IS_SHA" == "0" && -n "$(git ls-remote --tags --refs "$REPO_URL" "refs/tags/$RESOLVED_REF" 2>/dev/null || true)" ]]; then
  IS_TAG=1
fi

check_checkout_safe_to_update() {
  local dir="$1" ref="$2" fetch_sha="$3" is_sha="$4" is_tag="$5" old_origin="${6:-}"
  local is_shallow cur_branch head_sha branch_sha ahead upstream_ref up_sha tags_at_head remote_match

  is_shallow="$(git -C "$dir" rev-parse --is-shallow-repository 2>/dev/null || echo false)"
  cur_branch="$(git -C "$dir" symbolic-ref --short -q HEAD 2>/dev/null || true)"
  head_sha="$(git -C "$dir" rev-parse --verify -q HEAD 2>/dev/null || true)"

  if [[ "$is_sha" == "0" && "$is_tag" == "0" ]]; then
    if git -C "$dir" show-ref --verify --quiet "refs/heads/$ref"; then
      branch_sha="$(git -C "$dir" rev-parse "refs/heads/$ref")"
      if [[ "$branch_sha" != "$fetch_sha" ]] && ! git -C "$dir" merge-base --is-ancestor "$branch_sha" "$fetch_sha" 2>/dev/null; then
        if [[ "$is_shallow" != "true" || "$branch_sha" != "$old_origin" ]]; then
          ahead="$(git -C "$dir" rev-list --count "$fetch_sha..refs/heads/$ref" 2>/dev/null || echo 1)"
          error "$dir branch '$ref' has ${ahead:-1} local commit(s) not on origin/$ref. Re-run with --force to discard."
          exit 1
        fi
      fi
    fi
  fi

  [[ -n "$head_sha" ]] || return 0
  if [[ "$head_sha" == "$fetch_sha" ]] || git -C "$dir" merge-base --is-ancestor "$head_sha" "$fetch_sha" 2>/dev/null; then
    return 0
  fi

  if [[ -n "$cur_branch" ]]; then
    if [[ "$is_sha" == "0" && "$is_tag" == "0" && "$cur_branch" == "$ref" ]]; then
      return 0
    fi
    upstream_ref="$(git -C "$dir" rev-parse --verify -q '@{u}' 2>/dev/null || git -C "$dir" rev-parse --verify -q "refs/remotes/origin/$cur_branch" 2>/dev/null || true)"
    if [[ -n "$upstream_ref" ]]; then
      up_sha="$(git -C "$dir" rev-parse --verify -q "$upstream_ref" 2>/dev/null || true)"
      if [[ "$head_sha" != "$up_sha" ]] && ! git -C "$dir" merge-base --is-ancestor "$head_sha" "$up_sha" 2>/dev/null; then
        error "$dir branch '$cur_branch' has local commit(s) not on its upstream. Re-run with --force to discard."
        exit 1
      fi
    else
      error "$dir is on local branch '$cur_branch' with local commit(s) and no matching upstream. Re-run with --force to discard."
      exit 1
    fi
  else
    tags_at_head="$(git -C "$dir" tag --points-at HEAD 2>/dev/null || true)"
    if [[ -n "$tags_at_head" ]]; then
      return 0
    fi
    remote_match="$(git -C "$dir" for-each-ref --format='%(objectname)' refs/remotes/origin 2>/dev/null | grep -Fx "$head_sha" || true)"
    if [[ -n "$remote_match" ]]; then
      return 0
    fi
    error "$dir is at detached HEAD (${head_sha:0:7}) with local commit(s). Re-run with --force to discard."
    exit 1
  fi
}

if [[ -d "$TARGET_DIR/.git" ]]; then
  if [[ "$FORCE" != "1" ]]; then
    if [[ -n "$(git -C "$TARGET_DIR" status --porcelain 2>/dev/null || true)" ]]; then
      error "$TARGET_DIR has uncommitted local changes. Commit/stash them or re-run with --force."
      exit 1
    fi
  fi
  info "Updating existing checkout in $TARGET_DIR (ref: $RESOLVED_REF)..."
  if [[ "$IS_SHA" == "1" ]]; then
    git -C "$TARGET_DIR" fetch --depth 1 origin "$RESOLVED_REF"
    FETCH_SHA="$(git -C "$TARGET_DIR" rev-parse FETCH_HEAD)"
    [[ "$FORCE" == "1" ]] || check_checkout_safe_to_update "$TARGET_DIR" "$RESOLVED_REF" "$FETCH_SHA" "$IS_SHA" "$IS_TAG"
    git -C "$TARGET_DIR" -c advice.detachedHead=false checkout -q --detach "$FETCH_SHA"
  elif [[ "$IS_TAG" == "1" ]]; then
    git -C "$TARGET_DIR" fetch --depth 1 origin "refs/tags/$RESOLVED_REF:refs/tags/$RESOLVED_REF"
    FETCH_SHA="$(git -C "$TARGET_DIR" rev-parse "refs/tags/$RESOLVED_REF^{commit}")"
    [[ "$FORCE" == "1" ]] || check_checkout_safe_to_update "$TARGET_DIR" "$RESOLVED_REF" "$FETCH_SHA" "$IS_SHA" "$IS_TAG"
    git -C "$TARGET_DIR" -c advice.detachedHead=false checkout -q --detach "refs/tags/$RESOLVED_REF"
  else
    PREV_ORIGIN_SHA="$(git -C "$TARGET_DIR" rev-parse --verify -q "refs/remotes/origin/$RESOLVED_REF" 2>/dev/null || true)"
    git -C "$TARGET_DIR" fetch --depth 1 origin "$RESOLVED_REF"
    FETCH_SHA="$(git -C "$TARGET_DIR" rev-parse FETCH_HEAD)"
    [[ "$FORCE" == "1" ]] || check_checkout_safe_to_update "$TARGET_DIR" "$RESOLVED_REF" "$FETCH_SHA" "$IS_SHA" "$IS_TAG" "$PREV_ORIGIN_SHA"
    git -C "$TARGET_DIR" checkout -q -B "$RESOLVED_REF" "$FETCH_SHA"
    git -C "$TARGET_DIR" update-ref "refs/remotes/origin/$RESOLVED_REF" "$FETCH_SHA"
  fi
else
  if [[ -e "$TARGET_DIR" && -n "$(ls -A "$TARGET_DIR" 2>/dev/null || true)" ]]; then
    error "$TARGET_DIR exists and is not a git repository. Pass --dir <path> to choose another location."
    exit 1
  fi
  mkdir -p "$(dirname "$TARGET_DIR")"
  info "Cloning Glasscage ($RESOLVED_REF) into $TARGET_DIR..."
  if [[ "$IS_SHA" == "1" ]]; then
    git init -q "$TARGET_DIR"
    git -C "$TARGET_DIR" remote add origin "$REPO_URL"
    git -C "$TARGET_DIR" fetch --depth 1 origin "$RESOLVED_REF"
    git -C "$TARGET_DIR" -c advice.detachedHead=false checkout -q --detach FETCH_HEAD
  else
    git clone -c advice.detachedHead=false --depth 1 --branch "$RESOLVED_REF" "$REPO_URL" "$TARGET_DIR"
  fi
fi

# Load single-source-of-truth CLI names from .devcontainer/brand.env
# shellcheck disable=SC1091
source "$TARGET_DIR/scripts/_brand.sh"
load_brand "$TARGET_DIR"

PRIMARY_CLI="${BRAND_CLI:-gcage}"

# Link CLI commands and shell completions into ~/.local/bin
"$TARGET_DIR/scripts/gcage" self-install

# Check runtime prerequisites so the user gets an actionable prompt for anything missing
MISSING=()

if ! have docker; then
  if [[ "$(uname -s)" == "Darwin" ]]; then
    MISSING+=("Docker Desktop or OrbStack  ->  https://docs.docker.com/desktop/setup/install/mac-install/  (or: brew install --cask orbstack)")
  else
    MISSING+=("Docker Engine or Docker Desktop  ->  https://docs.docker.com/engine/install/")
  fi
elif ! docker info >/dev/null 2>&1; then
  warn "Docker is installed, but the daemon is not running yet (or your user cannot access the Docker socket). Start Docker before running '$PRIMARY_CLI up'."
fi

if ! have python3; then
  MISSING+=("Python 3.9+ (needed for the local Control Panel and setup scripts)  ->  $(pkg_hint python3)")
elif ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
  py_ver="$(python3 --version 2>&1 || echo 'unknown')"
  MISSING+=("Python 3.9+ (found $py_ver; upgrade Python for the local Control Panel)  ->  $(pkg_hint python3)")
fi

if have node; then
  if ! node -e 'process.exit(Number(process.versions.node.split(".")[0]) >= 20 ? 0 : 1)' >/dev/null 2>&1; then
    node_ver="$(node --version 2>/dev/null || echo 'unknown')"
    warn "Node.js 20+ is recommended for @devcontainers/cli (found $node_ver)."
  fi
fi

if ! have devcontainer && [[ ! -x "$HOME/.local/bin/devcontainer" ]]; then
  if [[ "$NO_DEPS" == "0" ]] && have npm; then
    info "Installing @devcontainers/cli via npm..."
    if npm install -g @devcontainers/cli >/dev/null 2>&1; then
      info "Installed @devcontainers/cli globally."
    elif npm install -g --prefix "$HOME/.local" @devcontainers/cli >/dev/null 2>&1; then
      info "Installed @devcontainers/cli into $HOME/.local/bin/devcontainer."
    else
      warn "Could not install @devcontainers/cli automatically."
      MISSING+=("@devcontainers/cli  ->  npm install -g @devcontainers/cli")
    fi
  elif ! have node || ! have npm; then
    MISSING+=("Node.js 20+ & npm (required for @devcontainers/cli)  ->  https://nodejs.org/  (or: $(pkg_hint nodejs))")
    MISSING+=("@devcontainers/cli  ->  npm install -g @devcontainers/cli")
  else
    MISSING+=("@devcontainers/cli  ->  npm install -g @devcontainers/cli (requires Node.js 20+)")
  fi
fi

printf '\n'
info "${BRAND_NAME:-Glasscage} is installed at $TARGET_DIR"

if [[ ":$PATH:" != *":$HOME/.local/bin:"* ]]; then
  # shellcheck disable=SC2088
  warn '~/.local/bin is not in your current PATH.'
  printf '  Add this to your shell profile (~/.bashrc or ~/.zshrc):\n'
  printf '    export PATH="$HOME/.local/bin:$PATH"\n\n'
fi

if (( ${#MISSING[@]} > 0 )); then
  warn "Missing dependencies — install these before building the container:"
  for item in "${MISSING[@]}"; do
    printf '  - %s\n' "$item"
  done
  printf '\n'
fi

printf 'Next steps (in order):\n'
printf '  cd "%s"\n' "$TARGET_DIR"
printf '  docker info             # If this fails, install or start Docker before continuing\n'
printf '  %s profile lean    # Pick the minimal preset before the first build\n' "$PRIMARY_CLI"
printf '  %s up              # Build and start once all prerequisites are ready\n' "$PRIMARY_CLI"
printf '  %s                 # Open the local Web Control Panel\n' "$PRIMARY_CLI"
