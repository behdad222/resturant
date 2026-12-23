#!/usr/bin/env bash

set -Eeuo pipefail

# ==========================================
# Hiran Telegram Menu Bot — Linux VPS Setup
# Installs Python venv + systemd service
# ==========================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICE_NAME="${SERVICE_NAME:-hiran-menu-bot}"
VENV_DIR="${VENV_DIR:-$SCRIPT_DIR/.venv}"
RUN_USER="${RUN_USER:-$(id -un)}"

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

log()   { echo -e "${GREEN}[INFO]${NC} $1"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $1"; }
error() { echo -e "${RED}[ERROR]${NC} $1"; }

for cmd in python3 git; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
        error "$cmd is required but not installed."
        exit 1
    fi
done

if [ ! -f "$SCRIPT_DIR/.env" ]; then
    cp "$SCRIPT_DIR/.env.example" "$SCRIPT_DIR/.env"
    chmod 600 "$SCRIPT_DIR/.env"
    warn "Created $SCRIPT_DIR/.env from .env.example."
    warn "Please edit $SCRIPT_DIR/.env with your TELEGRAM_BOT_TOKEN, ADMIN_USER_IDS, and GITHUB_TOKEN, then re-run this script."
    exit 1
fi

chmod 600 "$SCRIPT_DIR/.env"

log "Creating Python virtual environment at $VENV_DIR..."
python3 -m venv "$VENV_DIR"

log "Installing Python dependencies..."
"$VENV_DIR/bin/pip" install --upgrade pip
"$VENV_DIR/bin/pip" install -r "$SCRIPT_DIR/requirements.txt"

SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}.service"

log "Writing systemd service to $SERVICE_FILE..."
UNIT_CONTENT="[Unit]
Description=Hiran Restaurant Menu Availability Telegram Bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${RUN_USER}
WorkingDirectory=${SCRIPT_DIR}
ExecStart=${VENV_DIR}/bin/python -u ${SCRIPT_DIR}/bot.py
Restart=always
RestartSec=5
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
"

if [ "$(id -u)" -eq 0 ]; then
    printf '%s' "$UNIT_CONTENT" > "$SERVICE_FILE"
    systemctl daemon-reload
    systemctl enable "$SERVICE_NAME"
    systemctl restart "$SERVICE_NAME"
    log "Service $SERVICE_NAME started!"
    systemctl --no-pager --full status "$SERVICE_NAME" || true
elif command -v sudo >/dev/null 2>&1; then
    printf '%s' "$UNIT_CONTENT" | sudo tee "$SERVICE_FILE" >/dev/null
    sudo systemctl daemon-reload
    sudo systemctl enable "$SERVICE_NAME"
    sudo systemctl restart "$SERVICE_NAME"
    log "Service $SERVICE_NAME started!"
    sudo systemctl --no-pager --full status "$SERVICE_NAME" || true
else
    warn "Not root and sudo not found. Run manually with:"
    echo "  $VENV_DIR/bin/python $SCRIPT_DIR/bot.py"
fi

echo
log "Logs command: journalctl -u ${SERVICE_NAME} -f"
