#!/usr/bin/env bash
set -e

SERVICE_NAME="discord-bot"
WORKDIR="$(pwd)"
USER_NAME="$(whoami)"

echo "▶ Installing Discord bot as systemd service"
echo "▶ User: $USER_NAME"
echo "▶ Directory: $WORKDIR"

# --- TOKEN / .env ---
# The service reads config via EnvironmentFile=.env (no token baked into the unit).
ENV_FILE="$WORKDIR/.env"

if [ -n "$DISCORD_TOKEN" ]; then
  if grep -qs '^DISCORD_TOKEN=' "$ENV_FILE"; then
    echo "▶ Updating DISCORD_TOKEN in .env"
    sed -i "s|^DISCORD_TOKEN=.*|DISCORD_TOKEN=$DISCORD_TOKEN|" "$ENV_FILE"
  else
    echo "▶ Writing DISCORD_TOKEN to .env"
    printf 'DISCORD_TOKEN=%s\n' "$DISCORD_TOKEN" >> "$ENV_FILE"
  fi
elif ! grep -qs '^DISCORD_TOKEN=..' "$ENV_FILE"; then
  echo "❌ DISCORD_TOKEN is not set and $ENV_FILE has no DISCORD_TOKEN"
  echo "Either:"
  echo "  export DISCORD_TOKEN=YOUR_TOKEN   # install.sh will write it into .env"
  echo "or put DISCORD_TOKEN=YOUR_TOKEN into $ENV_FILE yourself"
  exit 1
fi
chmod 600 "$ENV_FILE"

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
EnvironmentFile=$ENV_FILE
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