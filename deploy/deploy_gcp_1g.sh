#!/bin/bash
set -euo pipefail

APP_DIR="/opt/krx-breadth-monitor"
SERVICE_NAME="krx-breadth"
LISTEN_PORT="${LISTEN_PORT:-8080}"

if [ "${EUID}" -ne 0 ]; then
  echo "[ERROR] Please run with sudo"
  exit 1
fi

echo "[INFO] 1) Configuring 1GB swapfile for 1GB RAM stability..."
if [ ! -f /swapfile ]; then
  fallocate -l 1G /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=1024
  chmod 600 /swapfile
  mkswap /swapfile >/dev/null
  swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  sysctl -w vm.swappiness=10 >/dev/null
  echo 'vm.swappiness=10' > /etc/sysctl.d/99-krx-breadth-swap.conf
  echo "[OK] 1GB swapfile active"
fi

echo "[INFO] 2) Installing python3-venv and sqlite3 (skipping nginx for Cloudflare Tunnel)..."
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv sqlite3

mkdir -p "${APP_DIR}/data/archive" "${APP_DIR}/config"

echo "[INFO] 3) Installing runtime-only Python packages (no pandas/pytest/ruff)..."
if [ ! -x "${APP_DIR}/.venv/bin/python" ]; then
  python3 -m venv "${APP_DIR}/.venv"
fi
"${APP_DIR}/.venv/bin/pip" install --upgrade pip -q
"${APP_DIR}/.venv/bin/pip" install -q \
  fastapi==0.165.2 \
  holidays==0.111 \
  httpx==0.29.0 \
  pyyaml==6.0.4 \
  uvicorn==0.55.0

echo "[INFO] 4) Setting server.yaml port=${LISTEN_PORT}..."
"${APP_DIR}/.venv/bin/python" - << PYEOF
from pathlib import Path
import yaml

srv_path = Path("${APP_DIR}/config/server.yaml")
srv = yaml.safe_load(srv_path.read_text(encoding="utf-8"))
srv["host"] = "127.0.0.1"
srv["port"] = int("${LISTEN_PORT}")
srv_path.write_text(yaml.safe_dump(srv, sort_keys=False, allow_unicode=True), encoding="utf-8")
PYEOF

echo "[INFO] 5) Locking down directory and secret permissions..."
chown -R www-data:www-data "${APP_DIR}/data" "${APP_DIR}/config"
chmod 750 "${APP_DIR}/data" "${APP_DIR}/config"
if [ -f "${APP_DIR}/config/auth.secret.json" ]; then
  chmod 600 "${APP_DIR}/config/auth.secret.json"
fi

echo "[INFO] 6) Capping journald usage to 50M..."
mkdir -p /etc/systemd/journald.conf.d
cat > /etc/systemd/journald.conf.d/krx-breadth.conf << 'EOF'
[Journal]
SystemMaxUse=50M
EOF
systemctl restart systemd-journald || true

echo "[INFO] 7) Installing and enabling systemd unit ${SERVICE_NAME}..."
cp "${APP_DIR}/deploy/krx-breadth.service" "/etc/systemd/system/${SERVICE_NAME}.service"
systemctl daemon-reload
systemctl enable "${SERVICE_NAME}"
systemctl restart "${SERVICE_NAME}"
sleep 2
systemctl is-active "${SERVICE_NAME}"
echo "[OK] Deployed ${SERVICE_NAME} on 127.0.0.1:${LISTEN_PORT}"
