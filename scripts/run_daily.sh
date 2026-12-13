#!/usr/bin/env bash
# Daily fetch, Markdown digest and ntfy alert. Launchd and manual runs share it.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

PY="./.venv/bin/python"
if [ ! -x "$PY" ]; then
  echo "missing venv interpreter: $PY" >&2
  exit 1
fi

# The endpoint lives in an env file outside the repository.
ENV_FILE="${BID_RADAR_ENV_FILE:-$HOME/.config/bid-radar.env}"
if [ -f "$ENV_FILE" ]; then
  set -a
  . "$ENV_FILE"
  set +a
fi

mkdir -p reports logs
today="$(date +%F)"

"$PY" radar.py fetch >> logs/fetch.log 2>&1
"$PY" radar.py digest --days 14 --out "reports/digest-$today.md" >> logs/digest.log 2>&1
"$PY" notify.py >> logs/notify.log 2>&1
