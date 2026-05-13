#!/usr/bin/env bash
cd "$(dirname "$0")"

echo "Stopping A2A Playground..."

# Kill all uv processes running agent or host
pkill -f "agents/helloworld/__main__" 2>/dev/null || true
pkill -f "agents/bridge/__main__" 2>/dev/null || true
pkill -f "agents/claude_code/__main__" 2>/dev/null || true
pkill -f "host/__main__" 2>/dev/null || true

echo "Done."
