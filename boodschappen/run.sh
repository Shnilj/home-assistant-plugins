#!/usr/bin/env bash
set -euo pipefail

OPTIONS="/data/options.json"

if [ -f "${OPTIONS}" ]; then
    export LOG_LEVEL="$(jq -r '.log_level // "info"' "${OPTIONS}")"
fi

export PORT="${PORT:-8095}"
export PYTHONPATH="/opt/boodschappen"
export PYTHONUNBUFFERED=1

cd /opt/boodschappen
exec python3 -m app.main
