#!/usr/bin/env bash
# Cài đặt SocialHub lên VPS Ubuntu 22.04/24.04 với HTTPS tự động (Caddy + Let's Encrypt), ffmpeg, systemd & UFW firewall.
# Cách chạy (trên VPS, với quyền root/sudo):
#   sudo bash deploy/install_vps.sh app.tenmien.vn

set -euo pipefail

DOMAIN="${1:-}"
if [ -z "$DOMAIN" ]; then
  echo "Cách dùng: sudo bash deploy/install_vps.sh <ten-mien-cua-ban>"
  echo "Ví dụ:     sudo bash deploy/install_vps.sh app.socialhub.vn"
  exit 1
fi

APP_DIR="/opt/socialhub"
APP_USER="socialhub"

echo "== 1/6. Cài gói hệ thống (Python, ffmpeg, Caddy, UFW) =="
apt-get update -y
apt-get install -y python3 python3-venv python3-pip git ffmpeg curl ufw debian-keyring debian-archive-keyring apt-transport-https

if ! command -v caddy >/dev/null 2>&1; then
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | tee /etc/apt/sources.list.d/caddy-stable.list >/dev/null
  apt-get update -y
  apt-get install -y caddy
fi

echo "== 2/6. Tạo người dùng hệ thống & đồng bộ mã nguồn vào $APP_DIR =="
id -u "$APP_USER" >/dev/null 2>&1 || useradd --system --create-home --shell /bin/bash "$APP_USER"
mkdir -p "$APP_DIR"
SRC_DIR="$(cd "$(dirname "$0")/.." && pwd)"
if [ "$SRC_DIR" != "$APP_DIR" ]; then
  cp -a "$SRC_DIR"/. "$APP_DIR"/
fi
chown -R "$APP_USER:$APP_USER" "$APP_DIR"

echo "== 3/6. Tạo môi trường Python & cài thư viện =="
sudo -u "$APP_USER" python3 -m venv "$APP_DIR/.venv"
sudo -u "$APP_USER" "$APP_DIR/.venv/bin/pip" install --upgrade pip
sudo -u "$APP_USER" "$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"

echo "== 4/6. Tạo file .env mặc định nếu chưa có =="
if [ ! -f "$APP_DIR/.env" ]; then
  cp "$APP_DIR/.env.example" "$APP_DIR/.env"
  sed -i "s|^HOST=.*|HOST=127.0.0.1|" "$APP_DIR/.env"
  sed -i "s|^PORT=.*|PORT=8800|" "$APP_DIR/.env"
  sed -i "s|^PUBLIC_URL=.*|PUBLIC_URL=https://${DOMAIN}|" "$APP_DIR/.env"
  chown "$APP_USER:$APP_USER" "$APP_DIR/.env"
  chmod 600 "$APP_DIR/.env"
fi

echo "== 5/6. Cấu hình systemd & Caddy HTTPS cho ${DOMAIN} =="
cp "$APP_DIR/deploy/socialhub.service" /etc/systemd/system/socialhub.service
systemctl daemon-reload
systemctl enable --now socialhub

mkdir -p /var/log/caddy
sed "s|app\.tenmien\.vn|${DOMAIN}|g" "$APP_DIR/deploy/Caddyfile" > /etc/caddy/Caddyfile
systemctl enable --now caddy
systemctl reload caddy

echo "== 6/6. Cấu hình tường lửa UFW (chỉ mở 22, 80, 443) =="
ufw allow OpenSSH
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable

sleep 3
echo "== Kiểm tra sức khỏe dịch vụ =="
curl -fsS http://127.0.0.1:8800/healthz || true
echo ""
echo "HOÀN TẤT! Mở https://${DOMAIN} để tạo tài khoản quản trị đầu tiên."
echo "Bước tiếp theo: sửa $APP_DIR/.env để điền API keys (Claude, ElevenLabs, Veo, PayOS, SMTP, OAuth) rồi chạy: sudo systemctl restart socialhub"
