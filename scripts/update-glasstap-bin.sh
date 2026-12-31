#!/usr/bin/env bash
# Refresh the vendored Glasstap Linux binaries inside .devcontainer/sentinel/bin/
# so colleagues on both x86_64 (amd64) and Apple Silicon (arm64) can rebuild
# without a Rust toolchain or cross-compiler installed on their host.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
BIN_DIR="$REPO_ROOT/.devcontainer/sentinel/bin"
SKILL_DEST="$REPO_ROOT/skills/glasstap/SKILL.md"
UPSTREAM_SKILL_REL="skills/glasstap.md"
REPO_SLUG="${GLASSTAP_UPSTREAM_REPO:-${GLASSGATE_UPSTREAM_REPO:-${SENTINEL_UPSTREAM_REPO:-Correlens/glasstap}}}"
RUST_BUILDER_IMAGE="${GLASSTAP_BUILDER_IMAGE:-${GLASSGATE_BUILDER_IMAGE:-rust:1.100-bookworm}}"

usage() {
  cat <<'EOF'
Usage:
  ./scripts/update-glasstap-bin.sh --from-release [vX.Y.Z|latest]
      Download, verify SHA-256 (and Sigstore cosign signature when `cosign` is
      installed) for BOTH linux-x86_64 (amd64) and linux-arm64 release tarballs
      from $GLASSTAP_UPSTREAM_REPO (default Correlens/glasstap), update
      .devcontainer/sentinel/bin/, and sync skills/glasstap.md -> skills/glasstap/SKILL.md.

  ./scripts/update-glasstap-bin.sh --build-docker [PATH_TO_GLASSTAP_REPO]
      Build BOTH amd64 and arm64 stripped Bookworm binaries inside rust:1.100-bookworm
      (no host gcc-aarch64-linux-gnu needed; mounts source read-only), vendor them,
      and sync skills/glasstap/SKILL.md from that checkout.

  ./scripts/update-glasstap-bin.sh --sync-skill [LOCAL_REPO_PATH|GIT_REF]
      Refresh ONLY skills/glasstap/SKILL.md from a local glasstap checkout
      or from GitHub ($GLASSTAP_UPSTREAM_REPO, defaults to local checkout if present else main).

  ./scripts/update-glasstap-bin.sh [PATH_TO_BINARY] [amd64|arm64]
      Vendor a single prebuilt binary (legacy/manual path) and sync skill if checkout found.
EOF
}

default_local_repo() {
  if [[ -d "$HOME/workspace/GitHub/glasstap" ]]; then
    printf '%s\n' "$HOME/workspace/GitHub/glasstap"
  else
    printf '%s\n' "$HOME/workspace/GitHub/glassgate"
  fi
}

sync_skill_from_local() {
  local es_repo="$1"
  local src="$es_repo/$UPSTREAM_SKILL_REL"
  if [[ -f "$src" ]]; then
    mkdir -p "$(dirname "$SKILL_DEST")"
    install -m 0644 "$src" "$SKILL_DEST"
    echo "[+] Synced upstream skill -> $SKILL_DEST (from $src)"
    # Apache-2.0 4(a)/(d): ship upstream LICENSE + NOTICE with the binaries.
    local f
    for f in LICENSE NOTICE; do
      [[ -f "$es_repo/$f" ]] && install -m 0644 "$es_repo/$f" "$BIN_DIR/$f.glasstap"
    done
    return 0
  fi
  echo "[!] Upstream skill not found at $src (skipping)" >&2
  return 1
}

sync_repo_file_from_github() {
  local rel="$1" dest="$2" ref="${3:-main}"
  mkdir -p "$(dirname "$dest")"
  if command -v curl >/dev/null 2>&1; then
    for r in "$ref" main; do
      if curl -fsSL "https://raw.githubusercontent.com/$REPO_SLUG/$r/$rel" -o "${dest}.tmp" 2>/dev/null && [[ -s "${dest}.tmp" ]]; then
        mv "${dest}.tmp" "$dest"
        chmod 0644 "$dest"
        echo "[+] Synced $rel -> $dest (from $REPO_SLUG@$r)"
        return 0
      fi
      rm -f "${dest}.tmp"
      [[ "$r" == "main" ]] && break
    done
  fi
  command -v gh >/dev/null 2>&1 || return 1
  local content=""
  if ! content="$(gh api "repos/$REPO_SLUG/contents/$rel?ref=$ref" --jq '.content' 2>/dev/null)" || [[ -z "$content" ]]; then
    if [[ "$ref" != "main" ]]; then
      content="$(gh api "repos/$REPO_SLUG/contents/$rel?ref=main" --jq '.content' 2>/dev/null || true)"
    fi
  fi
  if [[ -n "$content" ]]; then
    printf '%s' "$content" | tr -d '\n' | base64 -d > "$dest"
    chmod 0644 "$dest"
    echo "[+] Synced $rel -> $dest (from $REPO_SLUG@$ref)"
    return 0
  fi
  return 1
}

sync_skill_from_github() {
  local ref="${1:-main}"
  if ! sync_repo_file_from_github "$UPSTREAM_SKILL_REL" "$SKILL_DEST" "$ref"; then
    echo "[!] Could not fetch $UPSTREAM_SKILL_REL from $REPO_SLUG ($ref)" >&2
    return 1
  fi
  local f
  for f in LICENSE NOTICE; do
    sync_repo_file_from_github "$f" "$BIN_DIR/$f.glasstap" "$ref" || true
  done
  return 0
}

install_binary() {
  local src_bin="$1" arch="$2"
  local dest_bin="$BIN_DIR/glasstap-linux-${arch}"
  mkdir -p "$BIN_DIR"
  case "$arch" in amd64|arm64) ;; *) echo "Error: unsupported arch $arch" >&2; return 1 ;; esac
  grep -q "ELF 64-bit" < <(file "$src_bin") || { echo "Error: not an ELF binary" >&2; return 1; }
  install -m 0755 "$src_bin" "$dest_bin"
  (cd "$BIN_DIR" && sha256sum "$(basename "$dest_bin")" > "$(basename "$dest_bin").sha256")
  echo "[+] Updated $dest_bin"
  cat "${dest_bin}.sha256"
}

write_version() {
  local ver="$1"
  [[ -n "$ver" ]] && printf '%s\n' "${ver#v}" > "$BIN_DIR/VERSION"
}

verify_release_cosign_if_present() {
  local tmp="$1" tag="$2"
  if [[ -f "$tmp/SHA256SUMS" && -f "$tmp/SHA256SUMS.sigstore.json" ]]; then
    if command -v cosign >/dev/null 2>&1; then
      echo "[*] Verifying Sigstore cosign bundle on SHA256SUMS..."
      cosign verify-blob \
        --bundle "$tmp/SHA256SUMS.sigstore.json" \
        --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \
        --certificate-identity-regexp "^https://github\\.com/${REPO_SLUG//\//\\/}/\\.github/workflows/release\\.yml@refs/tags/${tag//./\\.}$" \
        "$tmp/SHA256SUMS"
      echo "[+] Cosign bundle signature verified."
    else
      echo "[*] Note: cosign not installed; verified SHA-256 checksums only."
    fi
  elif [[ -f "$tmp/SHA256SUMS" && -f "$tmp/SHA256SUMS.sig" && -f "$tmp/SHA256SUMS.pem" ]]; then
    if command -v cosign >/dev/null 2>&1; then
      echo "[*] Verifying Sigstore cosign signature on SHA256SUMS..."
      cosign verify-blob \
        --certificate "$tmp/SHA256SUMS.pem" \
        --signature "$tmp/SHA256SUMS.sig" \
        --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \
        --certificate-identity-regexp "^https://github\\.com/${REPO_SLUG//\//\\/}/\\.github/workflows/release\\.yml@refs/tags/${tag//./\\.}$" \
        "$tmp/SHA256SUMS"
      echo "[+] Cosign signature verified."
    else
      echo "[*] Note: cosign not installed; verified SHA-256 checksums only."
    fi
  fi
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi

if [[ "${1:-}" == "--sync-skill" ]]; then
  target="${2:-}"
  local_repo="$(default_local_repo)"
  if [[ -n "$target" && -d "$target" ]]; then
    sync_skill_from_local "$target"
  elif [[ -n "$target" ]]; then
    sync_skill_from_github "$target"
  elif [[ -f "$local_repo/$UPSTREAM_SKILL_REL" ]]; then
    sync_skill_from_local "$local_repo"
  else
    sync_skill_from_github main
  fi
  exit 0
fi

if [[ "${1:-}" == "--from-release" ]]; then
  tag="${2:-latest}"
  if [[ "$tag" == "latest" ]]; then
    if command -v curl >/dev/null 2>&1; then
      tag="$(curl -fsSL "https://api.github.com/repos/$REPO_SLUG/releases/latest" 2>/dev/null | sed -n 's/.*"tag_name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n 1 || true)"
    fi
    if [[ -z "$tag" ]] && command -v gh >/dev/null 2>&1; then
      tag="$(gh release view --repo "$REPO_SLUG" --json tagName -q '.tagName' 2>/dev/null || true)"
    fi
  fi
  [[ -n "$tag" ]] || { echo "Error: could not resolve release tag for $REPO_SLUG" >&2; exit 1; }
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT

  echo "[*] Downloading $REPO_SLUG $tag release assets (x86_64 + arm64)..."
  downloaded=0
  if command -v curl >/dev/null 2>&1; then
    base_url="https://github.com/$REPO_SLUG/releases/download/$tag"
    ok=1
    for f in "glasstap-${tag}-linux-x86_64.tar.gz" "glasstap-${tag}-linux-x86_64.tar.gz.sha256" "glasstap-${tag}-linux-arm64.tar.gz" "glasstap-${tag}-linux-arm64.tar.gz.sha256"; do
      if ! curl -fsSL "$base_url/$f" -o "$tmp/$f" 2>/dev/null; then
        ok=0
        break
      fi
    done
    if [[ "$ok" -eq 1 ]]; then
      for opt in "SHA256SUMS" "SHA256SUMS.sigstore.json" "SHA256SUMS.sig" "SHA256SUMS.pem"; do
        curl -fsSL "$base_url/$opt" -o "$tmp/$opt" 2>/dev/null || rm -f "$tmp/$opt"
      done
      downloaded=1
    fi
  fi
  if [[ "$downloaded" -eq 0 ]]; then
    command -v gh >/dev/null 2>&1 || { echo "Error: public HTTPS download failed and gh CLI is not available" >&2; exit 1; }
    gh release download "$tag" --repo "$REPO_SLUG" --dir "$tmp" \
      -p "glasstap-${tag}-linux-*.tar.gz*" -p "SHA256SUMS*"
  fi

  verify_release_cosign_if_present "$tmp" "$tag"

  for pair in "x86_64:amd64" "arm64:arm64"; do
    rel_arch="${pair%%:*}"
    bin_arch="${pair#*:}"
    tgz="$tmp/glasstap-${tag}-linux-${rel_arch}.tar.gz"
    sha="${tgz}.sha256"
    if [[ ! -f "$tgz" ]]; then
      echo "Error: missing asset $(basename "$tgz") in $REPO_SLUG $tag" >&2
      exit 1
    fi
    [[ -f "$sha" ]] || { echo "Error: missing checksum $(basename "$sha")" >&2; exit 1; }
    (cd "$tmp" && sha256sum -c "$(basename "$sha")")
    if [[ -f "$tmp/SHA256SUMS" ]]; then
      (cd "$tmp" && grep -F "  $(basename "$tgz")" SHA256SUMS | sha256sum -c -)
    fi
    extract_dir="$tmp/ex-${bin_arch}"
    mkdir -p "$extract_dir"
    tar -xzf "$tgz" -C "$extract_dir" glasstap
    install_binary "$extract_dir/glasstap" "$bin_arch"
  done
  write_version "$tag"
  sync_skill_from_github "$tag" || true
  echo "[+] Vendored $REPO_SLUG $tag (amd64 + arm64)"
  exit 0
fi

if [[ "${1:-}" == "--build-docker" ]]; then
  command -v docker >/dev/null 2>&1 || { echo "Error: docker is required for --build-docker" >&2; exit 1; }
  es_repo="${2:-$(default_local_repo)}"
  [[ -f "$es_repo/Cargo.toml" ]] || { echo "Error: glasstap repo not found at $es_repo" >&2; exit 1; }
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  mkdir -p "$tmp/amd64" "$tmp/arm64"

  echo "[*] Building amd64 in $RUST_BUILDER_IMAGE..."
  host_ca="${GLASSTAP_HOST_CA:-${GLASSGATE_HOST_CA:-${SENTINEL_HOST_CA:-$HOME/.config/glasstap/creds/ca/ca.crt}}}"
  ca_mount_args=()
  if [[ -f "$host_ca" ]]; then
    ca_mount_args=(-v "$host_ca:/tmp/host-ca.crt:ro")
  fi
  docker run --rm \
    -u "$(id -u):$(id -g)" \
    -e HOME=/tmp \
    -e CARGO_HOME=/tmp/cargo \
    -e CARGO_TARGET_DIR=/tmp/target \
    -v "$es_repo:/src:ro" \
    -v "$tmp/amd64:/out" \
    "${ca_mount_args[@]}" \
    -w /src \
    "$RUST_BUILDER_IMAGE" \
    bash -c 'set -euo pipefail
      if [ -f /tmp/host-ca.crt ]; then
        cat /etc/ssl/certs/ca-certificates.crt /tmp/host-ca.crt > /tmp/ca-bundle.crt
        export SSL_CERT_FILE=/tmp/ca-bundle.crt
        export CARGO_HTTP_CAINFO=/tmp/ca-bundle.crt
      fi
      cargo build --release --locked
      strip /tmp/target/release/glasstap
      cp /tmp/target/release/glasstap /out/glasstap'

  echo "[*] Cross-compiling arm64 (aarch64) in $RUST_BUILDER_IMAGE..."
  docker run --rm \
    -e CARGO_TARGET_DIR=/tmp/target \
    -v "$es_repo:/src:ro" \
    -v "$tmp/arm64:/out" \
    "${ca_mount_args[@]}" \
    -w /src \
    "$RUST_BUILDER_IMAGE" \
    bash -c 'set -euo pipefail
      if [ -f /tmp/host-ca.crt ]; then
        cp /tmp/host-ca.crt /usr/local/share/ca-certificates/host-sentinel-ca.crt
        update-ca-certificates >/dev/null 2>&1 || true
        export SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
        export CARGO_HTTP_CAINFO=/etc/ssl/certs/ca-certificates.crt
      fi
      apt-get update -qq
      DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends gcc-aarch64-linux-gnu libc6-dev-arm64-cross >/dev/null
      rustup target add aarch64-unknown-linux-gnu
      export CARGO_TARGET_AARCH64_UNKNOWN_LINUX_GNU_LINKER=aarch64-linux-gnu-gcc
      export CC_aarch64_unknown_linux_gnu=aarch64-linux-gnu-gcc
      cargo build --release --locked --target aarch64-unknown-linux-gnu
      aarch64-linux-gnu-strip /tmp/target/aarch64-unknown-linux-gnu/release/glasstap
      cp /tmp/target/aarch64-unknown-linux-gnu/release/glasstap /out/glasstap'

  ver="$(tr -d '[:space:]' < "$es_repo/VERSION" 2>/dev/null || true)"
  if command -v git >/dev/null 2>&1 && git -C "$es_repo" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    short_sha="$(git -C "$es_repo" rev-parse --short HEAD 2>/dev/null || true)"
    exact_tag="$(git -C "$es_repo" describe --tags --exact-match HEAD 2>/dev/null || true)"
    if [[ -n "$ver" && -n "$short_sha" && "$exact_tag" != "v${ver#v}" && "$exact_tag" != "${ver#v}" ]]; then
      ver="${ver#v}+${short_sha}"
    fi
  fi
  install_binary "$tmp/amd64/glasstap" amd64
  install_binary "$tmp/arm64/glasstap" arm64
  write_version "$ver"
  sync_skill_from_local "$es_repo" || true
  echo "[+] Built & vendored amd64 + arm64 (${ver:-unknown})"
  exit 0
fi

local_repo="$(default_local_repo)"
SRC_BIN="${1:-$local_repo/target/release/glasstap}"
ARCH="${2:-amd64}"
if [[ ! -f "$SRC_BIN" ]]; then
  echo "Error: source binary not found at $SRC_BIN" >&2
  usage >&2
  exit 1
fi

install_binary "$SRC_BIN" "$ARCH"
VER="$("$SRC_BIN" --version 2>/dev/null | awk '{print $2}' || true)"
if [[ -z "$VER" ]] && command -v jq >/dev/null 2>&1; then
  VER="$("$SRC_BIN" --no-banner version --json 2>/dev/null | jq -r '.build.version // .version // empty' || true)"
fi
write_version "$VER"
guess_repo="$(cd "$(dirname "$SRC_BIN")/../.." 2>/dev/null && pwd || true)"
if [[ -n "$guess_repo" && -f "$guess_repo/$UPSTREAM_SKILL_REL" ]]; then
  sync_skill_from_local "$guess_repo" || true
fi
