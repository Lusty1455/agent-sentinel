#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UI_CRATE="${REPO_DIR}/agent-sentinel-ui"
BIN_TARGET="${UI_CRATE}/target/release/agent-sentinel-ui"
BIN_LINK="$HOME/.local/bin/agent-sentinel-ui"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/agent-sentinel"
SERVICE_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
DAEMON_UNIT_DST="${SERVICE_DIR}/agent-sentineld.service"
UI_UNIT_DST="${SERVICE_DIR}/agent-sentinel-ui.service"
BRIDGE_SRC="${REPO_DIR}/scripts/agent-sentinel-bridge.py"
BRIDGE_DST="$HOME/.local/bin/agent-sentinel-bridge.py"

echo "[1/4] Building agent-sentinel-ui (release)..."
cargo build --release --manifest-path "${UI_CRATE}/Cargo.toml"

echo "[2/4] Installing binaries, assets, and bridge script..."
mkdir -p "$(dirname "$BIN_LINK")" "$DATA_DIR" "$SERVICE_DIR"
ln -sfn "$BIN_TARGET" "$BIN_LINK"
ln -sfn "$BRIDGE_SRC" "$BRIDGE_DST"
ln -sfn "${REPO_DIR}/assets" "${DATA_DIR}/assets"
ln -sfn "${REPO_DIR}/daemon" "${DATA_DIR}/daemon"

echo "[3/4] Installing systemd user services..."
cat > "$DAEMON_UNIT_DST" <<EOF
[Unit]
Description=Agent Sentinel Linux Session Daemon
PartOf=graphical-session.target
After=graphical-session.target
Requisite=graphical-session.target

[Service]
Type=simple
WorkingDirectory=${REPO_DIR}/daemon
ExecStart=/usr/bin/python3 -m agent_sentinel.server
Restart=on-failure
RestartSec=3

[Install]
WantedBy=graphical-session.target
EOF

cat > "$UI_UNIT_DST" <<EOF
[Unit]
Description=Agent Sentinel Independent Wayland Overlay UI
PartOf=graphical-session.target
After=graphical-session.target agent-sentineld.service
Requisite=graphical-session.target

[Service]
Type=simple
Environment=AGENT_SENTINEL_ASSETS_DIR=${REPO_DIR}/assets
ExecStart=${BIN_LINK} run
Restart=on-failure
RestartSec=2

[Install]
WantedBy=graphical-session.target
EOF

echo "[4/4] Enabling and restarting agent-sentineld & agent-sentinel-ui..."
systemctl --user daemon-reload
systemctl --user enable --now agent-sentineld.service agent-sentinel-ui.service
systemctl --user restart agent-sentineld.service agent-sentinel-ui.service

echo "[OK] Agent Sentinel (v0.1.0-beta) installed and active."
