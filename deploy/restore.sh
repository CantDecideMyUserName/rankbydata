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
jobs="cleanup sync indexing competitors audit alerts channels weekly speed mentions data reports backup indexnow bots uptime"

pg() {
  if [ "$(id -u)" = 0 ]; then runuser -u postgres -- "$@"; else "$@"; fi
}
app() {
  if [ "$(id -u)" = 0 ]; then runuser -u "$APP_USER" -- "$@"; else "$@"; fi
}
# what is in a backup only runs with the app's rights
app_db() (
  use_app_database
  export PGDATABASE=$1
  app "${@:2}"
)
ask() { pg psql -X -At -v ON_ERROR_STOP=1 -d postgres -c "$1"; }
ask_app() { app_db "$1" psql -X -At -v ON_ERROR_STOP=1 -c "$2"; }
exists() { [ -n "$(ask "SELECT 1 FROM pg_database WHERE datname = '$1'")" ]; }

can_read() { app test -r "$file" || die "$APP_USER cannot read $file. Put it in $BACKUP_DIR"; }

load_into() {
  pg dropdb --if-exists "$1"
  pg createdb -O "$DB_USER" -T template0 -E UTF8 "$1"
  app_db "$1" pg_restore --exit-on-error --single-transaction --no-owner --no-acl -d "$1" "$file"
  app_db "$1" vacuumdb -q --analyze-only --schema=public
}

summary() {
  ask_app "$1" "SELECT 'tables ' || count(*) FROM information_schema.tables WHERE table_schema = 'public'"
  ask_app "$1" "SELECT 'users ' || count(*) FROM auth_user"
  ask_app "$1" "SELECT 'sites ' || count(*) FROM tracker_site"
  ask_app "$1" "SELECT 'last change to the tables ' || max(applied) FROM django_migrations"
}

case $mode in
  check)
    [ -n "$file" ] || file=$(app find "$BACKUP_DIR" -maxdepth 1 -type f -name 'db-*.dump' | sort | tail -n 1)
    [ -n "$file" ] || die "No backup to check"
    can_read
    scratch=${DB_NAME}_check
    trap 'pg dropdb --if-exists "$scratch"' EXIT
    say "Restoring $file into $scratch"
    load_into "$scratch"
    want=$(app pg_restore --list "$file" | grep -c ' TABLE public ')
    got=$(ask_app "$scratch" "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'")
    [ "$want" = "$got" ] || die "The backup lists $want tables, $got came back"
    summary "$scratch"
    say "This backup can be restored"
    ;;
  replace)
    [ -n "$file" ] || die "Usage: restore.sh replace <file>"
    [ "$(id -u)" = 0 ] || [ -n "${PGHOST:-}" ] || die "Run it as root"
    can_read
    load_into "${DB_NAME}_new"
    say "The backup holds:"
    summary "${DB_NAME}_new"
    read -r -p "Type $DB_NAME to put it live: " answer
    if [ "$answer" != "$DB_NAME" ]; then
      pg dropdb "${DB_NAME}_new"
      die "Nothing was changed"
    fi
    kept=${DB_NAME}_before_$(date -u +%Y%m%d%H%M%S)
    say "Stopping the app"
    for job in $jobs; do systemctl stop "rank-by-data-$job.timer" "rank-by-data-$job.service" || true; done
    systemctl stop rank-by-data-web.service
    if exists "$DB_NAME"; then
      ask "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE datname = '$DB_NAME'" >/dev/null
      ask "ALTER DATABASE \"$DB_NAME\" RENAME TO \"$kept\"" >/dev/null
    fi
    ask "ALTER DATABASE \"${DB_NAME}_new\" RENAME TO \"$DB_NAME\"" >/dev/null
    # an older backup misses newer tables
    (cd "$APP_DIR/current" && app .venv/bin/python manage.py migrate --noinput)
    say "Starting the app"
    systemctl start rank-by-data-web.service
    for job in $jobs; do systemctl start "rank-by-data-$job.timer"; done
    if exists "$kept"; then say "The database from before is kept as $kept. Remove it with: runuser -u postgres -- dropdb $kept"; fi
    wait_until_up || die "The app does not answer. Read: $JOURNAL -u rank-by-data-web -n 50"
    say "The backup is live"
    ;;
  *) die "Usage: restore.sh check [file] | restore.sh replace <file>" ;;
esac
