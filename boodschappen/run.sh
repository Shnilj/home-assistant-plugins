#!/usr/bin/with-contenv bashio
# with-contenv puts the container environment back, SUPERVISOR_TOKEN included.
# A plain bash shebang runs with s6's cleaned environment: no token, and every
# call to Home Assistant comes back 401.
set -e

export LOG_LEVEL="$(bashio::config 'log_level')"
export PORT="${PORT:-8095}"
export PYTHONPATH="/opt/boodschappen"
export PYTHONUNBUFFERED=1

if [ -z "${SUPERVISOR_TOKEN:-}" ]; then
    bashio::log.warning "SUPERVISOR_TOKEN is empty: Home Assistant calls will fail."
fi

cd /opt/boodschappen
exec python3 -m app.main
