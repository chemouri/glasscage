#!/bin/bash
# Shared image/runtime installer. Official artifacts linked by qoder.com/cli
# and qoder.com/download. Executable payloads stay outside persisted state.
set -euo pipefail
app="${1:?Usage: install-qoder.sh cli|ide}"
case "$(uname -m)" in
  x86_64) arch=amd64 ;;
  aarch64) arch=arm64 ;;
  *) echo "Qoder: unsupported architecture $(uname -m)" >&2; exit 1 ;;
esac
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
case "$app" in
  cli)
    version="${QODER_CLI_VERSION:-1.1.111}"
    base="https://qoder-ide.oss-accelerate.aliyuncs.com/qodercli"
    curl -fsSL --retry 5 "$base/channels/$version/manifest.json" -o "$tmp/manifest.json"
    test "$(jq -r .latest "$tmp/manifest.json")" = "$version"
    entry="$(jq -ce --arg arch "$arch" '.files[] | select(.os == "linux" and .arch == $arch)' "$tmp/manifest.json")"
    url="$(jq -r .url <<<"$entry")"
    sha="$(jq -r .sha256 <<<"$entry")"
    [[ "$url" == "$base/releases/$version/"* && "$sha" =~ ^[a-f0-9]{64}$ ]]
    curl -fsSL --retry 5 "$url" -o "$tmp/cli.tar.gz"
    printf '%s  %s\n' "$sha" "$tmp/cli.tar.gz" | sha256sum -c -
    mkdir "$tmp/payload"
    tar -xzf "$tmp/cli.tar.gz" -C "$tmp/payload"
    bin=qodercli; root=/opt/qoder-cli
    ;;
  ide)
    version="${QODER_IDE_VERSION:-1.44.1}"
    # Checksums of the official 1.44.1 Linux packages (not the moving latest).
    case "$version:$arch" in
      1.44.1:amd64) sha=a6fe36217973bdefba8b66ed9880678f70bf505522272575c9130b7a4e43b5c5 ;;
      1.44.1:arm64) sha=5919448142a55de5edd54f922bc9d98d72b33bade7126ea973efe063729d6e15 ;;
      *) echo "Qoder IDE: add reviewed checksums for $version:$arch" >&2; exit 1 ;;
    esac
    curl -fsSL --retry 5 "https://download.qoder.com/release/$version/qoder-ide_${arch}.deb" -o "$tmp/ide.deb"
    printf '%s  %s\n' "$sha" "$tmp/ide.deb" | sha256sum -c -
    dpkg-deb -x "$tmp/ide.deb" "$tmp/deb"
    mv "$tmp/deb/usr/share/qoder-ide" "$tmp/payload"
    bin=qoder-ide; root=/opt/qoder-ide
    ;;
  *) echo "Unknown Qoder package: $app" >&2; exit 1 ;;
esac
chmod 0755 "$tmp/payload/$bin"
grep -q 'ELF 64-bit' < <(file "$tmp/payload/$bin")
readelf -h "$tmp/payload/$bin"
# Never launch the IDE (including --version) during installation/build.
mkdir -p "$root"
cp -a "$tmp/payload/." "$root/"
# Vendor CLI archives carry a 0700 top-level directory owned by uid 501.
# Normalize root-owned payloads so the non-root desktop/CLI user can traverse.
chown -R root:root "$root"
chmod 0755 "$root"
if [ "$app" = cli ]; then
  ln -sfn "$root/qodercli" /usr/local/bin/qodercli
else
  ln -sfn "$root/bin/qoder" /usr/local/bin/qoder
  ln -sfn "$root/qoder-ide" /usr/local/bin/qoder-ide
fi
