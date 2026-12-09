#!/usr/bin/env bash
# Install a boot-time service as the current OMX user, not as root.
set -euo pipefail

if [[ "$(id -u)" -eq 0 ]]; then
    echo "Run this script as the non-root user who runs OMX (without sudo)." >&2
    exit 1
fi

app_dir="$(cd -- "$(dirname -- "$0")/.." && pwd -P)"
scan_root="$(realpath -m -- "${1:-$HOME/work}")"
port="${2:-8765}"
username="$(id -un)"
python="$(command -v python3)"
unit_name="omx-monitor.service"
public_origin="${3:-}"

if [[ ! "$port" =~ ^[0-9]{1,5}$ ]] || (( 10#$port < 1 || 10#$port > 65535 )); then
    echo "Invalid TCP port: $port" >&2
    exit 1
fi
port="$((10#$port))"
if [[ ! -d "$scan_root" ]]; then
    echo "Project directory does not exist: $scan_root" >&2
    exit 1
fi
# Reject paths with systemd quoting/specifier characters rather than interpolate unsafe syntax.
for value in "$app_dir" "$scan_root" "$python" "$username"; do
    if [[ ! "$value" =~ ^[a-zA-Z0-9_./@-]+$ ]]; then
        echo "Unsupported character in service path or username: $value" >&2
        exit 1
    fi
done

"$python" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || {
    echo "Python 3.10+ is required." >&2
    exit 1
}
command -v systemctl >/dev/null
command -v sudo >/dev/null

# Set credentials once; preserve them on every subsequent installation.
if [[ -n "$public_origin" ]]; then
    (cd -- "$app_dir" && "$python" -m monitor.access "$public_origin" --username admin --ensure)
else
    (cd -- "$app_dir" && "$python" -m monitor.access --username admin --ensure)
fi

unit="$(mktemp)"
trap 'rm -f -- "$unit"' EXIT

cat > "$unit" <<EOF
[Unit]
Description=OMX Agent Monitor
After=network.target

[Service]
Type=simple
User=$username
WorkingDirectory=$app_dir
ExecStart=$python $app_dir/server.py --root $scan_root --port $port
Environment=PYTHONUNBUFFERED=1
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
UMask=0077

[Install]
WantedBy=multi-user.target
EOF

sudo install -o root -g root -m 0644 "$unit" "/etc/systemd/system/$unit_name"
sudo systemctl daemon-reload
sudo systemctl enable "$unit_name"
sudo systemctl restart "$unit_name"
systemctl status "$unit_name" --no-pager
echo "Monitor: http://127.0.0.1:$port"
