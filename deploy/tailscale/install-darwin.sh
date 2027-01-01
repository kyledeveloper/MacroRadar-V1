#!/bin/bash
# Manage only MacroRadar's per-user LaunchAgents.
set -euo pipefail

fail() { printf 'Error: %s\n' "$*" >&2; exit 1; }
MODE="${1:---all}"
[[ $# -le 1 ]] || fail "usage: $0 [--all|--recover|--collector-only|--uninstall]"
case "$MODE" in
    --all) ROLES="collector loopback tailnet" ;;
    --recover) ROLES="collector loopback" ;;
    --collector-only) ROLES="collector" ;;
    --uninstall) ROLES="collector loopback tailnet" ;;
    *) fail "usage: $0 [--all|--recover|--collector-only|--uninstall]" ;;
esac
[[ "$(uname -s)" == Darwin ]] || fail "macOS required"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
BACKEND="$ROOT/backend"
STATIC="$ROOT/frontend/dist"
PYTHON="${PYTHON:-$(command -v python3.12 || command -v python3 || true)}"
[[ -x "$PYTHON" ]] || fail "Python not found; set PYTHON to the Python 3.12 executable"
[[ "$PYTHON" == /* ]] || PYTHON="$(cd "$(dirname "$PYTHON")" && pwd)/$(basename "$PYTHON")"
if [[ "$MODE" != --uninstall ]]; then
    "$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 12))' || fail "Python 3.12 or newer required"
fi
TAIL_LABEL="${RADAR_LABEL:-com.macroradar.tailnet-http}"
LOCAL_LABEL="com.macroradar.loopback-http"
COLLECT_LABEL="com.macroradar.collector"
[[ "$TAIL_LABEL" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || fail "invalid RADAR_LABEL"
[[ "$TAIL_LABEL" != "$LOCAL_LABEL" && "$TAIL_LABEL" != "$COLLECT_LABEL" ]] || fail "duplicate labels"
PLIST_DIR="$HOME/Library/LaunchAgents"
DOMAIN="gui/$(id -u)"
PORT="${RADAR_PORT:-8766}"
DATA="$("$PYTHON" -c 'import os,sys; print(os.path.abspath(os.path.expanduser(sys.argv[1])))' "${RADAR_DATA:-$BACKEND/var}")"
LOG="$DATA/logs"
ENV_FILE="${RADAR_COLLECTOR_ENV:-$HOME/.config/macroradar/collector.env}"
[[ "$ENV_FILE" == /* ]] || fail "RADAR_COLLECTOR_ENV must be absolute"

label_for() {
    case "$1" in
        collector) printf '%s' "$COLLECT_LABEL" ;;
        loopback) printf '%s' "$LOCAL_LABEL" ;;
        tailnet) printf '%s' "$TAIL_LABEL" ;;
    esac
}

# Check the on-disk definition and the loaded job's source before touching a label.
check_owner() {
    local role="$1" label="$2" path="$3" info
    if [[ -e "$path" ]]; then
        [[ ! -L "$path" ]] || fail "refusing symlink: $path"
        "$PYTHON" - "$path" "$label" "$BACKEND" "$role" <<'PY' || fail "unrecognized LaunchAgent: $path"
import plistlib, sys
path, label, backend, role = sys.argv[1:]
try:
    with open(path, "rb") as stream:
        job = plistlib.load(stream)
    args = job.get("ProgramArguments", [])
    expected = "collect" if role == "collector" else "serve"
    valid = (job.get("Label") == label and job.get("WorkingDirectory") == backend
             and len(args) >= 4 and args[1:3] == ["-m", "radar"]
             and (args[3] == expected or (args[3] == "--data" and len(args) >= 6 and args[5] == expected)))
    if role == "collector" and args[:2] == ["/bin/bash", "-c"]:
        valid = (job.get("Label") == label and job.get("WorkingDirectory") == backend
                 and len(args) >= 4 and args[3] == "macroradar-collector")
    sys.exit(0 if valid else 1)
except (OSError, ValueError, TypeError, plistlib.InvalidFileException):
    sys.exit(1)
PY
    fi
    if info="$(launchctl print "$DOMAIN/$label" 2>/dev/null)"; then
        [[ -f "$path" ]] || fail "loaded label has no owned plist: $label"
        printf '%s\n' "$info" | grep -Fq "path = $path" || fail "loaded label has a different source: $label"
    fi
}

# Preflight every selected label before making changes.
for role in $ROLES; do
    label="$(label_for "$role")"
    check_owner "$role" "$label" "$PLIST_DIR/$label.plist"
done

if [[ "$MODE" == --recover && -f "$PLIST_DIR/$TAIL_LABEL.plist" ]]; then
    check_owner tailnet "$TAIL_LABEL" "$PLIST_DIR/$TAIL_LABEL.plist"
    "$PYTHON" - "$PLIST_DIR/$TAIL_LABEL.plist" "$DATA" "$PORT" <<'PY' || fail "existing tailnet data/port differs; set RADAR_DATA and RADAR_PORT to match or use --all"
import os, plistlib, sys
with open(sys.argv[1], "rb") as stream:
    job = plistlib.load(stream)
args = job["ProgramArguments"]
data = job.get("EnvironmentVariables", {}).get("RADAR_DATA", "var")
if "--data" in args:
    data = args[args.index("--data") + 1]
if not os.path.isabs(data):
    data = os.path.join(job["WorkingDirectory"], data)
try:
    port = args[args.index("--port") + 1]
except (ValueError, IndexError):
    sys.exit(1)
sys.exit(0 if os.path.realpath(data) == os.path.realpath(sys.argv[2]) and port == sys.argv[3] else 1)
PY
fi

if [[ "$MODE" == --collector-only ]]; then
    for role in loopback tailnet; do
        label="$(label_for "$role")"
        path="$PLIST_DIR/$label.plist"
        [[ -f "$path" ]] || continue
        check_owner "$role" "$label" "$path"
        "$PYTHON" - "$path" "$DATA" <<'PY' || fail "existing HTTP data differs; set RADAR_DATA to match or use --all"
import os, plistlib, sys
with open(sys.argv[1], "rb") as stream:
    job = plistlib.load(stream)
args = job["ProgramArguments"]
data = job.get("EnvironmentVariables", {}).get("RADAR_DATA", "var")
if "--data" in args:
    data = args[args.index("--data") + 1]
if not os.path.isabs(data):
    data = os.path.join(job["WorkingDirectory"], data)
sys.exit(0 if os.path.realpath(data) == os.path.realpath(sys.argv[2]) else 1)
PY
    done
fi

if [[ "$MODE" == --uninstall ]]; then
    for role in $ROLES; do
        label="$(label_for "$role")"
        if launchctl print "$DOMAIN/$label" >/dev/null 2>&1; then
            launchctl bootout "$DOMAIN/$label" || fail "cannot stop $label"
        fi
        rm -f -- "$PLIST_DIR/$label.plist"
        printf 'Removed %s\n' "$label"
    done
    exit 0
fi

[[ "$PORT" =~ ^[0-9]{1,5}$ ]] && (( 10#$PORT >= 1 && 10#$PORT <= 65535 )) || fail "invalid RADAR_PORT"
PORT="$((10#$PORT))"
TS_IP=""
STATIC_ASSETS=""
if [[ "$MODE" == --all || "$MODE" == --recover ]]; then
    [[ -f "$STATIC/index.html" ]] || fail "missing frontend build: $STATIC/index.html"
    STATIC_ASSETS=$("$PYTHON" - "$STATIC" <<'PYASSETS'
from html.parser import HTMLParser
from pathlib import Path
import sys
from urllib.parse import urlsplit


class BuildAssets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = set()
        self.assets = set()

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "script":
            url = attrs.get("src")
            if url:
                self.scripts.add(url)
        elif tag == "link" and set((attrs.get("rel") or "").lower().split()) & {"stylesheet", "modulepreload"}:
            url = attrs.get("href")
        else:
            return
        if url:
            self.assets.add(url)


root = Path(sys.argv[1]).resolve()
parser = BuildAssets()
parser.feed((root / "index.html").read_text(encoding="utf-8"))
local_scripts = set()
paths = set()
for url in sorted(parser.assets):
    parsed = urlsplit(url)
    if parsed.scheme or parsed.netloc:
        continue
    path = "/" + parsed.path.removeprefix("./").lstrip("/")
    asset = (root / path[1:]).resolve()
    if (not path.startswith("/assets/") or not asset.is_relative_to(root / "assets")
            or not asset.is_file() or not asset.stat().st_size):
        sys.exit(f"missing or invalid frontend asset: {path}")
    paths.add(path)
    if url in parser.scripts:
        local_scripts.add(path)
if not local_scripts:
    sys.exit("missing frontend entry script in index.html")
print("\n".join(sorted(paths)))
PYASSETS
    ) || fail "incomplete frontend build: $STATIC"
fi

check_http_site() {
    local origin="$1" asset
    curl -fsS --max-time 2 "$origin/api/v1/macro" >/dev/null 2>&1 || return 1
    curl -fsS --max-time 2 "$origin/" >/dev/null 2>&1 || return 1
    while IFS= read -r asset; do
        curl -fsS --max-time 2 "$origin$asset" >/dev/null 2>&1 || return 1
    done <<< "$STATIC_ASSETS"
}

if [[ "$MODE" == --all ]]; then
    command -v tailscale >/dev/null || fail "tailscale CLI not found; use --recover for local services"
    TS_IP="${RADAR_TS_IP:-$(tailscale ip -4 2>/dev/null | head -n 1 || true)}"
    "$PYTHON" - "$TS_IP" <<'PY' || fail "no valid Tailscale IPv4 address"
import ipaddress, sys
try:
    valid = ipaddress.IPv4Address(sys.argv[1]) in ipaddress.IPv4Network("100.64.0.0/10")
except ValueError:
    valid = False
sys.exit(0 if valid else 1)
PY
fi
if [[ -e "$ENV_FILE" ]]; then
    [[ -f "$ENV_FILE" && ! -L "$ENV_FILE" && -O "$ENV_FILE" ]] || fail "collector env must be a regular file owned by you"
    [[ "$(stat -f %Lp "$ENV_FILE")" =~ ^(400|600)$ ]] || fail "collector env must have mode 400 or 600"
fi
mkdir -p "$PLIST_DIR" "$LOG"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/macroradar.XXXXXX")"
changed=()
rollback() {
    local result=$? label path index failed=0
    trap - EXIT
    if (( result != 0 )); then
        for ((index=${#changed[@]}-1; index>=0; index--)); do
            label="${changed[index]}"
            path="$PLIST_DIR/$label.plist"
            if launchctl print "$DOMAIN/$label" >/dev/null 2>&1; then
                launchctl bootout "$DOMAIN/$label" || { printf 'Rollback could not stop %s\n' "$label" >&2; failed=1; }
            fi
            if [[ -f "$TMP/$label.previous" ]]; then
                cp -p "$TMP/$label.previous" "$path" || { printf 'Rollback could not restore %s\n' "$path" >&2; failed=1; continue; }
            else
                rm -f -- "$path"
            fi
            if [[ -f "$TMP/$label.loaded" ]]; then
                launchctl bootstrap "$DOMAIN" "$path" || { printf 'Rollback could not reload %s\n' "$label" >&2; failed=1; }
            elif [[ -f "$TMP/$label.disabled" ]]; then
                launchctl disable "$DOMAIN/$label" || { printf 'Rollback could not disable %s\n' "$label" >&2; failed=1; }
            fi
        done
    fi
    if (( failed )); then
        printf 'LaunchAgent backups kept in %s\n' "$TMP" >&2
    else
        rm -rf -- "$TMP"
    fi
    exit "$result"
}
trap rollback EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

for role in $ROLES; do
    label="$(label_for "$role")"
    "$PYTHON" - "$TMP/$label.plist" "$label" "$role" "$PYTHON" "$BACKEND" "$STATIC" "$DATA" "$TS_IP" "$PORT" "$LOG" "$ENV_FILE" <<'PY'
import plistlib, sys
(path, label, role, python, backend, static, data, tail_ip, port, logs, env_file) = sys.argv[1:]
if role == "collector":
    # Read an optional private shell environment at runtime. Never put secrets in the plist.
    script = """set -e
if [[ -e "$1" ]]; then
    [[ -f "$1" && ! -L "$1" && -O "$1" ]] || { echo 'Unsafe collector env file' >&2; exit 1; }
    [[ "$(/usr/bin/stat -f %Lp "$1")" =~ ^(400|600)$ ]] || { echo 'Unsafe collector env permissions' >&2; exit 1; }
    set -a
    source "$1"
    set +a
fi
exec "$2" -m radar --data "$3" collect --recover-history
"""
    args = ["/bin/bash", "-c", script, "macroradar-collector", env_file, python, data]
else:
    host = "127.0.0.1" if role == "loopback" else tail_ip
    args = [python, "-m", "radar", "--data", data, "serve", "--mode", "live",
            "--static", static, "--host", host, "--port", port]
job = {
    "Label": label, "ProgramArguments": args, "WorkingDirectory": backend,
    "EnvironmentVariables": {"RADAR_DATA": data, "PYTHONUNBUFFERED": "1",
                              "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"},
    "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 10,
    "ProcessType": "Background",
    "StandardOutPath": logs + "/" + role + ".out.log",
    "StandardErrorPath": logs + "/" + role + ".err.log",
}
if role == "collector":
    job["ExitTimeOut"] = 30
with open(path, "wb") as stream:
    plistlib.dump(job, stream)
PY
done

check_endpoint() {
    "$PYTHON" - "$1" "$PORT" "$2" <<'PYCHECK'
import plistlib, socket, sys
host, port, previous = sys.argv[1:]
if previous:
    with open(previous, "rb") as stream:
        args = plistlib.load(stream)["ProgramArguments"]
    if ("--host" in args and args[args.index("--host") + 1] == host
            and "--port" in args and args[args.index("--port") + 1] == port):
        sys.exit(0)
with socket.socket() as sock:
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, int(port)))
PYCHECK
}

# Check changed and new endpoints before stopping any existing service.
disabled="$(launchctl print-disabled "$DOMAIN" 2>/dev/null || true)"
for role in $ROLES; do
    label="$(label_for "$role")"
    path="$PLIST_DIR/$label.plist"
    if [[ -f "$path" ]]; then
        cp -p "$path" "$TMP/$label.previous"
    fi
    if launchctl print "$DOMAIN/$label" >/dev/null 2>&1; then
        touch "$TMP/$label.loaded"
    fi
    if [[ "$disabled" == *"\"$label\" => disabled"* || "$disabled" == *"\"$label\" => true"* ]]; then
        touch "$TMP/$label.disabled"
    fi
    [[ "$role" != collector ]] || continue
    host="127.0.0.1"
    [[ "$role" != tailnet ]] || host="$TS_IP"
    previous=""
    [[ ! -f "$TMP/$label.loaded" ]] || previous="$TMP/$label.previous"
    check_endpoint "$host" "$previous" || fail "$host:$PORT is unavailable"
done

for role in $ROLES; do
    label="$(label_for "$role")"
    path="$PLIST_DIR/$label.plist"
    if [[ -f "$TMP/$label.loaded" ]]; then
        launchctl bootout "$DOMAIN/$label" || fail "cannot stop $label"
    fi
    changed+=("$label")
    host="127.0.0.1"
    [[ "$role" != tailnet ]] || host="$TS_IP"
    if [[ "$role" != collector ]]; then
        check_endpoint "$host" "" || fail "$host:$PORT is unavailable"
    fi
    chmod 644 "$TMP/$label.plist"
    mv -f -- "$TMP/$label.plist" "$path"
    launchctl enable "$DOMAIN/$label" || fail "cannot enable $label"
    launchctl bootstrap "$DOMAIN" "$path" || fail "bootstrap failed for $label; inspect $LOG/$role.err.log"
    if [[ "$role" != collector ]]; then
        ready=0
        for _ in {1..40}; do
            if check_http_site "http://$host:$PORT"; then
                ready=1
                break
            fi
            sleep 0.5
        done
        (( ready )) || fail "$label did not become healthy; inspect $LOG/$role.err.log"
        printf '%s: http://%s:%s/\n' "$label" "$host" "$PORT"
    else
        sleep 1
        info="$(launchctl print "$DOMAIN/$label" 2>/dev/null)" || fail "collector not loaded"
        printf '%s\n' "$info" | grep -Fq 'state = running' || fail "collector not running; inspect $LOG/collector.err.log"
        printf '%s running (default full collection, 900s between passes)\n' "$label"
    fi
done
printf 'Data: %s\nLogs: %s\n' "$DATA" "$LOG"
