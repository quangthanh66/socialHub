#!/usr/bin/env bash
# Cập nhật SocialHub trên VPS an toàn: sao lưu DB -> kéo code mới -> cài thư viện -> restart -> kiểm tra /api/health.
set -euo pipefail

APP_DIR="/opt/socialhub"
APP_USER="socialhub"

cd "$APP_DIR"
echo "== 1/4. Sao lưu dữ liệu trước khi cập nhật =="
sudo -u "$APP_USER" "$APP_DIR/.venv/bin/python" -c "from app import backup; print(backup.run_backup('truoc-cap-nhat'))"

echo "== 2/4. Kéo mã nguồn mới nhất =="
sudo -u "$APP_USER" git pull --ff-only

echo "== 3/4. Cập nhật thư viện Python =="
sudo -u "$APP_USER" "$APP_DIR/.venv/bin/pip" install -r requirements.txt

echo "== 4/4. Khởi động lại & kiểm tra sức khỏe =="
systemctl restart socialhub
sleep 3
curl -fsS http://127.0.0.1:8800/healthz
echo ""
echo "Cập nhật thành công!"
