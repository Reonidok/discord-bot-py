#!/usr/bin/env bash
set -e

SERVICE_NAME="discord-bot"
WORKDIR="$(pwd)"
USER_NAME="$(whoami)"

echo "▶ Installing Discord bot as systemd service"
echo "▶ User: $USER_NAME"
echo "▶ Directory: $WORKDIR"

# --- TOKEN ---
if [ -z "$DISCORD_TOKEN" ]; then
  echo "❌ DISCORD_TOKEN is not set"
  echo "Run:"
  echo "export DISCORD_TOKEN=YOUR_TOKEN"
  exit 1
fi

# --- Python ---
if ! command -v python3 >/dev/null; then
  echo "❌ python3 not found"
  exit 1
fi

# --- venv ---
if [ ! -d "venv" ]; then
  echo "▶ Creating virtual environment"
  python3 -m venv venv
fi

echo "▶ Installing dependencies"
./venv/bin/pip install --upgrade pip
./venv/bin/pip install -r requirements.txt

# --- systemd service ---
SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}.service"

echo "▶ Creating systemd service"

sudo tee "$SERVICE_FILE" > /dev/null <<EOF
[Unit]
Description=Discord Translation Bot
After=network.target

[Service]
Type=simple
User=$USER_NAME
WorkingDirectory=$WORKDIR
Environment=DISCORD_TOKEN=$DISCORD_TOKEN
ExecStart=$WORKDIR/venv/bin/python app.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

# --- enable & start ---
echo "▶ Reloading systemd"
sudo systemctl daemon-reload

echo "▶ Enabling service"
sudo systemctl enable $SERVICE_NAME

echo "▶ Starting service"
sudo systemctl restart $SERVICE_NAME

echo "✅ Installation complete!"
echo "▶ Check status with:"
echo "systemctl status $SERVICE_NAME"