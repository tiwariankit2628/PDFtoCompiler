#!/usr/bin/env bash
# Release a tagged commit with a one-command rollback path.
#
#   sudo -u parikshara REPO_URL=git@github.com:you/PDFtoCompiler.git ./deploy/deploy.sh v1.0.4
#
# Layout (created on first run):
#   /var/www/parikshara/releases/<stamp>/   code, one per release
#   /var/www/parikshara/shared/.env         secrets, outside every release
#   /var/www/parikshara/shared/media/       uploads, outside every release
#   /var/www/parikshara/shared/venv/        one virtualenv for all releases
#   /var/www/parikshara/current -> releases/<stamp>
set -euo pipefail

BASE=${BASE:-/var/www/parikshara}
REPO_URL=${REPO_URL:-}
REF="${1:-}"
SERVICE=${SERVICE:-parikshara}
PYTHON=${PYTHON:-python3.12}
PORT=${PORT:-8001}
KEEP=${KEEP:-3}
SHARED="$BASE/shared"
RELEASES="$BASE/releases"
CURRENT="$BASE/current"

if [[ -z "$REF" ]]; then
  echo "usage: REPO_URL=<git url> $0 <tag-or-branch>" >&2
  exit 2
fi
if [[ -z "$REPO_URL" ]]; then
  echo "REPO_URL is not set (the git URL the server may clone)." >&2
  exit 2
fi

STAMP=$(date +%Y%m%d-%H%M%S)
NEW="$RELEASES/$STAMP"
PREVIOUS=""
if [[ -L "$CURRENT" ]]; then PREVIOUS=$(readlink -f "$CURRENT"); fi

mkdir -p "$RELEASES" "$SHARED"
if [[ ! -d "$SHARED/repo/.git" ]]; then
  echo "==> cloning $REPO_URL into shared/repo"
  git clone --quiet "$REPO_URL" "$SHARED/repo"
fi
git -C "$SHARED/repo" fetch --quiet --tags --prune origin
git -C "$SHARED/repo" rev-parse --verify --quiet "$REF^{commit}" >/dev/null \
  || { echo "Unknown ref: $REF" >&2; exit 2; }

echo "==> extracting $REF into releases/$STAMP"
mkdir -p "$NEW"
git -C "$SHARED/repo" archive "$REF" | tar -x -C "$NEW"

if [[ ! -f "$SHARED/.env" ]]; then
  echo "==> creating shared/.env from the production template"
  cp "$NEW/deploy/env.production.example" "$SHARED/.env"
  chmod 600 "$SHARED/.env"
  echo "!! edit $SHARED/.env before the site can start correctly"
fi
ln -sfn "$SHARED/.env" "$NEW/.env"

mkdir -p "$SHARED/media" "$SHARED/private_practice"
ln -sfn "$SHARED/media" "$NEW/media"
ln -sfn "$SHARED/private_practice" "$NEW/private_practice"

if [[ ! -x "$SHARED/venv/bin/python" ]]; then
  echo "==> creating $SHARED/venv with $PYTHON"
  "$PYTHON" -m venv "$SHARED/venv"
fi
VENV_PY="$SHARED/venv/bin/python"

echo "==> installing dependencies"
"$VENV_PY" -m pip install --quiet --upgrade pip
"$VENV_PY" -m pip install --quiet -r "$NEW/requirements.txt"

cd "$NEW"
echo "==> database migrations"
"$VENV_PY" manage.py migrate --noinput
echo "==> collecting static"
"$VENV_PY" manage.py collectstatic --noinput >/dev/null

echo "==> production checks"
"$VENV_PY" manage.py deployment_check || {
  echo "deployment_check failed: this release was not activated." >&2
  rm -rf "$NEW"
  exit 1
}

echo "==> switching current -> releases/$STAMP"
ln -sfn "$NEW" "$CURRENT.tmp"
mv -Tf "$CURRENT.tmp" "$CURRENT"

restart_unit() {
  if [[ $(id -u) -eq 0 ]]; then
    systemctl restart "$1"
  elif sudo -n systemctl restart "$1" 2>/dev/null; then
    :
  else
    echo "Cannot restart $1: run as root, or grant passwordless sudo for systemctl" >&2
    return 1
  fi
}

echo "==> restarting $SERVICE"
restart_unit "$SERVICE"
for unit in parikshara-celery parikshara-beat; do
  if systemctl list-unit-files "$unit.service" >/dev/null 2>&1; then
    restart_unit "$unit" || true
  fi
done

echo "==> waiting for /healthz/"
healthy=0
for _ in $(seq 1 20); do
  if curl -fsS "http://127.0.0.1:$PORT/healthz/" >/dev/null 2>&1; then healthy=1; break; fi
  sleep 1
done
if [[ "$healthy" != "1" ]]; then
  echo "health check failed. Rolling back." >&2
  if [[ -n "$PREVIOUS" ]]; then
    ln -sfn "$PREVIOUS" "$CURRENT"
    restart_unit "$SERVICE" || true
  fi
  exit 1
fi

echo "==> smoke test"
if ! "$VENV_PY" "$CURRENT/manage.py" smoke_test; then
  echo "smoke test failed. Rolling back to ${PREVIOUS:-nothing}." >&2
  if [[ -n "$PREVIOUS" ]]; then
    ln -sfn "$PREVIOUS" "$CURRENT"
    restart_unit "$SERVICE" || true
  fi
  exit 1
fi

echo "==> pruning old releases (keeping $KEEP)"
mapfile -t OLD < <(ls -1dt "$RELEASES"/*/ 2>/dev/null | tail -n +$((KEEP + 1)))
for dir in "${OLD[@]:-}"; do
  [[ -n "$dir" && "$(readlink -f "$dir")" != "$(readlink -f "$CURRENT")" ]] && rm -rf "$dir"
done

echo "Released $REF as $(basename "$NEW")"
