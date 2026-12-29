#!/bin/bash
# Remove only recognized MacroRadar LaunchAgents. Keep data and logs.
set -euo pipefail
[[ $# -eq 0 ]] || { printf 'Usage: %s\n' "$0" >&2; exit 1; }
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$SCRIPT_DIR/install-darwin.sh" --uninstall
