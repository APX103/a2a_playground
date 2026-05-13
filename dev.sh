#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

HOST_PORT=$(python3 -c "
import yaml
with open('config.yaml') as f:
    print(yaml.safe_load(f).get('host', {}).get('port', 7860))
" 2>/dev/null || echo "7860")
API_URL="http://127.0.0.1:${HOST_PORT}"

echo "=== A2A Playground (dev mode) ==="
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

# Start agents (each in its own uvicorn --reload process)
for entry in $(uv run python -c "
from host.config import load_config
from pathlib import Path
c = load_config(Path('.').resolve() / 'config.yaml')
for i in c.instances:
    print(f'{i.name}:{i.type}:{i.port}')
"); do
    instance="${entry%%:*}"
    rest="${entry#*:}"
    agent_type="${rest%%:*}"
    port="${rest##*:}"
    echo "Starting agent: ${instance} (${agent_type}) on port ${port}"
    A2A_INSTANCE_NAME="$instance" A2A_HOST_URL="$API_URL" \
        uv run uvicorn "agents.${agent_type}.__main__:create_app" \
        --factory --reload --reload-dir "agents/${agent_type}" --reload-dir host \
        --host 127.0.0.1 --port "$port" &
done

sleep 2

# Start host API (reload) — serves both API and UI
uv run uvicorn "host.__main__:_create_api_app" \
    --factory --reload --reload-dir host \
    --host 127.0.0.1 --port "${HOST_PORT}" &

# Start host MCP (reload)
uv run uvicorn "host.__main__:_create_mcp_app" \
    --factory --reload --reload-dir host \
    --host 127.0.0.1 --port "$((HOST_PORT + 1))" &

echo "All services started. Watching for file changes..."
wait
