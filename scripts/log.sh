#!/usr/bin/env bash
# Append a timestamped one-liner to docs/worklog.md:  scripts/log.sh "what was done"
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[[ $# -ge 1 ]] || { echo "usage: $0 \"message\"" >&2; exit 1; }
printf -- '- %s — %s\n' "$(date '+%Y-%m-%d %H:%M')" "$*" >> "$ROOT/docs/worklog.md"
