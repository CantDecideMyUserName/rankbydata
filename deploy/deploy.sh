#!/usr/bin/env bash
# deploy.sh [--force] [commit]
set -euo pipefail
umask 0022
# shellcheck source=deploy/lib.sh
. "$(dirname "$(readlink -f "$0")")/lib.sh"
load_settings

force=0 want=
for arg in "$@"; do
  case $arg in
    --force) force=1 ;;
    -*) die "Usage: deploy.sh [--force] [commit]" ;;
    *) want=$arg ;;
  esac
done
[ "$(id -un)" = "$APP_USER" ] || die "Run it as $APP_USER: runuser -u $APP_USER -- $0"
cd "$APP_DIR"
# runuser keeps root's
export HOME=$APP_DIR

exec 9>"$APP_DIR/deploy.lock"
flock -w 900 9 || die "Another deploy is still running"

repo=$APP_DIR/repo.git
[ -d "$repo" ] || git clone -q --bare "$REPO_URL" "$repo"
git --git-dir="$repo" fetch -q "$REPO_URL" "+refs/heads/$BRANCH:refs/heads/$BRANCH"
new=$(git --git-dir="$repo" rev-parse -q --verify "${want:-refs/heads/$BRANCH}^{commit}") || die "There is no commit $want"
git --git-dir="$repo" merge-base --is-ancestor "$new" "refs/heads/$BRANCH" || die "$want is not on $BRANCH"

old=
[ -L current ] && old=$(readlink -f current)
if [ -n "$old" ] && [ "$(cat "$old/REVISION")" = "$new" ] && [ "$force" = 0 ]; then
  say "${new:0:7} is already live"
  exit 0
fi

rel=$APP_DIR/releases/$(date -u +%Y%m%d-%H%M%S)-${new:0:7}
swapped=0 dump=
leave() {
  local code=$?
  [ "$code" -ne 0 ] && [ "$swapped" = 0 ] || return 0
  rm -rf -- "$rel"
  say "Deploy failed. The live version was not changed."
}
trap leave EXIT

point_to() {
  ln -sfn "$1" "$APP_DIR/current.new"
  mv -T "$APP_DIR/current.new" "$APP_DIR/current"
}

restart() {
  sudo -n /usr/bin/systemctl restart rank-by-data-web.service || true
}

say "Copying ${new:0:7}"
mkdir -p "$rel"
git --git-dir="$repo" archive "$new" | tar -x -C "$rel"
echo "$new" > "$rel/REVISION"
if [ -n "$(app_env HISTORY_DIR)" ] && ! knows_files "$rel"; then
  die "${new:0:7} cannot read the files with the daily numbers. First run as root: history.sh off"
fi
ln -s "$CONFIG_DIR/app.env" "$rel/.env"

say "Installing Python packages"
"${PYTHON:-python3}" -m venv "$rel/.venv"
"$rel/.venv/bin/pip" install -q --disable-pip-version-check -r "$rel/requirements.txt"
cd "$rel"
.venv/bin/python manage.py check
.venv/bin/python manage.py collectstatic --noinput -v 0
.venv/bin/python -m compileall -q -x '/\.venv/' .

chmod -R g-w,o-w "$rel"

# open pages still ask for old files
mkdir -p "$rel/public/dashboard"
ln -s ../../staticfiles "$rel/public/dashboard/static"
mkdir -p "$APP_DIR/shared/public"
rsync -rLpt "$rel/public/" "$APP_DIR/shared/public/"

if ! .venv/bin/python manage.py migrate --check >/dev/null 2>&1; then
  say "Saving the database, then migrating"
  "$rel/deploy/backup.sh" "before-${new:0:7}"
  dump=before-${new:0:7}
  .venv/bin/python manage.py migrate --noinput
fi

say "Switching to ${new:0:7}"
swapped=1
point_to "$rel"
restart
if ! wait_until_up; then
  if [ -z "$old" ]; then
    die "The first version does not answer. Read: $JOURNAL -u rank-by-data-web -n 50"
  fi
  # somebody else may read it
  if [ -t 1 ]; then
    $JOURNAL -u rank-by-data-web -n 40 --no-pager 2>/dev/null || true
  else
    say "To see why, read on the server: $JOURNAL -u rank-by-data-web -n 40"
  fi
  say "Putting $(basename "$old") back"
  [ -z "$dump" ] || say "The database changes stay. The copy from before them is $BACKUP_DIR/db-*-$dump.dump"
  point_to "$old"
  restart
  wait_until_up || die "The version before does not answer either"
  die "${new:0:7} did not work. $(basename "$old") is live again."
fi

# new code drops the saved reports
say "Preparing the slow reports"
# it names people's sites
if shared; then
  # systemd-cat only knows the common journal
  read_it="$APP_DIR/shared/prepare-reports.log"
  prepare() { (umask 077 && nice -n 10 .venv/bin/python manage.py prepare_reports > "$read_it" 2>&1); }
else
  read_it="journalctl -t rank-by-data-reports"
  prepare() { nice -n 10 systemd-cat -t rank-by-data-reports .venv/bin/python manage.py prepare_reports; }
fi
prepare || say "Some reports were not prepared. Pages still work, only slower. Read: $read_it"

say "Removing old versions"
busy=$(readlink /proc/[0-9]*/cwd 2>/dev/null || true)
count=0
for dir in $(find "$APP_DIR/releases" -mindepth 1 -maxdepth 1 -type d | sort -r); do
  count=$((count + 1))
  [ "$count" -gt "$KEEP_RELEASES" ] || continue
  [ "$dir" != "$old" ] || continue
  # a long sync still runs there
  case $busy in *"$dir"*) continue ;; esac
  rm -rf -- "$dir"
done
(cd "$APP_DIR/shared/public" && find . -type f) | while IFS= read -r file; do
  for dir in "$APP_DIR"/releases/*/; do
    [ -e "$dir/public/$file" ] && continue 2
  done
  rm -f -- "$APP_DIR/shared/public/$file"
done

if [ -n "$old" ] && ! diff -rq "$old/deploy" "$rel/deploy" >/dev/null 2>&1; then
  say "The server files changed. See https://rankbydata.com/how-to-run-yourself"
fi
say "${new:0:7} is live"
