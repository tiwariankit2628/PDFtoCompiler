#!/usr/bin/env bash
# One-command rollback to the previously released directory.
set -euo pipefail
BASE=${BASE:-/var/www/parikshara}
RELEASES="$BASE/releases"
CURRENT="$BASE/current"
SERVICE=${SERVICE:-parikshara}
PORT=${PORT:-8001}

target=${1:-}
if [[ -z "$target" ]]; then
  target=$(ls -1dt "$RELEASES"/*/ 2>/dev/null | sed -n 2p)
fi
[[ -n "$target" && -d "$target" ]] || { echo "No previous release found." >&2; exit 1; }

echo "Rolling back to $(basename "${target%/}")"
ln -sfn "${target%/}" "$CURRENT.tmp"
mv -Tf "$CURRENT.tmp" "$CURRENT"
sudo systemctl restart "$SERVICE" || systemctl restart "$SERVICE"
for _ in $(seq 1 20); do
  curl -fsS "http://127.0.0.1:$PORT/healthz/" >/dev/null 2>&1 && { echo "Rollback healthy."; exit 0; }
  sleep 1
done
echo "Rollback finished but /healthz/ is not answering. Check journalctl -u $SERVICE -n 50" >&2
exit 1
