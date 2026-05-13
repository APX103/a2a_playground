# A2A Playground Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a standalone A2A playground with an OpenAI-format LLM helloworld agent (config-driven, multi-instance) and a Gradio-based multi-agent host with chat, agent management, agent-to-agent communication, and debug tracing.

**Architecture:** Two components — (1) an A2A agent server that proxies user messages to an OpenAI-compatible LLM, using `config.yaml` for model/endpoint/port configuration; (2) a host server that discovers remote agents via A2A protocol, maintains client connections, and exposes a Gradio UI with three tabs for chat, agent management, and agent-to-agent messaging with full debug trace.

**Tech Stack:** Python 3.12+, `uv`, `a2a-sdk`, `openai`, `gradio`, `starlette`, `uvicorn`, `pyyaml`, `httpx`

---

## File Map

| File | Responsibility |
|---|---|
| `pyproject.toml` | Project metadata, all dependencies, uv script entries |
| `config.yaml` | LLM model/endpoint, agent instances, host port |
| `agents/__init__.py` | Empty package marker |
| `agents/helloworld/__init__.py` | Empty package marker |
| `agents/helloworld/agent_executor.py` | OpenAI LLM call + A2A AgentExecutor implementation |
| `agents/helloworld/__main__.py` | A2A server entry point, reads config, starts uvicorn |
| `host/__init__.py` | Empty package marker |
| `host/config.py` | Parse `config.yaml`, provide typed config objects |
| `host/agent_manager.py` | A2A client connections, agent discovery, add/remove |
| `host/chat_handler.py` | A2A message send/receive, session state, debug trace |
| `host/ui.py` | Gradio UI with Chat, Agent Management, Agent-to-Agent tabs |
| `host/__main__.py` | Host entry point, starts Gradio server |

---

### Task 1: Project Scaffold + Config

**Files:**
- Create: `pyproject.toml`
- Create: `config.yaml`
- Create: `agents/__init__.py`
- Create: `agents/helloworld/__init__.py`
- Create: `host/__init__.py`

- [ ] **Step 1: Create `pyproject.toml`**

```toml
[project]
name = "a2a-playground"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
    "a2a-sdk>=1.0.1",
    "openai>=1.60.0",
    "gradio>=5.0.0",
    "starlette>=0.46.0",
    "uvicorn>=0.34.0",
    "sse-starlette>=2.3.0",
    "httpx>=0.28.0",
    "pyyaml>=6.0",
    "pydantic>=2.11.0",
]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[project.scripts]
agent = "agents.helloworld.__main__:main"
host = "host.__main__:main"
```

- [ ] **Step 2: Create `config.yaml`**

```yaml
llm:
  model: "gpt-4o"
  api_base: "https://api.openai.com/v1"
  api_key: "sk-your-key-here"

instances:
  - name: "agent-a"
    port: 10001
  - name: "agent-b"
    port: 10002

host:
  port: 7860
```

- [ ] **Step 3: Create empty `__init__.py` files**

```bash
touch agents/__init__.py agents/helloworld/__init__.py host/__init__.py
```

- [ ] **Step 4: Install dependencies with uv**

Run: `cd /Users/apx103/work/a2a-playground && uv sync`
Expected: Creates `.venv` and installs all deps

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "feat: project scaffold with config and dependencies"
```

---

### Task 2: Host Config Module

**Files:**
- Create: `host/config.py`

- [ ] **Step 1: Write `host/config.py`**

```python
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml


class LLMConfig:
    def __init__(self, data: dict[str, Any]) -> None:
        self.model: str = data.get("model", "gpt-4o")
        self.api_base: str = data.get("api_base", "https://api.openai.com/v1")
        self.api_key: str = data.get("api_key", os.environ.get("OPENAI_API_KEY", ""))


class InstanceConfig:
    def __init__(self, data: dict[str, Any], global_llm: dict[str, Any]) -> None:
        self.name: str = data["name"]
        self.port: int = data["port"]
        instance_llm = {**global_llm, **data.get("llm", {})}
        self.llm = LLMConfig(instance_llm)


class HostConfig:
    def __init__(self, data: dict[str, Any]) -> None:
        self.port: int = data.get("port", 7860)


class AppConfig:
    def __init__(self, path: str | Path = "config.yaml") -> None:
        with open(path) as f:
            raw = yaml.safe_load(f) or {}
        global_llm = raw.get("llm", {})
        self.llm = LLMConfig(global_llm)
        self.instances = [InstanceConfig(i, global_llm) for i in raw.get("instances", [])]
        self.host = HostConfig(raw.get("host", {}))


_config: AppConfig | None = None


def load_config(path: str | Path = "config.yaml") -> AppConfig:
    global _config
    _config = AppConfig(path)
    return _config


def get_config() -> AppConfig:
    if _config is None:
        return load_config()
    return _config
```

- [ ] **Step 2: Verify import works**

Run: `cd /Users/apx103/work/a2a-playground && uv run python -c "from host.config import load_config; c = load_config(); print(c.llm.model, [i.name for i in c.instances])"`
Expected: `gpt-4o ['agent-a', 'agent-b']`

- [ ] **Step 3: Commit**

```bash
git add host/config.py && git commit -m "feat: add host config module"
```

---

### Task 3: Helloworld Agent — Business Logic

**Files:**
- Create: `agents/helloworld/agent_executor.py`

- [ ] **Step 1: Write `agents/helloworld/agent_executor.py`**

```python
from __future__ import annotations

from openai import AsyncOpenAI

from host.config import InstanceConfig


class HelloWorldAgent:
    """Calls an OpenAI-compatible LLM with the user's message."""

    def __init__(self, config: InstanceConfig) -> None:
        self.client = AsyncOpenAI(
            api_key=config.llm.api_key,
            base_url=config.llm.api_base,
        )
        self.model = config.llm.model

    async def invoke(self, message: str) -> str:
        response = await self.client.chat.completions.create(
            model=self.model,
            messages=[{"role": "user", "content": message}],
        )
        return response.choices[0].message.content or ""
```

- [ ] **Step 2: Verify import works**

Run: `cd /Users/apx103/work/a2a-playground && uv run python -c "from agents.helloworld.agent_executor import HelloWorldAgent; print('OK')"`
Expected: `OK`

- [ ] **Step 3: Commit**

```bash
git add agents/helloworld/agent_executor.py && git commit -m "feat: add helloworld agent business logic"
```

---

### Task 4: Helloworld Agent — A2A Executor

**Files:**
- Modify: `agents/helloworld/agent_executor.py`

- [ ] **Step 1: Add A2A executor to `agents/helloworld/agent_executor.py`**

Append to the file:

```python

from a2a.helpers import new_task_from_user_message, new_text_artifact, new_text_message
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.types.a2a_pb2 import (
    TaskArtifactUpdateEvent,
    TaskState,
    TaskStatus,
    TaskStatusUpdateEvent,
)


class HelloWorldAgentExecutor(AgentExecutor):
    def __init__(self, config: InstanceConfig) -> None:
        self.agent = HelloWorldAgent(config)

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = context.current_task or new_task_from_user_message(context.message)
        await event_queue.enqueue_event(task)

        user_input = context.get_user_input()

        await event_queue.enqueue_event(
            TaskStatusUpdateEvent(
                task_id=context.task_id,
                context_id=context.context_id,
                status=TaskStatus(
                    state=TaskState.TASK_STATE_WORKING,
                    message=new_text_message("Processing request..."),
                ),
            )
        )

        result = await self.agent.invoke(user_input)

        await event_queue.enqueue_event(
            TaskArtifactUpdateEvent(
                task_id=context.task_id,
                context_id=context.context_id,
                artifact=new_text_artifact(name="result", text=result),
            )
        )

        await event_queue.enqueue_event(
            TaskStatusUpdateEvent(
                task_id=context.task_id,
                context_id=context.context_id,
                status=TaskStatus(state=TaskState.TASK_STATE_COMPLETED),
            )
        )

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        raise NotImplementedError("Cancellation not supported")
```

- [ ] **Step 2: Verify import**

Run: `cd /Users/apx103/work/a2a-playground && uv run python -c "from agents.helloworld.agent_executor import HelloWorldAgentExecutor; print('OK')"`
Expected: `OK`

- [ ] **Step 3: Commit**

```bash
git add agents/helloworld/agent_executor.py && git commit -m "feat: add A2A executor for helloworld agent"
```

---

### Task 5: Helloworld Agent — Server Entry Point

**Files:**
- Create: `agents/helloworld/__main__.py`

- [ ] **Step 1: Write `agents/helloworld/__main__.py`**

```python
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from a2a.server.apps import A2AStarletteApplication
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill
import uvicorn

from agents.helloworld.agent_executor import HelloWorldAgentExecutor
from host.config import load_config


def build_agent_card(instance_name: str, port: int) -> AgentCard:
    return AgentCard(
        name=instance_name,
        description=f"A helloworld agent ({instance_name}) powered by OpenAI-format LLM",
        version="0.1.0",
        default_input_modes=["text/plain"],
        default_output_modes=["text/plain"],
        capabilities=AgentCapabilities(streaming=True, extended_agent_card=False),
        supported_interfaces=[AgentInterface(protocol_binding="JSONRPC", url=f"http://127.0.0.1:{port}")],
        skills=[
            AgentSkill(
                id="chat",
                name="Chat",
                description="Chat with the LLM-powered agent",
                tags=["chat", "llm"],
                examples=["Hello", "What is 2+2?"],
            )
        ],
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Start a helloworld A2A agent")
    parser.add_argument("--instance", type=str, required=True, help="Instance name from config.yaml")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="Bind host")
    args = parser.parse_args()

    config_path = Path(__file__).resolve().parent.parent.parent / "config.yaml"
    config = load_config(config_path)

    instance = next((i for i in config.instances if i.name == args.instance), None)
    if instance is None:
        available = [i.name for i in config.instances]
        print(f"Unknown instance '{args.instance}'. Available: {available}", file=sys.stderr)
        sys.exit(1)

    agent_card = build_agent_card(instance.name, instance.port)
    executor = HelloWorldAgentExecutor(instance)
    request_handler = DefaultRequestHandler(
        agent_executor=executor,
        task_store=InMemoryTaskStore(),
    )

    server = A2AStarletteApplication(agent_card=agent_card, http_handler=request_handler)
    print(f"Starting {instance.name} on {args.host}:{instance.port}")
    uvicorn.run(server.build(), host=args.host, port=instance.port)


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Verify the script parses correctly**

Run: `cd /Users/apx103/work/a2a-playground && uv run python agents/helloworld/__main__.py --instance agent-a --help`
Expected: Shows help text with `--instance` argument

- [ ] **Step 3: Commit**

```bash
git add agents/helloworld/__main__.py && git commit -m "feat: add helloworld agent server entry point"
```

---

### Task 6: Host — Agent Manager

**Files:**
- Create: `host/agent_manager.py`

- [ ] **Step 1: Write `host/agent_manager.py`**

```python
from __future__ import annotations

import httpx

from a2a.client import A2ACardResolver, ClientConfig, ClientFactory
from a2a.types import AgentCard, Message, Part, Role, Task, TaskState, TextPart, TransportProtocol


class AgentConnection:
    """Wraps a single remote agent's A2A client and card."""

    def __init__(self, card: AgentCard, client) -> None:
        self.card = card
        self.client = client
        self.name = card.name
        self.url = card.url or ""

    def info_dict(self) -> dict:
        return {
            "name": self.name,
            "description": self.card.description,
            "url": self.url,
            "version": self.card.version,
            "skills": [s.id for s in (self.card.skills or [])],
        }


class AgentManager:
    """Discovers and manages connections to remote A2A agents."""

    def __init__(self) -> None:
        self.connections: dict[str, AgentConnection] = {}
        self.http_client = httpx.AsyncClient()
        config = ClientConfig(
            httpx_client=self.http_client,
            supported_transports=[TransportProtocol.jsonrpc, TransportProtocol.http_json],
        )
        self.client_factory = ClientFactory(config)

    def list_agents(self) -> list[AgentConnection]:
        return list(self.connections.values())

    def get_agent(self, name: str) -> AgentConnection | None:
        return self.connections.get(name)

    async def add_agent(self, url: str) -> AgentConnection:
        resolver = A2ACardResolver(self.http_client, url)
        card = await resolver.get_agent_card()
        if card.name in self.connections:
            return self.connections[card.name]
        client = self.client_factory.create(card)
        conn = AgentConnection(card, client)
        self.connections[card.name] = conn
        return conn

    async def remove_agent(self, name: str) -> bool:
        conn = self.connections.pop(name, None)
        if conn:
            try:
                await conn.client.close()
            except Exception:
                pass
        return conn is not None

    async def close(self) -> None:
        for conn in self.connections.values():
            try:
                await conn.client.close()
            except Exception:
                pass
        await self.http_client.aclose()
```

- [ ] **Step 2: Verify import**

Run: `cd /Users/apx103/work/a2a-playground && uv run python -c "from host.agent_manager import AgentManager; print('OK')"`
Expected: `OK`

- [ ] **Step 3: Commit**

```bash
git add host/agent_manager.py && git commit -m "feat: add agent manager with A2A client connections"
```

---

### Task 7: Host — Chat Handler

**Files:**
- Create: `host/chat_handler.py`

- [ ] **Step 1: Write `host/chat_handler.py`**

```python
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field

from a2a.types import Message, Part, Role, Task, TaskState, TextPart

from host.agent_manager import AgentConnection


@dataclass
class DebugEvent:
    timestamp: float
    event_type: str  # "send", "task_update", "response", "error"
    data: dict = field(default_factory=dict)


@dataclass
class ChatSession:
    """Tracks a conversation with a single remote agent."""
    agent_name: str
    task_id: str | None = None
    context_id: str | None = None
    message_id: str | None = None
    history: list[dict] = field(default_factory=list)  # {"role": "user"|"agent", "content": str}
    debug_log: list[DebugEvent] = field(default_factory=list)


class ChatHandler:
    """Sends messages to remote agents and manages session state."""

    def __init__(self) -> None:
        self.sessions: dict[str, ChatSession] = {}

    def get_or_create_session(self, agent_name: str) -> ChatSession:
        if agent_name not in self.sessions:
            self.sessions[agent_name] = ChatSession(agent_name=agent_name)
        return self.sessions[agent_name]

    async def send_message(
        self, conn: AgentConnection, text: str, session: ChatSession | None = None
    ) -> str:
        if session is None:
            session = self.get_or_create_session(conn.name)

        now = time.time()

        if not session.message_id:
            session.message_id = str(uuid.uuid4())

        message = Message(
            role=Role.user,
            parts=[Part(root=TextPart(text=text))],
            message_id=session.message_id,
            context_id=session.context_id,
            task_id=session.task_id,
        )

        session.debug_log.append(DebugEvent(
            timestamp=now,
            event_type="send",
            data={"text": text, "message_id": session.message_id, "context_id": session.context_id, "task_id": session.task_id},
        ))
        session.history.append({"role": "user", "content": text})

        try:
            last_task: Task | None = None
            async for event in conn.client.send_message(message):
                if isinstance(event, Message):
                    response_text = self._extract_text(event)
                    session.history.append({"role": "agent", "content": response_text})
                    session.debug_log.append(DebugEvent(
                        timestamp=time.time(), event_type="response",
                        data={"source": "message", "text": response_text},
                    ))
                    return response_text
                task = event[0] if isinstance(event, tuple) else event
                last_task = task
                session.debug_log.append(DebugEvent(
                    timestamp=time.time(),
                    event_type="task_update",
                    data={"state": str(task.status.state), "task_id": task.id, "context_id": task.context_id},
                ))
                if task.context_id:
                    session.context_id = task.context_id
                if task.id:
                    session.task_id = task.id

            if last_task:
                response_text = self._extract_task_text(last_task)
                session.history.append({"role": "agent", "content": response_text})
                session.debug_log.append(DebugEvent(
                    timestamp=time.time(), event_type="response",
                    data={"source": "task", "state": str(last_task.status.state), "text": response_text},
                ))
                return response_text

            return "(no response)"

        except Exception as e:
            session.debug_log.append(DebugEvent(
                timestamp=time.time(), event_type="error", data={"error": str(e)},
            ))
            return f"Error: {e}"

    def get_debug_trace(self, session: ChatSession) -> str:
        lines = []
        for ev in session.debug_log:
            ts = time.strftime("%H:%M:%S", time.localtime(ev.timestamp))
            if ev.event_type == "send":
                lines.append(f"[{ts}] SEND: {ev.data['text']}")
                lines.append(f"  message_id={ev.data.get('message_id')} context_id={ev.data.get('context_id')}")
            elif ev.event_type == "task_update":
                lines.append(f"[{ts}] STATE: {ev.data['state']}")
                lines.append(f"  task_id={ev.data.get('task_id')} context_id={ev.data.get('context_id')}")
            elif ev.event_type == "response":
                lines.append(f"[{ts}] RESPONSE ({ev.data.get('source')}): {ev.data['text'][:200]}")
            elif ev.event_type == "error":
                lines.append(f"[{ts}] ERROR: {ev.data['error']}")
        return "\n".join(lines) if lines else "(no trace yet)"

    @staticmethod
    def _extract_text(message: Message) -> str:
        parts = []
        for p in message.parts:
            if p.root.kind == "text":
                parts.append(p.root.text)
        return "\n".join(parts) if parts else "(empty)"

    @staticmethod
    def _extract_task_text(task: Task) -> str:
        parts = []
        if task.status and task.status.message:
            for p in task.status.message.parts:
                if p.root.kind == "text":
                    parts.append(p.root.text)
        for artifact in (task.artifacts or []):
            for p in artifact.parts:
                if p.root.kind == "text":
                    parts.append(p.root.text)
        return "\n".join(parts) if parts else "(empty)"
```

- [ ] **Step 2: Verify import**

Run: `cd /Users/apx103/work/a2a-playground && uv run python -c "from host.chat_handler import ChatHandler; print('OK')"`
Expected: `OK`

- [ ] **Step 3: Commit**

```bash
git add host/chat_handler.py && git commit -m "feat: add chat handler with session state and debug trace"
```

---

### Task 8: Host — Gradio UI

**Files:**
- Create: `host/ui.py`

- [ ] **Step 1: Write `host/ui.py`**

This file creates the three-tab Gradio interface. Key design:
- Chat tab: agent dropdown + chatbot + textbox + debug trace panel
- Agent Management tab: URL input + add button + agent list + remove button
- Agent-to-Agent tab: source/target dropdowns + message input + debug output

```python
from __future__ import annotations

import gradio as gr

from host.agent_manager import AgentManager
from host.chat_handler import ChatHandler


def build_ui(manager: AgentManager, chat_handler: ChatHandler) -> gr.Blocks:
    with gr.Blocks(title="A2A Playground", theme=gr.themes.Soft()) as app:
        gr.Markdown("# A2A Playground")

        with gr.Tab("Chat"):
            with gr.Row():
                with gr.Column(scale=1):
                    agent_dropdown = gr.Dropdown(
                        label="Target Agent", choices=[], interactive=True
                    )
                    refresh_agents_btn = gr.Button("Refresh Agents", size="sm")
                with gr.Column(scale=3):
                    chatbot = gr.Chatbot(height=400)
                    msg_input = gr.Textbox(
                        label="Message", placeholder="Type a message...", show_label=False
                    )
                    send_btn = gr.Button("Send")
                    clear_btn = gr.Button("Clear Chat", variant="stop")
            debug_trace = gr.Textbox(label="Debug Trace", lines=8, interactive=False)

        with gr.Tab("Agent Management"):
            with gr.Row():
                url_input = gr.Textbox(label="Agent URL", placeholder="http://localhost:10001", scale=3)
                add_btn = gr.Button("Add Agent", variant="primary")
            agent_table = gr.Dataframe(
                headers=["Name", "Description", "URL", "Skills"],
                label="Connected Agents",
                interactive=False,
            )
            with gr.Row():
                remove_name = gr.Textbox(label="Agent Name to Remove", scale=2)
                remove_btn = gr.Button("Remove", variant="stop")

        with gr.Tab("Agent-to-Agent"):
            with gr.Row():
                src_dropdown = gr.Dropdown(label="Source Agent (from)", choices=[], interactive=True)
                tgt_dropdown = gr.Dropdown(label="Target Agent (to)", choices=[], interactive=True)
            a2a_input = gr.Textbox(label="Message", placeholder="Message from source to target...")
            a2a_send_btn = gr.Button("Send")
            a2a_debug = gr.Textbox(label="Debug Trace", lines=10, interactive=False)

        # --- State ---
        chat_sessions = gr.State({})

        # --- Helpers ---
        def get_agent_choices():
            return [c.name for c in manager.list_agents()]

        def get_agent_table():
            rows = []
            for c in manager.list_agents():
                info = c.info_dict()
                rows.append([info["name"], info["description"], info["url"], ", ".join(info["skills"])])
            return rows if rows else []

        def update_dropdowns():
            choices = get_agent_choices()
            return gr.update(choices=choices, value=choices[0] if choices else None)

        # --- Chat Tab Callbacks ---
        async def on_refresh():
            choices = get_agent_choices()
            return gr.update(choices=choices, value=choices[0] if choices else None)

        async def on_send_chat(agent_name, message, history, sessions):
            if not agent_name or not message:
                return history, "", sessions, "(no agent or message)"

            conn = manager.get_agent(agent_name)
            if conn is None:
                return history, "", sessions, f"Agent '{agent_name}' not found"

            session = chat_handler.get_or_create_session(agent_name)
            response = await chat_handler.send_message(conn, message, session)

            history = history or []
            history.append({"role": "user", "content": message})
            history.append({"role": "assistant", "content": response})
            trace = chat_handler.get_debug_trace(session)

            return history, "", sessions, trace

        async def on_clear_chat(agent_name):
            if agent_name and agent_name in chat_handler.sessions:
                del chat_handler.sessions[agent_name]
            return [], "(cleared)"

        refresh_agents_btn.click(on_refresh, outputs=[agent_dropdown])
        send_btn.click(
            on_send_chat,
            inputs=[agent_dropdown, msg_input, chatbot, chat_sessions],
            outputs=[chatbot, msg_input, chat_sessions, debug_trace],
        )
        msg_input.submit(
            on_send_chat,
            inputs=[agent_dropdown, msg_input, chatbot, chat_sessions],
            outputs=[chatbot, msg_input, chat_sessions, debug_trace],
        )
        clear_btn.click(on_clear_chat, inputs=[agent_dropdown], outputs=[chatbot, debug_trace])

        # --- Agent Management Callbacks ---
        async def on_add_agent(url):
            if not url:
                return get_agent_table(), *update_dropdowns(), *update_dropdowns()
            try:
                await manager.add_agent(url)
            except Exception as e:
                return get_agent_table(), *update_dropdowns(), *update_dropdowns()
            return get_agent_table(), *update_dropdowns(), *update_dropdowns()

        async def on_remove_agent(name):
            if name:
                await manager.remove_agent(name)
            return get_agent_table(), *update_dropdowns(), *update_dropdowns()

        add_btn.click(
            on_add_agent, inputs=[url_input],
            outputs=[agent_table, agent_dropdown, src_dropdown, tgt_dropdown],
        )
        remove_btn.click(
            on_remove_agent, inputs=[remove_name],
            outputs=[agent_table, agent_dropdown, src_dropdown, tgt_dropdown],
        )

        # --- Agent-to-Agent Callbacks ---
        async def on_a2a_send(src_name, tgt_name, message):
            if not src_name or not tgt_name or not message:
                return "(select both agents and type a message)"

            src_conn = manager.get_agent(src_name)
            tgt_conn = manager.get_agent(tgt_name)
            if not src_conn or not tgt_conn:
                return "Agent not found"

            session = chat_handler.get_or_create_session(f"a2a-{src_name}-{tgt_name}")
            response = await chat_handler.send_message(tgt_conn, message, session)
            trace = chat_handler.get_debug_trace(session)
            return f"From {src_name} -> {tgt_name}:\n{response}\n\n---\nDebug Trace:\n{trace}"

        a2a_send_btn.click(on_a2a_send, inputs=[src_dropdown, tgt_dropdown, a2a_input], outputs=[a2a_debug])

    return app
```

- [ ] **Step 2: Verify import**

Run: `cd /Users/apx103/work/a2a-playground && uv run python -c "from host.ui import build_ui; print('OK')"`
Expected: `OK`

- [ ] **Step 3: Commit**

```bash
git add host/ui.py && git commit -m "feat: add Gradio UI with Chat, Agent Management, and Agent-to-Agent tabs"
```

---

### Task 9: Host — Entry Point

**Files:**
- Create: `host/__main__.py`

- [ ] **Step 1: Write `host/__main__.py`**

```python
from __future__ import annotations

import asyncio
from pathlib import Path

import gradio as gr

from host.agent_manager import AgentManager
from host.chat_handler import ChatHandler
from host.config import load_config
from host.ui import build_ui


def main() -> None:
    config_path = Path(__file__).resolve().parent.parent / "config.yaml"
    config = load_config(config_path)

    manager = AgentManager()
    chat_handler = ChatHandler()

    async def add_config_agents():
        for instance in config.instances:
            url = f"http://127.0.0.1:{instance.port}"
            try:
                await manager.add_agent(url)
                print(f"Connected to {instance.name} at {url}")
            except Exception as e:
                print(f"Failed to connect to {instance.name} at {url}: {e}")

    # Auto-connect to configured instances
    asyncio.get_event_loop().run_until_complete(add_config_agents())

    app = build_ui(manager, chat_handler)
    print(f"Starting host UI on http://127.0.0.1:{config.host.port}")
    app.launch(server_name="127.0.0.1", server_port=config.host.port)

    # Cleanup
    asyncio.get_event_loop().run_until_complete(manager.close())


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Verify import**

Run: `cd /Users/apx103/work/a2a-playground && uv run python -c "from host.__main__ import main; print('OK')"`
Expected: `OK`

- [ ] **Step 3: Commit**

```bash
git add host/__main__.py && git commit -m "feat: add host entry point with auto-connect"
```

---

### Task 10: Integration Test

- [ ] **Step 1: Start an agent instance**

Run in terminal 1:
```bash
cd /Users/apx103/work/a2a-playground && uv run python agents/helloworld/__main__.py --instance agent-a
```
Expected: `Starting agent-a on 127.0.0.1:10001`

- [ ] **Step 2: Start the host**

Run in terminal 2:
```bash
cd /Users/apx103/work/a2a-playground && uv run python host/__main__.py
```
Expected: `Connected to agent-a at http://127.0.0.1:10001` then `Starting host UI on http://127.0.0.1:7860`

- [ ] **Step 3: Verify the UI loads**

Open `http://127.0.0.1:7860` in browser. Verify:
- Chat tab shows agent-a in dropdown
- Agent Management tab shows agent-a in the table
- Sending "hello" in chat returns an LLM response and debug trace appears

- [ ] **Step 4: Test multi-instance**

Run in terminal 3:
```bash
cd /Users/apx103/work/a2a-playground && uv run python agents/helloworld/__main__.py --instance agent-b
```
Then refresh agents in the host UI. Verify agent-b appears.

- [ ] **Step 5: Test Agent-to-Agent**

In the Agent-to-Agent tab, select agent-a as source and agent-b as target, send a message. Verify debug trace shows the full flow.

- [ ] **Step 6: Final commit (if any fixes needed)**

```bash
git add -A && git commit -m "fix: integration test fixes"
```
