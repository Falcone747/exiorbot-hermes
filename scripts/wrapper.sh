#!/bin/sh
set -eu
# Render sets PORT (default 10000). Hugging Face uses 7860. Bind 0.0.0.0 either way.
export HERMES_DASHBOARD="${HERMES_DASHBOARD:-1}"
export HERMES_DASHBOARD_HOST="${HERMES_DASHBOARD_HOST:-0.0.0.0}"
export HERMES_DASHBOARD_PORT="${PORT:-${HERMES_DASHBOARD_PORT:-10000}}"
export HERMES_TIMEZONE="${HERMES_TIMEZONE:-Europe/Paris}"
export HERMES_MODEL="${HERMES_MODEL:-nvidia/nemotron-3-ultra-550b-a55b:free}"
export HERMES_HOME="${HERMES_HOME:-/opt/data}"

# Prefer explicit public URL, then Render's, then HF's default.
if [ -z "${HERMES_DASHBOARD_PUBLIC_URL:-}" ]; then
  if [ -n "${RENDER_EXTERNAL_URL:-}" ]; then
    export HERMES_DASHBOARD_PUBLIC_URL="$RENDER_EXTERNAL_URL"
  fi
fi

# Trim malloc arenas on the 512 MB free plan.
export MALLOC_ARENA_MAX="${MALLOC_ARENA_MAX:-1}"

/opt/exior/scripts/prestart.sh

# Memory sync: free disks are ephemeral. Push every 2 minutes and on SIGTERM.
if [ -n "${HF_TOKEN:-}" ] && [ -n "${HF_MEMORY_REPO:-}" ]; then
  python3 /opt/exior/scripts/sync_memory.py --loop --interval 120 >/opt/data/logs/memory-sync.log 2>&1 &
fi

exec /opt/hermes/docker/entrypoint-dispatch.sh gateway run
