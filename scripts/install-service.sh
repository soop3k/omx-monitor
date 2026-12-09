#!/usr/bin/env bash
# Install or update OMX Monitor as a systemd service.
set -euo pipefail

APP_DIR="$(cd -- "$(dirname -- "$0")/.." && pwd -P)"
SCAN_ROOT="$(realpath -m -- "${1:-$HOME/work}")"
PORT="${2:-8765}"
PUBLIC_URL="${3:-}"
SERVICE="omx-monitor.service"
RUN_USER="$(id -un)"

if (( EUID == 0 )); then
    echo "Run as your OMX user, without sudo." >&2
    exit 1
fi

if [[ ! -d "$SCAN_ROOT" ]]; then
    echo "Project directory does not exist: $SCAN_ROOT" >&2
    exit 1
fi

if [[ ! "$PORT" =~ ^[0-9]{1,5}$ ]] || (( 10#$PORT < 1 || 10#$PORT > 65535 )); then
    echo "Invalid port: $PORT" >&2
    exit 1
fi
PORT="$((10#$PORT))"

PYTHON="$(command -v python3)"
"$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 10))' || {
    echo "Python 3.10+ is required." >&2
    exit 1
}

# These values are written directly into a systemd unit.
for value in "$APP_DIR" "$SCAN_ROOT" "$PYTHON" "$RUN_USER"; do
    if [[ ! "$value" =~ ^[a-zA-Z0-9_./@-]+$ ]]; then
        echo "Unsupported service path or username: $value" >&2
        exit 1
    fi
done

configure_login() {
    cd -- "$APP_DIR"
    local args=(--ensure)
    if [[ -n "$PUBLIC_URL" ]]; then
        args+=("$PUBLIC_URL")
    fi
    "$PYTHON" -m monitor.access "${args[@]}"
}

install_service() {
    local unit
    unit="$(mktemp)"
    trap 'rm -f -- "$unit"' RETURN

    cat > "$unit" <<EOF
[Unit]
Description=OMX Agent Monitor
After=network.target

[Service]
Type=simple
User=$RUN_USER
WorkingDirectory=$APP_DIR
ExecStart=$PYTHON $APP_DIR/server.py --root $SCAN_ROOT --port $PORT
Environment=PYTHONUNBUFFERED=1
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
UMask=0077

[Install]
WantedBy=multi-user.target
EOF

    sudo install -m 0644 "$unit" "/etc/systemd/system/$SERVICE"
    sudo systemctl daemon-reload
    sudo systemctl enable "$SERVICE"
    sudo systemctl restart "$SERVICE"
    rm -f -- "$unit"
    trap - RETURN
}

configure_login
install_service
systemctl status "$SERVICE" --no-pager
