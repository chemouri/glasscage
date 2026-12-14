#!/usr/bin/env bash
# Glasscage installer for macOS and Linux.
# Clones or updates the repository, checks prerequisites, and links the CLI + shell completions.
set -euo pipefail

DEFAULT_REPO="https://github.com/chemouri/glasscage.git"
DEFAULT_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/glasscage"
DEFAULT_REF="main"

REPO_URL="${GLASSCAGE_REPO:-$DEFAULT_REPO}"
TARGET_DIR="${GLASSCAGE_DIR:-$DEFAULT_DIR}"
REF="${GLASSCAGE_REF:-$DEFAULT_REF}"
NO_DEPS=0

usage() {
  cat <<'EOF'
Glasscage installer (macOS & Linux)

Usage:
  curl -fsSL https://raw.githubusercontent.com/chemouri/glasscage/main/install.sh | bash
  ./install.sh [options]

Options:
  --dir <path>    Install directory (default: ~/.local/share/glasscage)
  --ref <ref>     Git branch or tag to install (default: main)
  --repo <url>    Git repository URL
  --no-deps       Skip automatic @devcontainers/cli installation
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

if ! have git; then
  error "git is required to install Glasscage. Install git first and re-run."
  exit 1
fi

if [[ -d "$TARGET_DIR/.git" ]]; then
  info "Updating existing checkout in $TARGET_DIR (ref: $REF)..."
  git -C "$TARGET_DIR" fetch --depth 1 origin "$REF"
  git -C "$TARGET_DIR" checkout -q "$REF" 2>/dev/null || git -C "$TARGET_DIR" checkout -q -B "$REF" FETCH_HEAD
  git -C "$TARGET_DIR" pull --ff-only origin "$REF" || true
else
  if [[ -e "$TARGET_DIR" && -n "$(ls -A "$TARGET_DIR" 2>/dev/null || true)" ]]; then
    error "$TARGET_DIR exists and is not a git repository. Pass --dir <path> to choose another location."
    exit 1
  fi
  mkdir -p "$(dirname "$TARGET_DIR")"
  info "Cloning Glasscage into $TARGET_DIR..."
  git clone --depth 1 --branch "$REF" "$REPO_URL" "$TARGET_DIR"
fi

# Load single-source-of-truth CLI names from .devcontainer/brand.env
# shellcheck disable=SC1091
source "$TARGET_DIR/scripts/_brand.sh"
load_brand "$TARGET_DIR"

PRIMARY_CLI="${BRAND_CLI:-gcage}"
FIRST_ALIAS="$(awk '{print $1}' <<< "${BRAND_ALIASES:-}")"
SHORT_CMD="${FIRST_ALIAS:-$PRIMARY_CLI}"

# Link CLI commands and shell completions into ~/.local/bin
"$TARGET_DIR/scripts/gcage" self-install

# Check runtime prerequisites so the user knows what is ready before `up`
MISSING=()

if ! have docker; then
  MISSING+=("Docker Engine, Docker Desktop, or OrbStack")
elif ! docker info >/dev/null 2>&1; then
  warn "Docker is installed, but the daemon is not running yet. Start Docker before running '$SHORT_CMD up'."
fi

if ! have python3; then
  MISSING+=("Python 3.10+ (needed for the local Control Panel and post-install setup)")
fi

if ! have devcontainer; then
  if [[ "$NO_DEPS" == "0" ]] && have npm; then
    info "Installing @devcontainers/cli via npm..."
    if ! npm install -g @devcontainers/cli >/dev/null 2>&1; then
      warn "Could not install @devcontainers/cli globally without elevated permissions."
      MISSING+=("@devcontainers/cli  ->  npm install -g @devcontainers/cli")
    fi
  else
    MISSING+=("@devcontainers/cli  ->  npm install -g @devcontainers/cli (requires Node.js 20+)")
  fi
fi

printf '\n'
info "${BRAND_NAME:-Glasscage} is installed at $TARGET_DIR"

if [[ ":$PATH:" != *":$HOME/.local/bin:"* ]]; then
  warn "~/.local/bin is not in your current PATH."
  printf '  Add this to your shell profile (~/.bashrc or ~/.zshrc):\n'
  printf '    export PATH="$HOME/.local/bin:$PATH"\n\n'
fi

if (( ${#MISSING[@]} > 0 )); then
  warn "Before building the container, install the missing prerequisites:"
  for item in "${MISSING[@]}"; do
    printf '  - %s\n' "$item"
  done
  printf '\n'
fi

printf 'Next steps:\n'
printf '  cd %s\n' "$TARGET_DIR"
printf '  %s up              # Build and start the container\n' "$SHORT_CMD"
printf '  %s                 # Open the local Web Control Panel\n' "$SHORT_CMD"
printf '  %s profile lean    # Optional: switch to the minimal preset before building\n' "$SHORT_CMD"
