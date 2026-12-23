#!/usr/bin/env bash
set -euo pipefail

# Автоустановка бота Pystak Shop на Ubuntu / Debian VPS (24/7 через systemd)
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICE_NAME="pystak-bot"

echo ">>> [1/5] Установка системных пакетов..."
sudo apt-get update -y
sudo apt-get install -y python3 python3-venv python3-pip curl unzip

echo ">>> [2/5] Скачивание Xray-core для Linux..."
mkdir -p "$APP_DIR/bin"
ARCH="$(uname -m)"
if [ "$ARCH" = "aarch64" ] || [ "$ARCH" = "arm64" ]; then
    XRAY_ASSET="Xray-linux-arm64-v8a.zip"
else
    XRAY_ASSET="Xray-linux-64.zip"
fi
XRAY_URL="https://github.com/XTLS/Xray-core/releases/latest/download/${XRAY_ASSET}"
curl -fsSL "$XRAY_URL" -o "$APP_DIR/bin/xray.zip"
unzip -o "$APP_DIR/bin/xray.zip" xray -d "$APP_DIR/bin"
rm -f "$APP_DIR/bin/xray.zip"
chmod +x "$APP_DIR/bin/xray"
"$APP_DIR/bin/xray" version

echo ">>> [3/5] Настройка Python venv и зависимостей..."
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade pip
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"

echo ">>> [4/5] Проверка .env..."
if [ ! -f "$APP_DIR/.env" ]; then
    cp "$APP_DIR/.env.example" "$APP_DIR/.env"
    echo "⚠️  Создан файл $APP_DIR/.env — заполните BOT_TOKEN и ADMIN_ID перед запуском!"
fi

echo ">>> [5/5] Создание systemd-сервиса ($SERVICE_NAME)..."
sudo tee "/etc/systemd/system/${SERVICE_NAME}.service" > /dev/null <<EOF
[Unit]
Description=Pystak Shop Telegram Bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$(whoami)
WorkingDirectory=${APP_DIR}
ExecStart=${APP_DIR}/.venv/bin/python ${APP_DIR}/main.py
Restart=always
RestartSec=5
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable "${SERVICE_NAME}"
sudo systemctl restart "${SERVICE_NAME}"

echo ""
echo "✅ Бот установлен и запущен в фоне 24/7!"
echo "Полезные команды:"
echo "  Статус:       sudo systemctl status ${SERVICE_NAME}"
echo "  Логи:         journalctl -u ${SERVICE_NAME} -f"
echo "  Перезапуск:   sudo systemctl restart ${SERVICE_NAME}"
echo "  Остановка:    sudo systemctl stop ${SERVICE_NAME}"
