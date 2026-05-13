# A2A Playground Design

## Goal

Create a standalone A2A playground in `~/work/a2a-playground/` with:
1. A helloworld A2A Agent powered by OpenAI-format LLMs (config-driven model/endpoint)
2. A multi-agent Host with Gradio Web UI for chat, agent management, and agent-to-agent communication

## Project Structure

```
a2a-playground/
├── pyproject.toml                  # uv project, unified deps
├── config.yaml                     # global config (model, ports, instances)
├── agents/
│   └── helloworld/
│       ├── __init__.py
│       ├── __main__.py             # server entry: uv run agents/helloworld/ --instance <name>
│       └── agent_executor.py       # business logic + A2A executor
└── host/
    ├── __init__.py
    ├── __main__.py                 # entry: uv run host/
    ├── config.py                   # read config.yaml
    ├── agent_manager.py            # agent discovery & connection management
    ├── chat_handler.py             # A2A message send/receive, session context
    └── ui.py                       # Gradio Web UI
```

## Config (`config.yaml`)

```yaml
llm:
  model: "openai/gpt-4o"
  api_base: "https://api.openai.com/v1"
  api_key: "sk-..."

instances:
  - name: "agent-a"
    port: 10001
  - name: "agent-b"
    port: 10002

host:
  port: 8080
```

- Global `llm` section sets defaults; each instance can optionally override
- `uv run agents/helloworld/ --instance agent-a` starts instance on port 10001
- Multiple instances from one codebase, each independently addressable

## Component Design

### 1. Helloworld Agent (`agents/helloworld/`)

- Uses `openai` SDK directly (compatible with any OpenAI-format API)
- Runs as A2A Server (JSON-RPC over HTTP, same as repo's helloworld sample)
- Receives user message -> forwards to OpenAI-format LLM -> returns response
- Reads LLM config from `config.yaml`
- Standalone: can be accessed by any A2A client, not just the host

### 2. Host (`host/`)

#### Gradio UI - Three Tabs

**Chat Tab:**
- Left panel: select target agent from discovered agents
- Right panel: chat window with multi-turn support, streaming output
- Below chat: debug trace panel showing full A2A message flow:
  - Send timestamp, request payload
  - Task state transitions (working -> completed/input-required/failed)
  - Response payload (raw Part data)

**Agent Management Tab:**
- Add/remove remote agent URLs
- Display discovered AgentCard info (name, description, capabilities)
- Connection status (healthy/error)

**Agent-to-Agent Tab:**
- Source agent dropdown + target agent dropdown
- Message input
- Shows the full request/response flow with debug details

#### Core Modules

- `config.py` — Parse `config.yaml`, provide config objects
- `agent_manager.py` — Manage A2A client connections, resolve AgentCards, add/remove agents
- `chat_handler.py` — Wrap A2A message send/receive, maintain session context (task_id, context_id, message_id), emit debug trace events

## Tech Stack

| Component | Choice |
|---|---|
| Package manager | `uv` |
| HTTP server (agent) | `uvicorn` + `starlette` |
| A2A protocol | `a2a-sdk` |
| LLM client | `openai` SDK (OpenAI-compatible) |
| Web UI | `gradio` |
| Config | `pyyaml` + `config.yaml` |
| Type validation | `pydantic` (via a2a-sdk) |

## Key Design Decisions

1. **Direct `openai` SDK over `litellm`** — Simpler dependency, user's explicit requirement for OpenAI-format
2. **A2A protocol for all agent communication** — Standard protocol, ecosystem compatible
3. **One codebase, multiple instances** — Config-driven port/name, easy to scale
4. **Debug trace in UI** — Full message flow visibility for every request
5. **Standalone agents** — Each agent is independently accessible via A2A protocol
