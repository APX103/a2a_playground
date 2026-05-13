#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

# Load host port from config.yaml
HOST_PORT=$(python3 -c "
import yaml
with open('config.yaml') as f:
    print(yaml.safe_load(f).get('host', {}).get('port', 7860))
" 2>/dev/null || echo "7860")
API_URL="http://127.0.0.1:${HOST_PORT}"

echo "Starting A2A Playground..."
echo "Host API at ${API_URL}"

# Start agents in background (dispatch by type)
for entry in $(uv run python -c "
from host.config import load_config
from pathlib import Path
c = load_config(Path('.').resolve() / 'config.yaml')
for i in c.instances:
    print(f'{i.name}:{i.type}')
"); do
    instance="${entry%%:*}"
    agent_type="${entry##*:}"
    uv run python "agents/${agent_type}/__main__.py" --instance "$instance" --host-url "$API_URL" &
done

# Wait for agents to be ready
sleep 2

# Start host in foreground
uv run python host/__main__.py
