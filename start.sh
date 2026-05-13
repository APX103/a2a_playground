#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

# Load host address from config.yaml
HOST_CFG=$(python3 -c "
import yaml
with open('config.yaml') as f:
    c = yaml.safe_load(f).get('host', {})
    print(c.get('host', '127.0.0.1'), c.get('port', 7860))
" 2>/dev/null || echo "127.0.0.1 7860")
HOST_HOST=$(echo "$HOST_CFG" | awk '{print $1}')
HOST_PORT=$(echo "$HOST_CFG" | awk '{print $2}')
API_URL="http://${HOST_HOST}:${HOST_PORT}"

echo "Starting A2A Playground..."
echo "Host API at ${API_URL}"

# Start agents in background (scan agent instance YAMLs)
for entry in $(uv run python -c "
import yaml
from pathlib import Path
for cfg_path in sorted(Path('agents').glob('*/*.yaml')):
    data = yaml.safe_load(cfg_path.read_text())
    print(f'{data[\"name\"]}:{data[\"type\"]}:{cfg_path}')
"); do
    IFS=':' read -r instance agent_type cfg_path <<< "$entry"
    uv run python "agents/${agent_type}/__main__.py" --config "$cfg_path" --host-url "$API_URL" &
done

# Wait for agents to be ready
sleep 2

# Start host in foreground
uv run python host/__main__.py
