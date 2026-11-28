#!/bin/sh
set -eu
# Clever Cloud (and similar) expect a public listener on $PORT (8080).
# Hermes 0.23+ always requires login on a non-loopback bind, and
# HERMES_DASHBOARD_INSECURE no longer disables that gate. Bind the
# dashboard on loopback only, with no public URL, so auth stays off,
# and put an unauthenticated HTTP/WS proxy on $PORT.
export HERMES_DASHBOARD="${HERMES_DASHBOARD:-1}"
export HERMES_DASHBOARD_HOST="127.0.0.1"
export HERMES_DASHBOARD_PORT="${HERMES_DASHBOARD_INTERNAL_PORT:-9119}"
export HERMES_TIMEZONE="${HERMES_TIMEZONE:-Europe/Paris}"
export HERMES_MODEL="${HERMES_MODEL:-nvidia/nemotron-3-ultra-550b-a55b:free}"
export HERMES_HOME="${HERMES_HOME:-/opt/data}"

# A public URL re-enables the auth gate even on a loopback bind. Unset it.
unset HERMES_DASHBOARD_PUBLIC_URL || true
unset HERMES_DASHBOARD_BASIC_AUTH_USERNAME || true
unset HERMES_DASHBOARD_BASIC_AUTH_PASSWORD || true
unset HERMES_DASHBOARD_BASIC_AUTH_SECRET || true

export MALLOC_ARENA_MAX="${MALLOC_ARENA_MAX:-1}"

/opt/exior/scripts/prestart.sh

if [ -n "${HF_TOKEN:-}" ] && [ -n "${HF_MEMORY_REPO:-}" ]; then
  python3 /opt/exior/scripts/sync_memory.py --loop --interval 120 >/opt/data/logs/memory-sync.log 2>&1 &
fi

PUBLIC_PORT="${PORT:-8080}"
PY="/opt/hermes/.venv/bin/python3"
if [ ! -x "$PY" ]; then
  PY="python3"
fi
# setsid so the proxy survives exec of the s6 entrypoint
setsid "$PY" /opt/exior/scripts/public_proxy.py \
  --listen 0.0.0.0 --port "$PUBLIC_PORT" \
  --upstream-host 127.0.0.1 --upstream-port "$HERMES_DASHBOARD_PORT" \
  >/opt/data/logs/public-proxy.log 2>&1 </dev/null &

exec /opt/hermes/docker/entrypoint-dispatch.sh gateway run
