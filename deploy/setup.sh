#!/usr/bin/env bash
# Sets up a fresh Ubuntu 24.04 server. Run as root, as often as you like.
set -euo pipefail
umask 022
here=$(dirname "$(readlink -f "$0")")
# shellcheck source=deploy/lib.sh
. "$here/lib.sh"

[ "$(id -u)" = 0 ] || die "Run it as root"
root_only "$here"
# shellcheck disable=SC1091
. /etc/os-release
[ "$ID $VERSION_ID" = "ubuntu 24.04" ] || die "This is made for Ubuntu 24.04"
load_settings
others=$(find /etc/nginx/sites-enabled -mindepth 1 ! -name default ! -name rank-by-data 2>/dev/null || true)
if shared; then
  # installing could swap or restart what others use
  for tool in nginx pg_createcluster psql python3 git curl rsync openssl logrotate certbot ${BACKUP_COPY_TO:+rclone}; do
    command -v "$tool" >/dev/null || die "This server lacks $tool. Install it first, setup.sh installs nothing on a shared server"
  done
  python3 -c "import ensurepip" 2>/dev/null || die "This server lacks python3-venv"
  for port in "$APP_SPARE_PORT"; do
    [ -z "$(ss -ltnH "sport = :$port")" ] || die "Port $port is in use, change APP_SPARE_PORT"
  done
  [ "$DB_PORT" != 5432 ] || die "Set DB_PORT to a free port, 5432 belongs to the other websites"
else
  [ -z "$others" ] || die "This server already runs other websites: $others. To install next to them, set SHARED_SERVER=1 in $CONFIG_DIR/settings.env"
  export DEBIAN_FRONTEND=noninteractive

  say "Installing packages"
  apt-get update -q
  apt-get install -qy nginx postgresql python3-venv git curl gnupg rsync openssl sudo ufw logrotate certbot python3-certbot-dns-cloudflare
  [ -z "${BACKUP_COPY_TO:-}" ] || apt-get install -qy rclone
  # imports need room
  memory=$(awk '/^(MemTotal|SwapTotal)/ {n += $2} END {print int(n / 1024)}' /proc/meminfo)
  if [ "$memory" -lt 3500 ] && [ ! -e /swapfile ]; then
    say "Adding 2 GB of swap"
    fallocate -l 2G /swapfile
    chmod 600 /swapfile
    mkswap /swapfile >/dev/null
    swapon /swapfile
    echo "/swapfile none swap sw 0 0" >> /etc/fstab
  fi
fi

say "Making the user and folders"
id "$APP_USER" >/dev/null 2>&1 || useradd --system --user-group --home-dir "$APP_DIR" --shell /bin/bash "$APP_USER"
usermod -aG systemd-journal "$APP_USER"
install -d -m 755 -o "$APP_USER" -g "$APP_USER" "$APP_DIR"
install -d -m 700 -o "$APP_USER" -g "$APP_USER" "$BACKUP_DIR"
# never as root inside the app's folder
as_app() { (cd / && runuser -u "$APP_USER" -- env HOME="$APP_DIR" "$@"); }
as_app install -d -m 755 "$APP_DIR/releases" "$APP_DIR/shared"
as_app install -d -m 700 "$APP_DIR/.ssh" "$APP_DIR/shared/exports" "$APP_DIR/shared/history"
install -d -m 750 -o root -g adm "$LOG_DIR"
install -d -m 755 "$CONFIG_DIR" "$CONFIG_DIR/nginx" /var/www/certbot
install -d -m 700 "$CONFIG_DIR/tls"

if [ ! -e "$CONFIG_DIR/app.env" ]; then
  say "Making $CONFIG_DIR/app.env with new secret keys"
  # shellcheck disable=SC2034
  SECRET_KEY=$(openssl rand -hex 48)
  # shellcheck disable=SC2034
  CREDENTIALS_KEY=$(openssl rand -base64 32 | tr '+/' '-_')
  # shellcheck disable=SC2034
  DB_PASSWORD=$(openssl rand -hex 24)
  (umask 077 && render "$here/app.example.env" "SECRET_KEY CREDENTIALS_KEY DB_PASSWORD" > "$CONFIG_DIR/app.env")
fi
chown "root:$APP_USER" "$CONFIG_DIR/app.env"
chmod 640 "$CONFIG_DIR/app.env"

say "Setting up PostgreSQL"
if shared; then
  # its own PostgreSQL, the others' is not restarted
  version=$(find /usr/lib/postgresql -mindepth 1 -maxdepth 1 -printf '%f\n' | sort -n | tail -n 1)
  if [ -z "$(pg_lsclusters -h | awk '$2 == "rbd"')" ]; then
    [ -z "$(ss -ltnH "sport = :$DB_PORT")" ] || die "Port $DB_PORT is in use, change DB_PORT"
    pg_createcluster "$version" rbd --port "$DB_PORT" --locale C.UTF-8 -o max_connections=200 -o shared_buffers=1GB >/dev/null
    systemctl daemon-reload
  fi
  [ "$(pg_lsclusters -h | awk '$2 == "rbd" {print $3}')" = "$DB_PORT" ] || die "DB_PORT is not the port of the PostgreSQL named rbd"
  systemctl enable -q --now "postgresql@$(pg_lsclusters -h | awk '$2 == "rbd" {print $1}')-rbd"
else
  systemctl enable -q --now postgresql
fi
sql() { runuser -u postgres -- psql -X -At -v ON_ERROR_STOP=1 "$@"; }
# the app, imports and nightly jobs together
if ! shared && [ "$(sql -c "SHOW max_connections")" -lt 200 ]; then
  sql -qc "ALTER SYSTEM SET max_connections = 200"
  systemctl restart postgresql
fi
[ -n "$(sql -c "SELECT 1 FROM pg_roles WHERE rolname = '$DB_USER'")" ] || sql -qc "CREATE ROLE \"$DB_USER\" LOGIN"
# stays out of ps, psql quotes it
RBD_PASSWORD=$(app_env DB_PASSWORD) sql -q -v role="$DB_USER" <<'SQL'
\getenv password RBD_PASSWORD
ALTER ROLE :"role" PASSWORD :'password';
SQL
[ -n "$(sql -c "SELECT 1 FROM pg_database WHERE datname = '$DB_NAME'")" ] ||
  runuser -u postgres -- createdb -O "$DB_USER" -T template0 -E UTF8 "$DB_NAME"

say "Writing the server files"
[ -e "$CONFIG_DIR/tls/self.pem" ] || openssl req -x509 -newkey rsa:2048 -nodes -days 825 -subj "/CN=$DOMAIN" \
  -addext "subjectAltName=DNS:$DOMAIN,DNS:www.$DOMAIN" -keyout "$CONFIG_DIR/tls/self.key" -out "$CONFIG_DIR/tls/self.pem" 2>/dev/null
use_certificate() {
  ln -sfn "$1" "$CONFIG_DIR/tls/fullchain.pem"
  ln -sfn "$2" "$CONFIG_DIR/tls/privkey.pem"
}
[ -e "$CONFIG_DIR/tls/fullchain.pem" ] || use_certificate self.pem self.key
files=$(mktemp -d)
"$here/render.sh" "$files"
visudo -cqf "$files/etc/sudoers.d/rank-by-data"
(cd "$files" && find . -type f) | while IFS= read -r file; do
  case $file in */sudoers.d/*) mode=440 ;; */bin/*) mode=755 ;; *) mode=644 ;; esac
  install -D -m "$mode" "$files/$file" "/$file"
done
rm -r "$files"
shared || rm -f /etc/nginx/sites-enabled/default
had_link=$(readlink /etc/nginx/sites-enabled/rank-by-data || true)
ln -sfn ../sites-available/rank-by-data /etc/nginx/sites-enabled/rank-by-data
if ! nginx -t; then
  # a later reload would hit the other websites
  [ -n "$had_link" ] || rm -f /etc/nginx/sites-enabled/rank-by-data
  die "nginx does not accept the new files, it still runs with the old ones"
fi
systemctl daemon-reload
if shared; then
  systemctl reload nginx
  systemctl try-restart systemd-journald@rank-by-data.service
else
  systemctl enable -q nginx
  systemctl reload-or-restart nginx
  systemctl restart systemd-journald
fi

if ! shared; then
  say "Opening the firewall for SSH, 80 and 443"
  # sshd -T needs this folder
  install -d -m 0755 /run/sshd
  # both, so nobody is locked out
  ssh_ports="$(sshd -T 2>/dev/null | awk '$1 == "port" {print $2}') $(echo "${SSH_CONNECTION:-}" | awk '{print $4}')"
  [ -n "${ssh_ports// /}" ] || die "Cannot tell which port SSH uses"
  for port in $ssh_ports; do ufw allow "$port/tcp" >/dev/null; done
  ufw allow 80,443/tcp >/dev/null
  ufw --force enable >/dev/null
fi

have_certificate=/etc/letsencrypt/live/rank-by-data
if [ ! -e "$have_certificate/fullchain.pem" ]; then
  try() { certbot certonly "$@" || say "No certificate yet, read the lines above. Using a temporary one."; }
  names=(--cert-name rank-by-data -d "$DOMAIN" -d "www.$DOMAIN")
  how=(--non-interactive --agree-tos -m "${CERT_EMAIL:-}" --deploy-hook "systemctl reload nginx")
  # certbot stops when there are several accounts
  account=$(sed -nE 's/^account = ([0-9a-f]+)$/\1/p' /etc/letsencrypt/renewal/*.conf 2>/dev/null | sort | uniq -c | sort -rn | awk 'NR == 1 {print $2}' || true)
  [ -z "$account" ] || how+=(--account "$account")
  probe=$(openssl rand -hex 12)
  mkdir -p /var/www/certbot/.well-known/acme-challenge
  echo "$probe" > /var/www/certbot/.well-known/acme-challenge/probe
  if [ -z "${CERT_EMAIL:-}" ]; then
    say "No CERT_EMAIL yet, using a temporary certificate"
  elif [ -e "$CONFIG_DIR/cloudflare.ini" ]; then
    chmod 600 "$CONFIG_DIR/cloudflare.ini"
    try "${names[@]}" "${how[@]}" --dns-cloudflare --dns-cloudflare-credentials "$CONFIG_DIR/cloudflare.ini"
  elif [ "$(curl -sL -m 10 "http://$DOMAIN/.well-known/acme-challenge/probe" || true)" = "$probe" ]; then
    try "${names[@]}" "${how[@]}" --webroot -w /var/www/certbot
  else
    say "$DOMAIN does not point here yet, using a temporary certificate. Run this again after the DNS change."
  fi
  rm -f /var/www/certbot/.well-known/acme-challenge/probe
fi
if [ -e "$have_certificate/fullchain.pem" ]; then
  use_certificate "$have_certificate/fullchain.pem" "$have_certificate/privkey.pem"
  systemctl reload nginx
fi

ssh_dir=$APP_DIR/.ssh
[ -e "$ssh_dir/id_ed25519" ] || as_app ssh-keygen -q -t ed25519 -N "" -C "$DOMAIN" -f "$ssh_dir/id_ed25519"
case $REPO_URL in
  *github.com*)
    # https://docs.github.com/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints
    echo "github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl" |
      as_app tee "$ssh_dir/known_hosts" >/dev/null ;;
esac
if ! as_app env GIT_TERMINAL_PROMPT=0 git ls-remote -q "$REPO_URL" "refs/heads/$BRANCH" >/dev/null; then
  say "The server cannot read the code yet. Add this key on GitHub under Settings, Deploy keys, without write access:"
  as_app cat "$ssh_dir/id_ed25519.pub"
  die "Then run this again"
fi

if [ ! -e "$APP_DIR/current" ]; then
  say "Putting the first version live"
  systemctl enable -q rank-by-data-web.service
  first=$(mktemp -d)
  cp -R "$here/." "$first"
  chmod -R a+rX "$first"
  as_app "$first/deploy.sh"
  rm -r "$first"
else
  (
    flock -w 900 9 || die "A deploy is still running"
    for name in web; do
      spare_up "$name" || say "The spare copy of $name does not answer, visitors may see a gap"
      control restart "$name"
      ! wait_until_up "$name" || spare_down "$name"
    done
  ) 9< "$APP_DIR/deploy.lock"
fi
for unit in "$here"/systemd/*.timer; do systemctl enable -q --now "$(basename "$unit")"; done
wait_until_up || die "The app does not answer. Read: $JOURNAL -u rank-by-data-web -n 50"

# servers from before the files, once
if ! grep -q '^HISTORY_DIR=' "$CONFIG_DIR/app.env"; then
  if knows_files "$APP_DIR/current"; then
    "$here/history.sh" on
  else
    say "After the next deploy, run this again. The daily numbers then move into compressed files"
  fi
fi

off() { [ -n "$(app_env "$1")" ] || say "Not filled in: $1, so $2"; }
off GOOGLE_OAUTH_CLIENT_ID "Google needs an uploaded key"
off BING_OAUTH_CLIENT_ID "Bing needs a pasted API key"
off CLOUDFLARE_OAUTH_CLIENT_ID "Cloudflare needs a pasted token"
off EMAIL_HOST "no emails are sent"
off DEEPSEEK_API_KEY "everybody needs their own key for Ask AI"
say "Done. https://$DOMAIN/healthz should answer once the DNS points here."
