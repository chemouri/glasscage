#!/usr/bin/env bash
set -euo pipefail

VERSION="${VERSION:-latest}"
TRANSPARENT="${TRANSPARENT:-true}"
UI_PORT="${UI_PORT:-8090}"
REPO_SLUG="${GLASSTAP_UPSTREAM_REPO:-Correlens/glasstap}"

if [[ ! "$UI_PORT" =~ ^[0-9]+$ ]] || [[ "$UI_PORT" -lt 1 || "$UI_PORT" -gt 65535 ]]; then
  echo "Error: invalid ui_port '$UI_PORT'" >&2
  exit 1
fi

install_pkgs=()
command -v curl >/dev/null 2>&1 || install_pkgs+=(curl)
command -v tar >/dev/null 2>&1 || install_pkgs+=(tar)
command -v iptables >/dev/null 2>&1 || install_pkgs+=(iptables)
command -v ip >/dev/null 2>&1 || install_pkgs+=(iproute2)
command -v certutil >/dev/null 2>&1 || install_pkgs+=(libnss3-tools)
[ -d /etc/ssl/certs ] || install_pkgs+=(ca-certificates)
if [[ ${#install_pkgs[@]} -gt 0 ]]; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq --no-install-recommends "${install_pkgs[@]}"
  apt-get clean
  rm -rf /var/lib/apt/lists/*
fi

case "$(uname -m)" in
  x86_64|amd64) ARCH="x86_64" ;;
  aarch64|arm64) ARCH="arm64" ;;
  *) echo "Error: unsupported architecture $(uname -m)" >&2; exit 1 ;;
esac

TAG="$VERSION"
if [[ "$TAG" == "latest" || -z "$TAG" ]]; then
  # Prefer the non-rate-limited releases/latest redirect before api.github.com.
  latest_url="$(curl -fsSLI -o /dev/null -w '%{url_effective}' "https://github.com/${REPO_SLUG}/releases/latest" 2>/dev/null || true)"
  if [[ "$latest_url" == */releases/tag/* ]]; then
    TAG="${latest_url##*/releases/tag/}"
    TAG="${TAG%%\?*}"
    TAG="${TAG%%#*}"
  fi
fi
if [[ "$TAG" == "latest" || -z "$TAG" ]]; then
  TAG="$(curl -fsSL "https://api.github.com/repos/${REPO_SLUG}/releases/latest" 2>/dev/null \
    | sed -n 's/.*"tag_name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n 1 || true)"
fi
if [[ -z "$TAG" || "$TAG" == "latest" ]]; then
  echo "Error: could not resolve Glasstap release tag from ${REPO_SLUG}" >&2
  exit 1
fi
[[ "$TAG" == v* ]] || TAG="v${TAG}"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

ARCHIVE="glasstap-${TAG}-linux-${ARCH}.tar.gz"
BASE_URL="${GLASSTAP_FEATURE_RELEASE_BASE:-https://github.com/${REPO_SLUG}/releases/download/${TAG}}"
curl -fsSL --retry 3 "${BASE_URL}/${ARCHIVE}" -o "${TMP_DIR}/${ARCHIVE}"
curl -fsSL --retry 3 "${BASE_URL}/${ARCHIVE}.sha256" -o "${TMP_DIR}/${ARCHIVE}.sha256"
(cd "$TMP_DIR" && sha256sum -c "${ARCHIVE}.sha256")

if command -v cosign >/dev/null 2>&1; then
  if curl -fsSL "${BASE_URL}/SHA256SUMS" -o "${TMP_DIR}/SHA256SUMS"; then
    if curl -fsSL "${BASE_URL}/SHA256SUMS.sigstore.json" -o "${TMP_DIR}/SHA256SUMS.sigstore.json"; then
      cosign verify-blob \
        --bundle "${TMP_DIR}/SHA256SUMS.sigstore.json" \
        --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \
        --certificate-identity-regexp "^https://github\\.com/${REPO_SLUG//\//\\/}/\\.github/workflows/release\\.yml@" \
        "${TMP_DIR}/SHA256SUMS"
      (cd "$TMP_DIR" && grep -F "  ${ARCHIVE}" SHA256SUMS | sha256sum -c -)
    elif curl -fsSL "${BASE_URL}/SHA256SUMS.sig" -o "${TMP_DIR}/SHA256SUMS.sig" \
      && curl -fsSL "${BASE_URL}/SHA256SUMS.pem" -o "${TMP_DIR}/SHA256SUMS.pem"; then
      cosign verify-blob \
        --certificate "${TMP_DIR}/SHA256SUMS.pem" \
        --signature "${TMP_DIR}/SHA256SUMS.sig" \
        --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \
        --certificate-identity-regexp "^https://github\\.com/${REPO_SLUG//\//\\/}/\\.github/workflows/release\\.yml@" \
        "${TMP_DIR}/SHA256SUMS"
      (cd "$TMP_DIR" && grep -F "  ${ARCHIVE}" SHA256SUMS | sha256sum -c -)
    fi
  fi
fi

tar -xzf "${TMP_DIR}/${ARCHIVE}" -C "$TMP_DIR" glasstap
install -D -m 0755 "${TMP_DIR}/glasstap" /usr/local/bin/glasstap
ln -sfn /usr/local/bin/glasstap /usr/local/bin/gtap
/usr/local/bin/glasstap --no-banner version

cat > /etc/glasstap-feature.env <<EOF
GLASSTAP_FEATURE_TRANSPARENT=${TRANSPARENT}
GLASSTAP_FEATURE_UI_PORT=${UI_PORT}
EOF
chmod 0644 /etc/glasstap-feature.env

cat > /usr/local/bin/glasstap-feature-start <<'EOF'
#!/usr/bin/env bash
set -euo pipefail

# shellcheck disable=SC1091
[ -f /etc/glasstap-feature.env ] && . /etc/glasstap-feature.env
TRANSPARENT="${GLASSTAP_FEATURE_TRANSPARENT:-true}"
UI_PORT="${GLASSTAP_FEATURE_UI_PORT:-8090}"

run_root() {
  if [ "$(id -u)" -eq 0 ]; then
    "$@"
  else
    sudo -n "$@"
  fi
}

run_root mkdir -p /var/lib/glasstap/creds /shared/glasstap/captures /shared/glasstap/logs
run_root chmod 700 /var/lib/glasstap /var/lib/glasstap/creds
if [ ! -f /shared/glasstap/egress.yaml ]; then
  run_root sh -c 'cat > /shared/glasstap/egress.yaml <<YAML
version: "1.0"
enabled: true
mode: "enforce"
default_action: "allow"
log_file: "/shared/glasstap/logs/egress-violations.log"
mitigations:
  block_dns_tunneling: true
  block_direct_ip: true
  enforce_sni_host_match: true
YAML'
fi

export GLASSTAP_CONTAINER=1
export GLASSTAP_CONFIG_DIR=/var/lib/glasstap
export GLASSTAP_CREDS_DIR=/var/lib/glasstap/creds
export GLASSTAP_CACHE_DIR=/shared/glasstap
export GLASSTAP_POLICY_FILE=/shared/glasstap/egress.yaml

# Generate and trust this container's own unique Root CA at runtime (never bundled).
run_root env \
  GLASSTAP_CONTAINER=1 \
  GLASSTAP_CONFIG_DIR=/var/lib/glasstap \
  GLASSTAP_CREDS_DIR=/var/lib/glasstap/creds \
  GLASSTAP_CACHE_DIR=/shared/glasstap \
  GLASSTAP_POLICY_FILE=/shared/glasstap/egress.yaml \
  /usr/local/bin/glasstap --no-banner ca install >/dev/null 2>&1 || true

if pgrep -x glasstap >/dev/null 2>&1; then
  exit 0
fi

gw_dev="$(ip -4 route show default 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="dev"){print $(i+1); exit}}' || true)"
ui_bind=""
if [ -n "$gw_dev" ]; then
  ui_bind="$(ip -o -4 addr show dev "$gw_dev" scope global 2>/dev/null | awk '{split($4,a,"/"); print a[1]; exit}' || true)"
fi
ui_bind="${ui_bind:-127.0.0.1}"

args=(start -d --ui-bind "$ui_bind" --ui-port "$UI_PORT" --strict-ports)
if [ "$TRANSPARENT" = "true" ] || [ "$TRANSPARENT" = "1" ]; then
  args+=(--transparent --all-ports)
fi

run_root env \
  GLASSTAP_CONTAINER=1 \
  GLASSTAP_CONFIG_DIR=/var/lib/glasstap \
  GLASSTAP_CREDS_DIR=/var/lib/glasstap/creds \
  GLASSTAP_CACHE_DIR=/shared/glasstap \
  GLASSTAP_POLICY_FILE=/shared/glasstap/egress.yaml \
  /usr/local/bin/glasstap --no-banner "${args[@]}"
EOF
chmod 0755 /usr/local/bin/glasstap-feature-start
