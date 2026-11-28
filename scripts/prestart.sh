#!/bin/sh
set -eu
DATA="${HERMES_HOME:-/opt/data}"
mkdir -p "$DATA/memories" "$DATA/sessions" "$DATA/logs" "$DATA/skills"

# Restore persisted memory/sessions from the private dataset, if any.
if [ -n "${HF_TOKEN:-}" ] && [ -n "${HF_MEMORY_REPO:-}" ]; then
  python3 /opt/exior/scripts/sync_memory.py --restore || echo "[exior] memory restore skipped" >&2
fi

# Seed persona and config if missing or if we want a known-good default.
# Do not overwrite user memories after restore.
if [ ! -s "$DATA/SOUL.md" ]; then
  cp /opt/exior/seed/SOUL.md "$DATA/SOUL.md"
fi
if [ ! -s "$DATA/config.yaml" ]; then
  cp /opt/exior/seed/config.yaml "$DATA/config.yaml"
fi
if [ ! -s "$DATA/memories/USER.md" ] && [ -s /opt/exior/seed/memories/USER.md ]; then
  cp /opt/exior/seed/memories/USER.md "$DATA/memories/USER.md"
fi
if [ ! -e "$DATA/memories/MEMORY.md" ]; then
  cp /opt/exior/seed/memories/MEMORY.md "$DATA/memories/MEMORY.md" 2>/dev/null || touch "$DATA/memories/MEMORY.md"
fi

# Always refresh model/MCP config from the seed, keep memories intact.
# If config was restored from the dataset, leave it (user may have changed models).
# Only copy seed config when still absent — already handled above.

chown -R hermes:hermes "$DATA" 2>/dev/null || true
chmod 700 "$DATA" 2>/dev/null || true
