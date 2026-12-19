#!/bin/sh
# Consistent copy of the Shield data: the SQLite database through its online backup API (safe while the server
# writes), plus keys, fonts and issued documents. Keeps 14 days in ./backups. Copy them off the VM too
# (an Oracle VM can be reclaimed): e.g. rclone to Google Drive, or scp to your machine.
set -e
cd "$(dirname "$0")"
stamp=$(date +%Y%m%d-%H%M)
tmp=backups/tmp-$stamp
mkdir -p "$tmp"
sudo docker compose exec -T shield python -c "
import sqlite3
src = sqlite3.connect('/data/db/shield.sqlite'); dst = sqlite3.connect('/data/backup-tmp.sqlite')
src.backup(dst); dst.close(); src.close()"
sudo mv data/backup-tmp.sqlite "$tmp/shield.sqlite"
# keys/ (signing and login pepper), tenants/ (documents, issued copies), fonts/; not the job scratch or uploads
sudo tar -C data --exclude=./db --exclude=./jobs --exclude=./uploads --exclude=./logs --exclude=./backups \
  -cf "$tmp/files.tar" .
sudo tar -C "$tmp" -czf "backups/shield-$stamp.tgz" shield.sqlite files.tar
sudo rm -rf "$tmp"
sudo chmod 600 "backups/shield-$stamp.tgz"
find backups -name 'shield-*.tgz' -mtime +14 -delete
echo "$(date) backups/shield-$stamp.tgz $(du -h backups/shield-$stamp.tgz | cut -f1)"
