#!/usr/bin/env bash
# restore.sh check [file]     test a backup, the live database is not touched
# restore.sh replace <file>   put a backup live
set -euo pipefail
here=$(dirname "$(readlink -f "$0")")
# shellcheck source=deploy/lib.sh
. "$here/lib.sh"
[ "$(id -u)" != 0 ] || root_only "$here"
load_settings

mode=${1:-} file=${2:-}
[ -z "$file" ] || file=$(readlink -f "$file" || echo "$file")
cd /
pool=$BACKUP_DIR/files list=
history=$(app_env HISTORY_DIR)

pg() {
  if [ "$(id -u)" = 0 ]; then runuser -u postgres -- "$@"; else "$@"; fi
}
app_db() (
  use_app_database
  export PGDATABASE=$1
  app "${@:2}"
)
ask() { pg psql -X -At -v ON_ERROR_STOP=1 -d postgres -c "$1"; }
ask_app() { app_db "$1" psql -X -At -v ON_ERROR_STOP=1 -c "$2"; }
exists() { [ -n "$(ask "SELECT 1 FROM pg_database WHERE datname = '$1'")" ]; }
# the app's user cannot open root's copy
files() { app python3 -I -c "$(cat "$here/files.py")" "$@"; }

can_read() {
  app test -r "$file" || die "$APP_USER cannot read $file. Put it in $BACKUP_DIR"
  # older backups have everything in the database
  app test -e "${file%.dump}.files" || return 0
  list=${file%.dump}.files
  knows_files "$APP_DIR/current" || die "The live version cannot read this backup, deploy a newer one first"
  local wanted
  wanted=$(app mktemp)
  files missing "$pool" "$list" | app tee "$wanted" >/dev/null
  if [ -n "${BACKUP_COPY_TO:-}" ] && app test -s "$wanted"; then
    say "Getting the files that are only in $BACKUP_COPY_TO"
    app env HOME="$APP_DIR" rclone copy --transfers 16 --files-from "$wanted" "$(away files)" "$pool"
    files missing "$pool" "$list" | app tee "$wanted" >/dev/null
  fi
  if app test -s "$wanted"; then die "$pool lacks files of this backup, $wanted lists them"; fi
  app rm -f "$wanted"
}

load_into() {
  pg dropdb --if-exists "$1"
  pg createdb -O "$DB_USER" -T template0 -E UTF8 "$1"
  app_db "$1" pg_restore --exit-on-error --single-transaction --no-owner --no-acl -d "$1" "$file"
  app_db "$1" vacuumdb -q --analyze-only --schema=public
}

lay_out() {
  app rm -rf "$1"
  app mkdir -m 700 "$1"
  [ -z "$list" ] || files put "$pool" "$1" "$list"
}

# summary <database> <folder>
summary() {
  ask_app "$1" "SELECT 'tables ' || count(*) FROM information_schema.tables WHERE table_schema = 'public'"
  ask_app "$1" "SELECT 'users ' || count(*) FROM auth_user"
  ask_app "$1" "SELECT 'sites ' || count(*) FROM tracker_site"
  ask_app "$1" "SELECT 'last change to the tables ' || max(applied) FROM django_migrations"
  [ -z "$list" ] || DB_NAME=$1 manage "$2" move_history --check
}

case $mode in
  check)
    [ -n "$file" ] || file=$(app find "$BACKUP_DIR" -maxdepth 1 -type f -name 'db-*.dump' | sort | tail -n 1)
    [ -n "$file" ] || die "No backup to check"
    can_read
    scratch=${DB_NAME}_check
    folder=$BACKUP_DIR/.check
    trap 'pg dropdb --if-exists "$scratch"; app rm -rf "$folder"' EXIT
    say "Restoring $file into $scratch"
    load_into "$scratch"
    want=$(app pg_restore --list "$file" | grep -c ' TABLE public ')
    got=$(ask_app "$scratch" "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'")
    [ "$want" = "$got" ] || die "The backup lists $want tables, $got came back"
    [ -z "$list" ] || lay_out "$folder"
    summary "$scratch" "$folder"
    say "This backup can be restored"
    ;;
  replace)
    [ -n "$file" ] || die "Usage: restore.sh replace <file>"
    [ "$(id -u)" = 0 ] || [ -n "${PGHOST:-}" ] || die "Run it as root"
    can_read
    load_into "${DB_NAME}_new"
    folder=${history:-$APP_DIR/shared/history}.new
    [ -z "$history$list" ] || lay_out "$folder"
    say "The backup holds:"
    summary "${DB_NAME}_new" "$folder"
    read -r -p "Type $DB_NAME to put it live: " answer
    if [ "$answer" != "$DB_NAME" ]; then
      pg dropdb "${DB_NAME}_new"
      app rm -rf "$folder"
      die "Nothing was changed"
    fi
    now=$(date -u +%Y%m%d%H%M%S)
    kept=${DB_NAME}_before_$now kept_files=$history.before_$now
    stop_app
    if exists "$DB_NAME"; then
      ask "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE datname = '$DB_NAME'" >/dev/null
      ask "ALTER DATABASE \"$DB_NAME\" RENAME TO \"$kept\"" >/dev/null
    fi
    ask "ALTER DATABASE \"${DB_NAME}_new\" RENAME TO \"$DB_NAME\"" >/dev/null
    if [ -n "$history" ]; then
      [ ! -e "$history" ] || app mv "$history" "$kept_files"
      app mv "$folder" "$history"
    fi
    # an older backup misses newer tables
    manage "$history" migrate --noinput
    if [ -n "$history" ]; then
      # an older backup has these rows in the database
      manage "$history" move_history
    elif [ -n "$list" ]; then
      manage "$folder" move_history --back
      app rm -rf "$folder"
    fi
    say "Starting the app"
    systemctl start rank-by-data-web.service
    start_jobs
    if exists "$kept"; then say "The database from before is kept as $kept. Remove it with: runuser -u postgres -- dropdb $kept"; fi
    if [ -n "$history" ] && [ -e "$kept_files" ]; then say "Its files are kept too. Remove them with: runuser -u $APP_USER -- rm -r $kept_files"; fi
    wait_until_up || die "The app does not answer. Read: $JOURNAL -u rank-by-data-web -n 50"
    say "The backup is live"
    ;;
  *) die "Usage: restore.sh check [file] | restore.sh replace <file>" ;;
esac
