#!/usr/bin/env bash
# Fetch the pinned toolchain into .tools/ and sync the Python venv into .venv/.
# Everything lands inside the repo: `rm -rf .tools .venv` removes it all.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TOOLS="$ROOT/.tools"

# --- pins -------------------------------------------------------------------
OSS_TAG="2026-12-18"   # https://github.com/YosysHQ/oss-cad-suite-build/releases
OSS_SHA256="98f98909c2e6b21562424c59a1364c5ced2a3d97eaf6da258dd6d119dd100027"  # linux-x64 tarball; empty = skip check
UV_VERSION="0.14.0"    # https://github.com/astral-sh/uv/releases
# ----------------------------------------------------------------------------

case "$(uname -s)-$(uname -m)" in
  Linux-x86_64)  OSS_ARCH="linux-x64";   UV_ARCH="x86_64-unknown-linux-gnu" ;;
  Linux-aarch64) OSS_ARCH="linux-arm64"; UV_ARCH="aarch64-unknown-linux-gnu" ;;
  *) echo "unsupported host: $(uname -s)-$(uname -m)" >&2; exit 1 ;;
esac

mkdir -p "$TOOLS/bin" "$TOOLS/dl"

# --- uv (repo-local, pinned) --------------------------------------------------
if [[ "$("$TOOLS/bin/uv" --version 2>/dev/null || true)" != "uv $UV_VERSION"* ]]; then
  echo ">> fetching uv $UV_VERSION"
  base="https://github.com/astral-sh/uv/releases/download/$UV_VERSION"
  tgz="uv-$UV_ARCH.tar.gz"
  curl -fL --retry 3 -o "$TOOLS/dl/$tgz" "$base/$tgz"
  curl -fL --retry 3 -o "$TOOLS/dl/$tgz.sha256" "$base/$tgz.sha256"
  (cd "$TOOLS/dl" && sha256sum -c "$tgz.sha256")
  tar -xzf "$TOOLS/dl/$tgz" -C "$TOOLS/bin" --strip-components=1
  rm -f "$TOOLS/dl/$tgz" "$TOOLS/dl/$tgz.sha256"
else
  echo ">> uv $UV_VERSION already present"
fi

# --- OSS CAD Suite (yosys, nextpnr-ecp5, verilator, sby, openFPGALoader, ...) -
SUITE="$TOOLS/oss-cad-suite"
if [[ "$(cat "$SUITE/.version" 2>/dev/null || true)" != "$OSS_TAG" ]]; then
  tgz="oss-cad-suite-$OSS_ARCH-${OSS_TAG//-/}.tgz"
  url="https://github.com/YosysHQ/oss-cad-suite-build/releases/download/$OSS_TAG/$tgz"
  echo ">> fetching OSS CAD Suite $OSS_TAG (~650 MB)"
  curl -fL --retry 3 -C - -o "$TOOLS/dl/$tgz" "$url"
  echo "   sha256: $(sha256sum "$TOOLS/dl/$tgz" | cut -d' ' -f1)"
  if [[ -n "$OSS_SHA256" ]]; then
    echo "$OSS_SHA256  $TOOLS/dl/$tgz" | sha256sum -c -
  fi
  rm -rf "$SUITE"
  tar -xzf "$TOOLS/dl/$tgz" -C "$TOOLS"
  echo "$OSS_TAG" > "$SUITE/.version"
  rm -f "$TOOLS/dl/$tgz"
else
  echo ">> OSS CAD Suite $OSS_TAG already present"
fi

# --- Python env ---------------------------------------------------------------
# uv-managed interpreter and cache both live under .tools/, and the suite's own
# bundled python3 is kept off PATH here so uv can never pick it up.
echo ">> syncing Python environment"
cd "$ROOT"
export UV_CACHE_DIR="$TOOLS/cache/uv"
export UV_PYTHON_INSTALL_DIR="$TOOLS/python"
export UV_PYTHON_PREFERENCE="only-managed"
"$TOOLS/bin/uv" sync

echo ">> done. Tools: $SUITE/bin   Python: $ROOT/.venv"
