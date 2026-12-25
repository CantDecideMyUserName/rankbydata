#!/usr/bin/env bash
# backup.sh [label]
set -euo pipefail
# shellcheck source=deploy/lib.sh
. "$(dirname "$(readlink -f "$0")")/lib.sh"
load_settings
[ "$(id -u)" != 0 ] || die "As root, run: systemctl start rank-by-data-backup"
use_app_database
umask 077

file=$BACKUP_DIR/db-$(date -u +%Y%m%d-%H%M%S)${1:+-$1}.dump
trap 'rm -f -- "$file.part"' EXIT
pg_dump -Fc -f "$file.part"
pg_restore --list "$file.part" >/dev/null
mv "$file.part" "$file"
say "Saved $file ($(du -h "$file" | cut -f1))"

if [ -n "${BACKUP_COPY_TO:-}" ]; then
  rclone copy "$file" "$BACKUP_COPY_TO"
  rclone delete --include 'db-*.dump' --min-age "${BACKUP_DAYS}d" "$BACKUP_COPY_TO"
  say "Copied to $BACKUP_COPY_TO"
  BACKUP_DAYS=${BACKUP_DAYS_HERE:-$BACKUP_DAYS}
fi
find "$BACKUP_DIR" -maxdepth 1 -name 'db-*.dump' -mtime "+$((BACKUP_DAYS - 1))" -delete
