#!/bin/sh
# Run on the server (Ubuntu 22.04 / 24.04, arm64 or amd64), in the folder where shield-oracle.tgz was unpacked:
#   sh install.sh
# Installs Docker, adds swap, builds and starts Shield, and schedules a daily backup.
# Safe to run again (an update: unpack the new bundle over this folder, rerun).
set -e
cd "$(dirname "$0")"

if [ ! -f .env ]; then
  cp env.example .env
  echo "Chưa có .env: đã tạo từ env.example. Chạy cục bộ thì để trống; chạy công khai thì điền SHIELD_PUBLIC_HOST, TUNNEL_TOKEN và khoá gửi mail, rồi chạy lại."
  exit 1
fi
# Missing secrets do not stop the build: Shield starts without the tunnel (not public yet)
# and without mail (sign-in answers "mail unavailable") until they are filled in and this is rerun.
PROFILE=""
if grep -q '^TUNNEL_TOKEN=.\+' .env; then
  PROFILE="--profile tunnel"
else
  echo "Chưa có TUNNEL_TOKEN: chỉ chạy Shield trên máy này (http://127.0.0.1:8766/shield/)."
fi
grep -Eq '^(RESEND_API_KEY|BREVO_API_KEY)=.+' .env || echo "Chưa có RESEND_API_KEY/BREVO_API_KEY: đăng nhập email sẽ chưa gửi được mã."
chmod 600 .env

if ! command -v docker >/dev/null 2>&1; then
  echo "== Cài Docker"
  sudo apt-get update
  sudo apt-get install -y ca-certificates curl
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER" || true
fi

# A 2 GB swap file: a burst of jobs slows down instead of being killed (Oracle images ship without swap)
if [ "$(swapon --show | wc -l)" -eq 0 ]; then
  echo "== Tạo swap 2 GB"
  sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi

mkdir -p data backups
sudo chown -R 10001 data            # the container's user

echo "== Dựng và chạy Shield (lần đầu mất 5-10 phút: tải Chromium)"
sudo docker compose $PROFILE up -d --build

# daily backup at 03:17 server time, 14 days kept
CRON="17 3 * * * cd $(pwd) && sh backup.sh >> backups/backup.log 2>&1"
( crontab -l 2>/dev/null | grep -v 'shield.*backup.sh' ; echo "$CRON # shield backup.sh" ) | crontab -

echo "== Chờ máy chủ sẵn sàng"
i=0
until sudo docker compose exec -T shield python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8766/healthz', timeout=3)" 2>/dev/null; do
  i=$((i+1)); [ $i -gt 60 ] && { echo "Shield chưa lên sau 5 phút: sudo docker compose logs shield"; exit 1; }
  sleep 5
done
echo "Xong. Mở https://$(grep '^SHIELD_PUBLIC_HOST=' .env | cut -d= -f2)/shield/"
