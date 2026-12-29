#!/usr/bin/env bash
set -euo pipefail
umask 077
[[ $EUID == 0 ]] || { echo 'Run with sudo bash deploy/ec2/bootstrap.sh'; exit 1; }
source /etc/os-release
[[ $ID == ubuntu && $VERSION_ID == 26.04 && $(dpkg --print-architecture) == amd64 ]] || {
  echo 'Expected Ubuntu 26.04 amd64'; exit 1;
}
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y ca-certificates curl nginx certbot python3 python3-cryptography openssl
if ! command -v docker >/dev/null; then
  install -m 0755 -d /etc/apt/keyrings
  curl --fail --silent --show-error --proto '=https' --tlsv1.2 \
    https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod 0644 /etc/apt/keyrings/docker.asc
  cat > /etc/apt/sources.list.d/docker.sources <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: resolute
Components: stable
Architectures: amd64
Signed-By: /etc/apt/keyrings/docker.asc
EOF
  apt-get update
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
# Docker 29 defaults fresh installs to the containerd image store, whose image
# IDs are manifest digests; transport identity needs the classic store on both
# sides, exactly like the CD/CI runners pin it.
python3 - <<'PY'
import json
from pathlib import Path
path = Path("/etc/docker/daemon.json")
config = json.loads(path.read_text()) if path.exists() else {}
config.setdefault("features", {})["containerd-snapshotter"] = False
path.write_text(json.dumps(config, indent=2))
PY
systemctl restart docker
docker compose version
systemctl enable --now docker nginx
id ssodeploy >/dev/null 2>&1 || useradd --create-home --shell /bin/bash ssodeploy
install -d -m 0700 -o ssodeploy -g ssodeploy /home/ssodeploy/.ssh /home/ssodeploy/incoming
touch /home/ssodeploy/.ssh/authorized_keys
chown ssodeploy:ssodeploy /home/ssodeploy/.ssh/authorized_keys
chmod 0600 /home/ssodeploy/.ssh/authorized_keys
install -d -m 0755 /opt/alxprgs-sso /opt/alxprgs-sso/tools /opt/alxprgs-sso/releases
install -d -m 0700 /etc/alxprgs-sso /var/lib/alxprgs-sso /var/lib/alxprgs-sso/backups
# nginx must traverse the state directory for the maintenance flag, but not list it.
chmod 0711 /var/lib/alxprgs-sso
# The installed operator is the vendored shared ctl delivery, not the thin
# repository entry point; operator-provenance.json pins its exact bytes.
install -m 0755 "$here/operator/ssoctl.py" /opt/alxprgs-sso/tools/ssoctl.py
install -m 0644 "$here/operator-provenance.json" /opt/alxprgs-sso/tools/operator-provenance.json
printf '#!/bin/sh\nexec /usr/bin/python3 /opt/alxprgs-sso/tools/ssoctl.py "$@"\n' > /usr/local/sbin/ssoctl
chmod 0755 /usr/local/sbin/ssoctl
printf 'ssodeploy ALL=(root) NOPASSWD: /usr/local/sbin/ssoctl deploy *\n' > /etc/sudoers.d/alxprgs-sso
chmod 0440 /etc/sudoers.d/alxprgs-sso
visudo -cf /etc/sudoers.d/alxprgs-sso
ssoctl configure
install -d -m 0755 /var/www/letsencrypt /var/www/alxprgs-sso
install -m 0644 "$here/maintenance.html" /var/www/alxprgs-sso/maintenance.html
# This script owns only its site; refuse an unrelated default listener.
if [[ -L /etc/nginx/sites-enabled/default && $(readlink -f /etc/nginx/sites-enabled/default) == /etc/nginx/sites-available/default ]]; then
  unlink /etc/nginx/sites-enabled/default
fi
if [[ ! -f /etc/letsencrypt/live/auth.alxprgs.tech/fullchain.pem ]]; then
  cat > /etc/nginx/sites-available/alxprgs-sso <<'EOF'
server {
    listen 80;
    server_name auth.alxprgs.tech;
    access_log off;
    error_log /var/log/nginx/sso-error.log crit;
    location ^~ /.well-known/acme-challenge/ { root /var/www/letsencrypt; }
    error_page 503 /maintenance.html;
    location = /maintenance.html {
        internal;
        root /var/www/alxprgs-sso;
        charset utf-8;
        add_header Cache-Control no-store always;
        add_header X-Content-Type-Options nosniff always;
        add_header Referrer-Policy no-referrer always;
        add_header Content-Security-Policy "default-src 'none'; style-src 'sha256-FROTsL9TSWupCm/AEtfz+v1LFhU/l2yKS3hEqT0GySM='; base-uri 'none'; form-action 'none'; frame-ancestors 'none'" always;
    }
    location / { return 503; }
}
EOF
  chmod 0644 /etc/nginx/sites-available/alxprgs-sso
  ln -sfn /etc/nginx/sites-available/alxprgs-sso /etc/nginx/sites-enabled/alxprgs-sso
  nginx -t
  systemctl reload nginx
  certbot certonly --non-interactive --agree-tos --email alxprgs@gmail.com \
    --webroot -w /var/www/letsencrypt --cert-name auth.alxprgs.tech -d auth.alxprgs.tech
fi
# Renewal is owned by our timer so failures reach Resend.
systemctl disable --now certbot.timer 2>/dev/null || true
for task in backup renew; do
  cat > "/etc/systemd/system/alxprgs-sso-$task.service" <<EOF
[Unit]
Description=ALXPRGS SSO $task
After=docker.service network-online.target
Wants=network-online.target
[Service]
Type=oneshot
UMask=0077
ExecStart=/usr/local/sbin/ssoctl $task
EOF
done
cat > /etc/systemd/system/alxprgs-sso-backup.timer <<'EOF'
[Unit]
Description=Daily SSO backup
[Timer]
OnCalendar=*-*-* 03:00:00 UTC
Persistent=true
RandomizedDelaySec=10m
[Install]
WantedBy=timers.target
EOF
cat > /etc/systemd/system/alxprgs-sso-renew.timer <<'EOF'
[Unit]
Description=SSO certificate renewal
[Timer]
OnCalendar=*-*-* 00,12:00:00 UTC
Persistent=true
RandomizedDelaySec=30m
[Install]
WantedBy=timers.target
EOF
chmod 0644 /etc/systemd/system/alxprgs-sso-{backup,renew}.{service,timer}
systemctl daemon-reload
systemctl enable --now alxprgs-sso-renew.timer
echo 'Bootstrap ready. Add the deployment public key, configure GitHub, then deploy.'
echo 'Backup timer starts after the first successful deployment.'
