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
code() { git --git-dir="$repo" "$@"; }
code fetch -q "$REPO_URL" "+refs/heads/$BRANCH:refs/heads/$BRANCH"
new=$(code rev-parse -q --verify "${want:-refs/heads/$BRANCH}^{commit}") || die "There is no commit $want"
code merge-base --is-ancestor "$new" "refs/heads/$BRANCH" || die "$want is not on $BRANCH"

live() { [ ! -L "$1/current" ] || readlink -f "$1/current"; }
# what the app is made from
app_of() {
  code ls-tree "$1" |
    LC_ALL=C grep -vE $'\t(docs|extension|private|prototype|research|\\.github|\\.gitignore|[A-Z_]+(\\.md)?)$' || true
}
# changed <function> <live version>
changed() {
  [ "$force" = 0 ] && [ -n "$2" ] || return 0
  [ "$("$1" "$(cat "$2/REVISION")" 2>/dev/null)" != "$("$1" "$new")" ]
}

name=$(date -u +%Y%m%d-%H%M%S)-${new:0:7}
rel=$APP_DIR/releases/$name venv=
[ ! -e "$rel" ] || die "$rel is already there, try again"
mkdir -p "$APP_DIR/releases" "$APP_DIR/venvs" "$APP_DIR/shared/public"
old=$(live "$APP_DIR")
do_app=0
if changed app_of "$old"; then do_app=1; fi

if [ "$do_app" = 0 ]; then
  say "${new:0:7} is already live"
  exit 0
fi

swapped=0 dump=
leave() {
  local code=$?
  [ "$code" -ne 0 ] && [ "$swapped" = 0 ] || return 0
  rm -rf -- "$rel" "$APP_DIR/venvs/$name"
  say "Deploy failed. The live version was not changed."
}
trap leave EXIT

if [ "$do_app" = 1 ]; then
  say "Copying the app of ${new:0:7}"
  mkdir -p "$rel"
  code archive "$new" | tar -x -C "$rel"
  echo "$new" > "$rel/REVISION"
  if [ -n "$(app_env HISTORY_DIR)" ] && ! knows_files "$rel"; then
    die "${new:0:7} cannot read the files with the daily numbers. First run as root: history.sh off"
  fi
  ln -s "$CONFIG_DIR/app.env" "$rel/.env"

  # the same packages are used again
  packages=$("${PYTHON:-python3}" --version && cat "$rel/requirements.txt")
  [ "$force" = 1 ] || [ -z "$old" ] || venv=$(readlink "$old/.venv" || true)
  if [ -z "$venv" ] || [ "$(cat "$venv/made-for" 2>/dev/null)" != "$packages" ]; then
    say "Installing Python packages"
    venv=$APP_DIR/venvs/$name
    "${PYTHON:-python3}" -m venv "$venv"
    "$venv/bin/pip" install -q --disable-pip-version-check -r "$rel/requirements.txt"
    echo "$packages" > "$venv/made-for"
  fi
  ln -s "$venv" "$rel/.venv"
  cd "$rel"
  .venv/bin/python manage.py check
  .venv/bin/python manage.py collectstatic --noinput -v 0
  .venv/bin/python -m compileall -q -x '/\.venv/' .
  mkdir -p "$rel/public/dashboard"
  ln -s ../../staticfiles "$rel/public/dashboard/static"
  chmod -R g-w,o-w "$rel"
fi

# open pages still ask for old files
for dir in "$rel"; do
  [ ! -d "$dir/public" ] || rsync -rLpt "$dir/public/" "$APP_DIR/shared/public/"
done

if [ "$do_app" = 1 ]; then
  cd "$rel"
  if ! .venv/bin/python manage.py migrate --check >/dev/null 2>&1; then
    say "Saving the database, then migrating"
    "$rel/deploy/backup.sh" "before-${new:0:7}"
    dump=before-${new:0:7}
    .venv/bin/python manage.py migrate --noinput
  fi
fi

point_to() {
  ln -sfn "$2" "$1/current.new"
  mv -T "$1/current.new" "$1/current"
}

# go_live <service> <its folder> <new version> <old version>
go_live() {
  local restarted=0
  say "Switching rank-by-data-$1 to ${new:0:7}"
  swapped=1
  point_to "$2" "$3"
  if spare_up "$1"; then
    restarted=1
    control restart "$1"
    if wait_until_up "$1"; then
      spare_down "$1"
      return 0
    fi
  fi
  [ -n "$4" ] || die "The first version does not answer. Read: $JOURNAL -u rank-by-data-$1 -n 50"
  # somebody else may read it
  if [ -t 1 ]; then
    $JOURNAL -u "rank-by-data-$1" -u "rank-by-data-$1-spare" -n 40 --no-pager 2>/dev/null || true
  else
    say "To see why, read on the server: $JOURNAL -u 'rank-by-data-$1*' -n 40"
  fi
  say "Putting $(basename "$4") back"
  [ -z "$dump" ] || say "The database changes stay. The copy from before them is $BACKUP_DIR/db-*-$dump.dump"
  point_to "$2" "$4"
  # else it never stopped
  if [ "$restarted" = 1 ]; then
    control restart "$1"
    wait_until_up "$1" || die "The version before does not answer either"
  fi
  spare_down "$1"
  die "${new:0:7} did not work for rank-by-data-$1. $(basename "$4") is live again."
}
[ "$do_app" = 0 ] || go_live web "$APP_DIR" "$rel" "$old"

if [ "$do_app" = 1 ]; then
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
fi

say "Removing old versions"
busy=$(readlink /proc/[0-9]*/cwd 2>/dev/null || true)
for folder in "$APP_DIR/releases"; do
  count=0
  for dir in $(find "$folder" -mindepth 1 -maxdepth 1 -type d | sort -r); do
    count=$((count + 1))
    [ "$count" -gt "$KEEP_RELEASES" ] || continue
    case "$dir" in "$old" | "$(live "$APP_DIR")") continue ;; esac
    # a long sync still runs there
    case $busy in *"$dir"*) continue ;; esac
    rm -rf -- "$dir"
  done
done
used=$(find "$APP_DIR/releases" -mindepth 2 -maxdepth 2 -name .venv -type l -exec readlink {} \;)
for dir in "$APP_DIR"/venvs/*/; do
  case $used in *"${dir%/}"*) continue ;; esac
  rm -rf -- "$dir"
done
(cd "$APP_DIR/shared/public" && find . -type f) | while IFS= read -r file; do
  for dir in "$APP_DIR"/releases/*/; do
    [ -e "$dir/public/$file" ] && continue 2
  done
  rm -f -- "$APP_DIR/shared/public/$file"
done

if [ "$do_app" = 1 ] && [ -n "$old" ] && ! diff -rq "$old/deploy" "$rel/deploy" >/dev/null 2>&1; then
  say "The server files changed. See https://rankbydata.com/how-to-run-yourself"
fi
say "${new:0:7} is live"
