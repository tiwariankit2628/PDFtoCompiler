#!/usr/bin/env bash
# One-shot server bootstrap for PARIKSHARA on Ubuntu 24.04.
#
#   sudo REPO_URL=https://github.com/<you>/PDFtoCompiler.git \
#        DOMAIN=yourname.duckdns.org EMAIL=you@gmail.com \
#        bash deploy/bootstrap.sh
#
# Add BRANCH=some-branch to deploy a branch instead of the default branch (useful
# while the main branch is behind a review branch).
#
# It installs packages, creates the app user, PostgreSQL and Redis, writes a
# production .env (secrets generated here, never printed), installs systemd and
# nginx, issues a Let's Encrypt certificate, then runs the first release.
# Safe to re-run: every step checks before it changes anything.
set -euo pipefail

REPO_URL=${REPO_URL:-}
BRANCH=${BRANCH:-}
DOMAIN=${DOMAIN:-}
EMAIL=${EMAIL:-}
APP=parikshara
BASE=/var/www/$APP
SHARED=$BASE/shared
PYTHON=python3

if [[ $(id -u) -ne 0 ]]; then
  echo "Run this with sudo." >&2
  exit 2
fi
[[ -z "$DOMAIN" ]] && read -rp "Domain (DuckDNS name or your domain): " DOMAIN
[[ -z "$EMAIL" ]] && read -rp "Email for Let's Encrypt notices: " EMAIL
[[ -z "$REPO_URL" ]] && read -rp "Git URL this server may clone: " REPO_URL
DOMAIN=${DOMAIN//https:\/\//}; DOMAIN=${DOMAIN//http:\/\//}; DOMAIN=${DOMAIN%%/*}
[[ -n "$DOMAIN" && -n "$EMAIL" && -n "$REPO_URL" ]] || { echo "Domain, email and REPO_URL are required." >&2; exit 2; }

step() { printf '\n==> %s\n' "$1"; }

step "Base packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip git nginx postgresql redis-server \
    certbot python3-certbot-nginx ufw curl sudo >/dev/null

step "Firewall"
ufw allow OpenSSH >/dev/null
ufw allow 'Nginx Full' >/dev/null
ufw --force enable >/dev/null

step "App user and directories"
id -u "$APP" >/dev/null 2>&1 || adduser --disabled-password --gecos "" "$APP"
usermod -aG www-data "$APP"
mkdir -p "$BASE/releases" "$SHARED"
chown -R "$APP":www-data "$BASE"

step "PostgreSQL"
DB_PASSWORD=""
if [[ -f "$SHARED/.env" ]]; then
  DB_PASSWORD=$(grep -m1 '^DB_PASSWORD=' "$SHARED/.env" | cut -d= -f2- || true)
fi
[[ -n "$DB_PASSWORD" ]] || DB_PASSWORD=$("$PYTHON" -c "import secrets;print(secrets.token_urlsafe(24))")
runuser -u postgres -- psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='$APP'" | grep -q 1 \
  || runuser -u postgres -- psql -c "CREATE USER $APP WITH PASSWORD '$DB_PASSWORD';"
runuser -u postgres -- psql -tAc "SELECT 1 FROM pg_database WHERE datname='$APP'" | grep -q 1 \
  || runuser -u postgres -- psql -c "CREATE DATABASE $APP OWNER $APP;"
runuser -u postgres -- psql -c "ALTER USER $APP WITH PASSWORD '$DB_PASSWORD';" >/dev/null
runuser -u postgres -- psql -c "ALTER SYSTEM SET timezone = 'UTC';" >/dev/null
systemctl restart postgresql

step "Redis"
sed -i 's/^# maxmemory .*/maxmemory 256mb/' /etc/redis/redis.conf
sed -i 's/^# maxmemory-policy .*/maxmemory-policy allkeys-lru/' /etc/redis/redis.conf
systemctl enable --now redis-server >/dev/null
systemctl restart redis-server

step "Code"
# BRANCH is optional: leave it unset to deploy the repository's default branch.
if [[ -n "$BRANCH" ]]; then
  echo "Deploying branch: $BRANCH"
fi
if [[ ! -d "$SHARED/repo/.git" ]]; then
  runuser -u "$APP" -- git clone --quiet ${BRANCH:+--branch "$BRANCH"} "$REPO_URL" "$SHARED/repo"
else
  runuser -u "$APP" -- git -C "$SHARED/repo" fetch --quiet --all --tags --prune
  if [[ -n "$BRANCH" ]]; then
    runuser -u "$APP" -- git -C "$SHARED/repo" checkout --quiet "$BRANCH"
    runuser -u "$APP" -- git -C "$SHARED/repo" pull --quiet --ff-only origin "$BRANCH" || true
  fi
fi

step "Production .env"
if [[ -f "$SHARED/.env" ]]; then
  echo "Keeping the existing $SHARED/.env"
else
  SECRET_KEY=$("$PYTHON" -c "import secrets;print(secrets.token_urlsafe(64))")
  TOTP_KEY=$("$PYTHON" -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())" 2>/dev/null || "$PYTHON" -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())")
  echo
  read -rp "Support Gmail address (blank to skip email for now): " MAIL_USER
  MAIL_PASS=""
  if [[ -n "$MAIL_USER" ]]; then
    read -rsp "Google app password (typing is hidden): " MAIL_PASS; echo
  fi
  umask 077
  cat > "$SHARED/.env" <<ENV
DEBUG=False
SECRET_KEY=$SECRET_KEY
ALLOWED_HOSTS=$DOMAIN
CSRF_TRUSTED_ORIGINS=https://$DOMAIN
PUBLIC_BASE_URL=https://$DOMAIN
TRUST_PROXY_HTTPS=True
X_FRAME_OPTIONS=DENY

DB_ENGINE=postgres
DB_NAME=$APP
DB_USER=$APP
DB_PASSWORD=$DB_PASSWORD
DB_HOST=127.0.0.1
DB_PORT=5432

EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=smtp.gmail.com
EMAIL_PORT=587
EMAIL_USE_TLS=True
EMAIL_USE_SSL=False
EMAIL_HOST_USER=$MAIL_USER
EMAIL_HOST_PASSWORD=$MAIL_PASS
DEFAULT_FROM_EMAIL="PARIKSHARA <$MAIL_USER>"
EMAIL_DAILY_LIMIT=450

FOUNDER_TOTP_ENCRYPTION_KEY=$TOTP_KEY

ALLOW_TEST_PAYMENT_CREDITS=False
RAZORPAY_KEY_ID=
RAZORPAY_KEY_SECRET=
RAZORPAY_WEBHOOK_SECRET=

CELERY_ALWAYS_EAGER=False
CELERY_BROKER_URL=redis://127.0.0.1:6379/0

SENTRY_DSN=
SENTRY_ENVIRONMENT=production
ENV
  unset SECRET_KEY TOTP_KEY MAIL_PASS DB_PASSWORD
  chown "$APP":www-data "$SHARED/.env"
  chmod 600 "$SHARED/.env"
  echo "Wrote $SHARED/.env (secrets are not printed). Back it up in a password manager."
fi
mkdir -p "$SHARED/media" "$SHARED/private_practice"
chown -R "$APP":www-data "$SHARED/media" "$SHARED/private_practice"

step "Deploy permissions"
cat > /etc/sudoers.d/parikshara-deploy <<SUDO
$APP ALL=(root) NOPASSWD: /usr/bin/systemctl restart parikshara
$APP ALL=(root) NOPASSWD: /usr/bin/systemctl restart parikshara-celery
$APP ALL=(root) NOPASSWD: /usr/bin/systemctl restart parikshara-beat
$APP ALL=(root) NOPASSWD: /usr/bin/systemctl reload nginx
SUDO
chmod 440 /etc/sudoers.d/parikshara-deploy
visudo -cf /etc/sudoers.d/parikshara-deploy >/dev/null

step "systemd units"
install -m 644 "$SHARED/repo/deploy/systemd/parikshara.service" /etc/systemd/system/
install -m 644 "$SHARED/repo/deploy/systemd/parikshara-celery.service" /etc/systemd/system/
install -m 644 "$SHARED/repo/deploy/systemd/parikshara-beat.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable parikshara parikshara-celery parikshara-beat >/dev/null

step "nginx"
sed "s/parikshara\.example/$DOMAIN/g" "$SHARED/repo/deploy/nginx/parikshara.conf" \
  > /etc/nginx/sites-available/parikshara
ln -sfn /etc/nginx/sites-available/parikshara /etc/nginx/sites-enabled/parikshara
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl reload nginx

step "DNS check for $DOMAIN"
resolved=$(getent hosts "$DOMAIN" | awk '{print $1; exit}')
public_ip=$(curl -fsS --max-time 10 https://api.ipify.org || true)
if [[ -n "$resolved" && -n "$public_ip" && "$resolved" != "$public_ip" ]]; then
  echo "WARNING: $DOMAIN points at $resolved but this server is $public_ip."
  echo "Fix the DNS record, then re-run this script (it is safe to repeat)."
fi
if [[ -z "$resolved" ]]; then
  echo "WARNING: $DOMAIN does not resolve yet. Create the record, then re-run."
fi

step "HTTPS certificate"
if [[ -n "$resolved" ]]; then
  certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos -m "$EMAIL" --redirect || {
    echo "certbot failed. Fix DNS/port 80 and re-run this script." >&2
  }
else
  echo "Skipped: no DNS answer yet."
fi

step "First release"
runuser -u "$APP" -- env REPO_URL="$REPO_URL" bash "$SHARED/repo/deploy/deploy.sh" HEAD || {
  echo
  echo "The release did not complete. Read the output above, fix .env if needed, then:"
  echo "  sudo -u $APP REPO_URL=$REPO_URL $SHARED/repo/deploy/deploy.sh HEAD"
  exit 1
}

step "Backups"
mkdir -p /var/backups/$APP
chown "$APP" /var/backups/$APP
CRON=$(cat <<CRON
15 2 * * * pg_dump -Fc $APP > /var/backups/$APP/db-\$(date +\%F).dump
30 2 * * * tar czf /var/backups/$APP/media-\$(date +\%F).tar.gz -C $SHARED media private_practice
45 2 * * * find /var/backups/$APP -type f -mtime +7 -delete
CRON
)
( runuser -u "$APP" -- crontab -l 2>/dev/null | grep -v "$APP/db-" | grep -v "media-" ; echo "$CRON" ) \
  | runuser -u "$APP" -- crontab -

cat <<DONE

Deployed. Open https://$DOMAIN and check the padlock.

Before inviting students:
  1. sudo -u $APP $SHARED/venv/bin/python $BASE/current/manage.py smoke_test --url https://$DOMAIN
  2. sudo -u $APP $SHARED/venv/bin/python $BASE/current/manage.py deployment_check
  3. sudo -u $APP $SHARED/venv/bin/python $BASE/current/manage.py setup_founder   (or founder_access --qr)
  4. Register a test account and confirm the verification email arrives.
  5. Copy /var/backups/$APP off the server (rclone to R2/B2) and restore one dump once.

Editing $SHARED/.env later: restart with
  sudo systemctl restart parikshara parikshara-celery parikshara-beat
DONE
