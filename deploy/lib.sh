# shellcheck shell=bash
CONFIG_DIR=${RBD_CONFIG:-/etc/rank-by-data}
KEYS="DOMAIN APP_USER APP_DIR BACKUP_DIR LOG_DIR DB_NAME DB_USER DB_PORT APP_PORT APP_SPARE_PORT WEB_WORKERS WEB_THREADS WEB_MEMORY JOB_MEMORY CONFIG_DIR"

say() { printf '==> %s\n' "$*"; }
die() { printf 'STOPPED: %s\n' "$*" >&2; exit 1; }

# root runs only what root alone can change
root_only() {
  local dir=$1 bad
  bad=$(find "$dir" \( ! -user 0 -o ! -type l \( -perm -020 -o -perm -002 \) \) -print -quit)
  while [ -z "$bad" ] && [ "$dir" != / ]; do
    dir=$(dirname "$dir")
    bad=$(find "$dir" -maxdepth 0 \( ! -user 0 -o -perm -020 -o -perm -002 \))
  done
  [ -z "$bad" ] || die "Others than root can change $bad. Run root's own copy, see https://rankbydata.com/how-to-run-yourself"
}

load_settings() {
  local k
  [ -r "$CONFIG_DIR/settings.env" ] || die "$CONFIG_DIR/settings.env is missing. Copy settings.example.env there."
  # an older settings.env lacks these
  # shellcheck disable=SC2034
  WEB_MEMORY=2000M JOB_MEMORY=2000M SHARED_SERVER=0 DB_PORT=5432 APP_SPARE_PORT=8031
  # shellcheck disable=SC1091
  . "$CONFIG_DIR/settings.env"
  for k in $KEYS REPO_URL BRANCH KEEP_RELEASES BACKUP_DAYS; do
    [ -n "${!k:-}" ] || die "$k is empty in $CONFIG_DIR/settings.env"
  done
  # these end up in root owned files
  for k in $KEYS; do
    [[ ${!k} =~ ^[A-Za-z0-9._/-]+$ ]] || die "$k has a character that is not allowed"
    [[ $k != *_MEMORY || ${!k} =~ ^[1-9][0-9]*[MG]$ ]] || die "$k must look like 2000M"
    [[ $k != *_PORT || ${!k} =~ ^[1-9][0-9]+$ ]] || die "$k must be a number"
  done
  # psql and createdb read it
  export PGPORT=$DB_PORT
  JOURNAL=journalctl
  # shellcheck disable=SC2034
  ! shared || JOURNAL="journalctl --namespace=rank-by-data"
}

shared() { [ "$SHARED_SERVER" = 1 ]; }

# one value from app.env, never sourced
app_env() { sed -n "s/^$1=//p" "$CONFIG_DIR/app.env" | tail -n 1; }

render() {
  local text k
  text=$(cat "$1")
  for k in $KEYS ${2:-}; do text=${text//"@$k@"/"${!k}"}; done
  [[ $text =~ @[A-Z_]+@ ]] && die "$1 still has ${BASH_REMATCH[0]}"
  printf '%s\n' "$text"
}

# what is in a backup only runs with the app's rights
app() {
  if [ "$(id -u)" = 0 ]; then runuser -u "$APP_USER" -- "$@"; else "$@"; fi
}

# a path inside BACKUP_COPY_TO
away() {
  case $BACKUP_COPY_TO in
    *: | */) echo "$BACKUP_COPY_TO$1" ;;
    *) echo "$BACKUP_COPY_TO/$1" ;;
  esac
}

# manage <history folder> <command>, the live version
manage() (
  cd "$APP_DIR/current" || exit
  app env "HISTORY_DIR=$1" .venv/bin/python manage.py "${@:2}"
)

knows_files() { [ -e "$1/tracker/management/commands/move_history.py" ]; }

JOBS="cleanup sync indexing competitors audit alerts channels weekly speed mentions data reports backup indexnow bots uptime"

stop_app() {
  local job
  say "Stopping the app"
  for job in $JOBS; do systemctl stop "rank-by-data-$job.timer" "rank-by-data-$job.service" || true; done
  # left over from a stopped deploy
  systemctl stop rank-by-data-web-spare.service 2>/dev/null || true
  systemctl stop rank-by-data-web.service
  # imports the app started go on without it
  [ "$(id -u)" = 0 ] || return 0
  pkill -u "$APP_USER" -f 'manage\.py' || return 0
  for _ in $(seq 1 30); do
    pgrep -u "$APP_USER" -f 'manage\.py' >/dev/null || return 0
    sleep 2
  done
  pkill -KILL -u "$APP_USER" -f 'manage\.py' || true
}

start_jobs() {
  local job
  for job in $JOBS; do systemctl start "rank-by-data-$job.timer"; done
}

use_app_database() {
  PGHOST=$(app_env DB_HOST) PGPORT=$(app_env DB_PORT) PGUSER=$(app_env DB_USER)
  PGPASSWORD=$(app_env DB_PASSWORD) PGDATABASE=$(app_env DB_NAME)
  export PGHOST PGPORT PGUSER PGPASSWORD PGDATABASE
}

# a second word asks the spare copy
answers() {
  local port=$APP_PORT head=(-H "Host: $DOMAIN" -H "X-Forwarded-Proto: https")
  [ -z "${2:-}" ] || port=$APP_SPARE_PORT
  if [ "${1:-web}" = web ]; then
    curl -fsS -m 10 -o /dev/null "${head[@]}" "http://127.0.0.1:$port/dashboard/healthz/" &&
      curl -fsS -m 10 -o /dev/null "${head[@]}" "http://127.0.0.1:$port/dashboard/login/" || return 1
  fi
}

wait_until_up() {
  local n
  for n in $(seq 1 "${HEALTH_TRIES:-20}"); do
    if answers "${1:-}" "${2:-}" 2>/dev/null; then return 0; fi
    sleep "${HEALTH_WAIT:-2}"
  done
  say "No good answer after $n tries"
  return 1
}

control() {
  local run=(systemctl)
  [ "$(id -u)" = 0 ] || run=(sudo -n /usr/bin/systemctl)
  "${run[@]}" "$1" "rank-by-data-$2.service" || true
}

# servers from before it lack one
has_spare() { systemctl cat "rank-by-data-$1-spare.service" >/dev/null 2>&1; }

# nginx uses it while the main one restarts
spare_up() {
  has_spare "$1" || return 0
  control restart "$1-spare"
  # another program may have the port
  wait_until_up "$1" spare && systemctl is-active -q "rank-by-data-$1-spare.service"
}

spare_down() {
  has_spare "$1" || return 0
  # its last answers go out
  sleep "${HEALTH_WAIT:-2}"
  control stop "$1-spare"
}
