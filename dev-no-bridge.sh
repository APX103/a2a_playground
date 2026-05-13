#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

HOST_CFG=$(python3 -c "
import yaml
with open('config.yaml') as f:
    c = yaml.safe_load(f).get('host', {})
    print(c.get('host', '127.0.0.1'), c.get('port', 7860))
" 2>/dev/null || echo "127.0.0.1 7860")
HOST_HOST=$(echo "$HOST_CFG" | awk '{print $1}')
HOST_PORT=$(echo "$HOST_CFG" | awk '{print $2}')
API_URL="http://${HOST_HOST}:${HOST_PORT}"

echo "=== A2A Playground (dev mode, no bridge) ==="
echo "API & UI   ${API_URL}"
echo "MCP       http://127.0.0.1:$((HOST_PORT + 1))/sse"
echo "---"

cleanup() {
    echo ""
    echo "Shutting down..."
    kill $(jobs -p) 2>/dev/null
    wait 2>/dev/null
}
trap cleanup EXIT

# Start agents (scan agent instance YAMLs)
for entry in $(uv run python -c "
import yaml
from pathlib import Path
for cfg_path in sorted(Path('agents').glob('*/*.yaml')):
    data = yaml.safe_load(cfg_path.read_text())
    print(f'{data[\"name\"]}:{data[\"type\"]}:{data[\"port\"]}:{cfg_path}')
"); do
    IFS=':' read -r instance agent_type port cfg_path <<< "$entry"
    if [ "$agent_type" = "bridge" ]; then
        echo "Skipping bridge agent: ${instance}"
        continue
    fi
    echo "Starting agent: ${instance} (${agent_type}) on port ${port}"
    A2A_CONFIG_PATH="$cfg_path" A2A_HOST_URL="$API_URL" \
        uv run uvicorn "agents.${agent_type}.__main__:create_app" \
        --factory --reload --reload-dir "agents/${agent_type}" --reload-dir host \
        --host "$HOST_HOST" --port "$port" &
done

sleep 2

# Start host API (reload) — serves both API and UI
uv run uvicorn "host.__main__:_create_api_app" \
    --factory --reload --reload-dir host \
    --host "$HOST_HOST" --port "${HOST_PORT}" &

# Start host MCP (reload)
uv run uvicorn "host.__main__:_create_mcp_app" \
    --factory --reload --reload-dir host \
    --host "$HOST_HOST" --port "$((HOST_PORT + 1))" &

echo "All services started. Watching for file changes..."
wait
