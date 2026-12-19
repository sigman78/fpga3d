# Source this to use the repo-local tools from an interactive shell:
#   source scripts/env.sh
# `make` targets do not need it. Keep in sync with the exports in the Makefile.
_root="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")/.." && pwd)"
# .venv/bin first: oss-cad-suite ships its own python3.
export PATH="$_root/.venv/bin:$_root/.tools/bin:$_root/.tools/oss-cad-suite/bin:$PATH"
export UV_CACHE_DIR="$_root/.tools/cache/uv"
export UV_PYTHON_INSTALL_DIR="$_root/.tools/python"
export UV_PYTHON_PREFERENCE="only-managed"
unset _root
