#!/usr/bin/env bash
# Optional: fetch what `make diagrams` needs to turn docs/diagrams/*.mmd into
# SVG: Node.js and the Mermaid command-line renderer, which drives a headless
# Chrome that it downloads itself (about 1.3 GB in all). Everything lands in
# .tools/. The rendered SVG files are committed, so this is only needed to
# change a diagram.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TOOLS="$ROOT/.tools"

# --- pins -------------------------------------------------------------------
NODE_VERSION="22.24.0"        # https://nodejs.org/dist/
NODE_SHA256_X64="d97f6cf3dcda8aac8401ffc168b0e6b6debb387a10816752e40e4bc88de33fa2"
NODE_SHA256_ARM64="2c80687029b236cb3db838be270e061391b6cee0bf32ac9aa303a3f15c405152"
MERMAID_CLI_VERSION="12.2.0"  # https://www.npmjs.com/package/@mermaid-js/mermaid-cli
# ----------------------------------------------------------------------------

case "$(uname -s)-$(uname -m)" in
  Linux-x86_64)  NODE_ARCH="linux-x64";   NODE_SHA256="$NODE_SHA256_X64" ;;
  Linux-aarch64) NODE_ARCH="linux-arm64"; NODE_SHA256="$NODE_SHA256_ARM64" ;;
  *) echo "unsupported host: $(uname -s)-$(uname -m)" >&2; exit 1 ;;
esac

mkdir -p "$TOOLS/dl"

NODE="$TOOLS/node"
if [[ "$("$NODE/bin/node" --version 2>/dev/null || true)" != "v$NODE_VERSION" ]]; then
  txz="node-v$NODE_VERSION-$NODE_ARCH.tar.xz"
  echo ">> fetching Node.js $NODE_VERSION"
  curl -fL --retry 3 -o "$TOOLS/dl/$txz" "https://nodejs.org/dist/v$NODE_VERSION/$txz"
  echo "$NODE_SHA256  $TOOLS/dl/$txz" | sha256sum -c -
  rm -rf "$NODE"
  mkdir -p "$NODE"
  tar -xJf "$TOOLS/dl/$txz" -C "$NODE" --strip-components=1
  rm -f "$TOOLS/dl/$txz"
else
  echo ">> Node.js $NODE_VERSION already present"
fi

export PATH="$NODE/bin:$PATH"
export npm_config_cache="$TOOLS/cache/npm"
export PUPPETEER_CACHE_DIR="$TOOLS/cache/puppeteer"

MERMAID="$TOOLS/mermaid"
if [[ "$(cat "$MERMAID/.version" 2>/dev/null || true)" != "$MERMAID_CLI_VERSION" ]]; then
  echo ">> installing mermaid-cli $MERMAID_CLI_VERSION (downloads a headless Chrome)"
  rm -rf "$MERMAID"
  mkdir -p "$MERMAID"
  npm install --prefix "$MERMAID" --no-fund --no-audit --loglevel=error \
      "@mermaid-js/mermaid-cli@$MERMAID_CLI_VERSION"
  echo "$MERMAID_CLI_VERSION" > "$MERMAID/.version"
else
  echo ">> mermaid-cli $MERMAID_CLI_VERSION already present"
fi

echo ">> done: $MERMAID/node_modules/.bin/mmdc"
