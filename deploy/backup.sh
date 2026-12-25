#!/usr/bin/env bash
# backup.sh [label]
# db-<date>.dump   the database
# db-<date>.files  which files in files/ belong to it, when HISTORY_DIR is set
set -euo pipefail
here=$(dirname "$(readlink -f "$0")")
# shellcheck source=deploy/lib.sh
. "$here/lib.sh"
load_settings
[ "$(id -u)" != 0 ] || die "As root, run: systemctl start rank-by-data-backup"
use_app_database
umask 077
export LC_ALL=C
files() { python3 "$here/files.py" "$@"; }

# two at once would remove each other's files
exec 8>"$BACKUP_DIR/.lock"
flock -w 3600 8 || die "Another backup is still running"

file=$BACKUP_DIR/db-$(date -u +%Y%m%d-%H%M%S)${1:+-$1}.dump
list=${file%.dump}.files
pool=$BACKUP_DIR/files
history=$(app_env HISTORY_DIR)
work=$(mktemp -d)
trap 'rm -rf -- "$work" "$file.part"' EXIT
# before the dump, so it knows every one of these
[ -z "$history" ] || psql -X -At -v ON_ERROR_STOP=1 -c "SELECT id FROM tracker_site" > "$work/sites"
pg_dump -Fc -f "$file.part"
pg_restore --list "$file.part" >/dev/null
if [ -n "$history" ]; then
  # after the dump: a sync goes on from the database's last day
  files save "$history" "$pool" < "$work/sites" > "$work/list"
  mv "$work/list" "$list"
fi
mv "$file.part" "$file"
say "Saved $file ($(du -h "$file" | cut -f1))"
[ -z "$history" ] || say "It belongs to $(wc -l < "$list" | tr -d ' ') files in $pool ($(du -sh "$pool" | cut -f1))"

# lines the first file has and the second lacks
only_in() { comm -23 <(sort -u "$1") <(sort -u "$2"); }

if [ -n "${BACKUP_COPY_TO:-}" ]; then
  if [ -n "$history" ]; then
    # only the new ones are sent
    rclone copy --size-only --transfers 16 "$pool" "$(away files)"
    rclone copy "$list" "$BACKUP_COPY_TO"
  fi
  rclone copy "$file" "$BACKUP_COPY_TO"
  rclone lsf -R --files-only --include '/db-*' --include '/files/*' "$BACKUP_COPY_TO" > "$work/there"
  grep '^db-' "$work/there" | files old "$BACKUP_DAYS" > "$work/old"
  [ ! -s "$work/old" ] || rclone delete --files-from "$work/old" "$BACKUP_COPY_TO"
  # then the files no backup there needs
  mkdir "$work/lists"
  rclone copy --include '/db-*.files' "$BACKUP_COPY_TO" "$work/lists"
  sed -n 's|^files/||p' "$work/there" > "$work/kept"
  find "$work/lists" -type f -exec cat {} + > "$work/needed"
  only_in "$work/kept" "$work/needed" > "$work/unused"
  [ ! -s "$work/unused" ] || rclone delete --files-from "$work/unused" "$(away files)"
  say "Copied to $BACKUP_COPY_TO"
  BACKUP_DAYS=${BACKUP_DAYS_HERE:-$BACKUP_DAYS}
fi

cd "$BACKUP_DIR"
find . -maxdepth 1 -name 'db-*' | sed 's|^\./||' | files old "$BACKUP_DAYS" | while IFS= read -r name; do rm -f -- "$name"; done
if [ -d "$pool" ]; then
  find . -maxdepth 1 -name 'db-*.files' -exec cat {} + > "$work/needed"
  (cd "$pool" && find . -type f) | sed 's|^\./||' > "$work/kept"
  only_in "$work/kept" "$work/needed" | (cd "$pool" && while IFS= read -r name; do rm -f -- "$name"; done)
fi
