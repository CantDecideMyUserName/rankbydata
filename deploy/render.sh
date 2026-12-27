#!/usr/bin/env bash
# render.sh <folder>   writes the server files there, laid out as on the server
set -euo pipefail
here=$(dirname "$(readlink -f "$0")")
# shellcheck source=deploy/lib.sh
. "$here/lib.sh"
load_settings

out=${1:?Usage: render.sh <folder>}
write() {
  mkdir -p "$(dirname "$out$2")"
  render "$here/$1" > "$out$2"
}

for name in tls proxy app-headers cloudflare; do write "nginx/$name.conf" "$CONFIG_DIR/nginx/$name.conf"; done
write nginx/rank-by-data.conf /etc/nginx/sites-available/rank-by-data
for file in "$here"/systemd/rank-by-data-*; do write "systemd/${file##*/}" "/etc/systemd/system/${file##*/}"; done
write systemd/common.conf /etc/systemd/system/rank-by-data-.service.d/common.conf
for name in web web-spare; do write systemd/web.conf "/etc/systemd/system/rank-by-data-$name.service.d/web.conf"; done
write etc/logrotate /etc/logrotate.d/rank-by-data
if shared; then
  : > "$out$CONFIG_DIR/nginx/unknown-hosts.conf"
  write systemd/shared.conf /etc/systemd/system/rank-by-data-.service.d/shared.conf
  write etc/journald.conf /etc/systemd/journald@rank-by-data.conf
else
  write nginx/unknown-hosts.conf "$CONFIG_DIR/nginx/unknown-hosts.conf"
  write etc/journald.conf /etc/systemd/journald.conf.d/rank-by-data.conf
fi
write etc/sudoers /etc/sudoers.d/rank-by-data
write etc/rbd-manage /usr/local/bin/rbd-manage
