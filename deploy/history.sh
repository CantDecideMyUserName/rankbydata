#!/usr/bin/env bash
# history.sh on    the daily numbers move from the database into compressed files
# history.sh off   and back into the database
# The app is off for as long as the copying takes.
set -euo pipefail
here=$(dirname "$(readlink -f "$0")")
# shellcheck source=deploy/lib.sh
. "$here/lib.sh"
[ "$(id -u)" != 0 ] || root_only "$here"
load_settings
[ "$(id -u)" = 0 ] || [ -n "${PGHOST:-}" ] || die "Run it as root"

mode=${1:-}
cd /
folder=$APP_DIR/shared/history new=$APP_DIR/shared/history.new
now=$(app_env HISTORY_DIR)

# an empty line stays empty, setup.sh then leaves it alone
use_folder() {
  local env=$CONFIG_DIR/app.env
  cp -p "$env" "$env.new"
  if grep -q '^HISTORY_DIR=' "$env"; then
    sed "s|^HISTORY_DIR=.*|HISTORY_DIR=$1|" "$env"
  else
    cat "$env"
    printf '\n# daily numbers as files, change it with history.sh\nHISTORY_DIR=%s\n' "$1"
  fi > "$env.new"
  mv "$env.new" "$env"
}

begin() {
  exec 9<"$APP_DIR/deploy.lock"
  flock -n 9 || die "A deploy is running, wait until it is done"
  say "Saving a backup first"
  systemctl start rank-by-data-backup.service
  trap 'say "Nothing was changed, starting the app again"; start_app' EXIT
  stop_app
}

start_app() {
  systemctl restart rank-by-data-web.service
  start_jobs
}

# the jobs wait until the app answers
start_or() {
  trap - EXIT
  systemctl restart rank-by-data-web.service
  if ! wait_until_up; then
    say "The app does not answer. Read: $JOURNAL -u rank-by-data-web -n 50"
    use_folder "$1"
    return 1
  fi
  start_jobs
}

case $mode in
  on)
    if [ -z "$now" ]; then
      knows_files "$APP_DIR/current" || die "The live version does not know the files yet. Deploy first, then run this again"
      app test -d "$folder" || die "$folder is missing. Run setup.sh first"
      [ -z "$(app ls -A "$folder")" ] || die "$folder has files, but HISTORY_DIR in app.env is empty. Look why before you remove them"
      begin
      say "Copying the rows into files"
      app rm -rf "$new"
      app mkdir -m 700 "$new"
      manage "$new" move_history --keep
      app rmdir "$folder"
      app mv "$new" "$folder"
      use_folder "$folder"
      if ! start_or ""; then
        app rm -rf "$folder"
        app mkdir -m 700 "$folder"
        start_app
        die "The app uses the database again, nothing is lost. history.sh on tries it again"
      fi
      now=$folder
    fi
    # the database gives its space back, each table is locked meanwhile
    say "Removing what the files have from the database"
    manage "$now" move_history
    say "The daily numbers are in $now"
    ;;
  off)
    [ -n "$now" ] || die "The files are off already"
    begin
    say "Copying the files into the database"
    manage "$now" move_history --back --keep
    use_folder ""
    if ! start_or "$now"; then
      start_app
      die "The app uses the files again, nothing is lost. history.sh on removes the copy from the database"
    fi
    app find "$now" -mindepth 1 -delete
    say "The daily numbers are in the database, and the files are gone"
    ;;
  *) die "Usage: history.sh on | history.sh off" ;;
esac
