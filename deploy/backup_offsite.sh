#!/usr/bin/env bash
# Đẩy bản sao lưu hằng ngày sang kho lưu trữ ngoài (Google Drive / Cloudflare R2 / S3 / Backblaze) bằng rclone.
# Yêu cầu: đã chạy `rclone config` tạo remote (vd tên `gdrive`).
# Gắn cron chạy 03:30 sáng giờ VN (20:30 UTC):
#   30 20 * * * /opt/socialhub/deploy/backup_offsite.sh gdrive:socialhub-backups >> /var/log/socialhub-backup.log 2>&1

set -euo pipefail
DEST="${1:-}"
if [ -z "$DEST" ]; then
  echo "Cách dùng: bash backup_offsite.sh <rclone-remote>:<thu-muc>"
  exit 1
fi
rclone sync /opt/socialhub/data/backups "$DEST" --transfers 2 --checkers 4
echo "[$(date -Is)] Đã đồng bộ backup lên $DEST"
