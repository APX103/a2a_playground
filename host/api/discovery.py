"""Discovery API — pure data query, no proxy logic."""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse

from host.core.registry import Registry
from host.core.tracing import Tracer
from host.data.repository import MessageRepo, TaskRepo


CAPABILITIES = {
    "name": "a2a-playground-host",
    "version": "1.0.0",
    "protocol_version": "a2a-1.0",
    "endpoints": {
        "discovery": {
            "list_agents": "GET /api/agents",
            "get_agent": "GET /api/agents/{name}",
            "get_capabilities": "GET /api/capabilities",
            "register_agent": "POST /api/agents/register",
        },
        "messaging": {
            "send_message": "POST /agent/{name}",
            "send_streaming": "POST /agent/{name} (Accept: text/event-stream)",
            "description": "Send A2A JSON-RPC SendMessageRequest to target agent",
        },
        "tracing": {
            "get_task_trace": "GET /api/tasks/{task_id}/trace",
            "get_context_trace": "GET /api/traces/{context_id}",
            "list_tasks": "GET /api/tasks",
        },
    },
    "message_format": {
        "request": {
            "method": "POST",
            "content_type": "application/json",
            "body_schema": "A2A JSON-RPC SendMessageRequest (jsonrpc, method, params)",
            "example": {
                "jsonrpc": "2.0",
                "id": "uuid",
                "method": "sendStreamingMessage",
                "params": {
                    "message": {
                        "role": "user",
                        "parts": [{"kind": "text", "text": "hello"}],
                        "contextId": "optional-session-id",
                    }
                },
            },
        },
        "response": {
            "content_type": "text/event-stream",
            "event_types": ["message", "task", "statusUpdate", "artifactUpdate"],
            "description": "SSE stream with A2A protocol payloads",
        },
    },
    "tool_definitions": [
        {
            "type": "function",
            "function": {
                "name": "list_agents",
                "description": "List all available agents and their skills",
                "parameters": {"type": "object", "properties": {}},
            }
        },
        {
            "type": "function",
            "function": {
                "name": "send_to_agent",
                "description": "Send a message to another agent via the host",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "agent_name": {"type": "string", "description": "Target agent name"},
                        "message": {"type": "string", "description": "Message to send"},
                    },
                    "required": ["agent_name", "message"],
                },
            }
        },
        {
            "type": "function",
            "function": {
                "name": "get_agent_info",
                "description": "Get detailed info about a specific agent",
                "parameters": {
                    "type": "object",
                    "properties": {"agent_name": {"type": "string"}},
                    "required": ["agent_name"],
                },
            }
        },
    ],
    "required_headers": {"A2A-Version": "1.0"},
    "authentication": None,
}


def _get_admin_token(request: Request) -> str:
    return request.headers.get("X-Admin-Token", "")


def _admin_required(config_token: str):
    def wrapper(request: Request):
        if not config_token:
            return JSONResponse({"error": "admin not configured"}, status_code=403)
        token = _get_admin_token(request)
        if token != config_token:
            return JSONResponse({"error": "invalid admin token"}, status_code=401)
        return None
    return wrapper


def create_discovery_routes(registry: Registry, task_repo: TaskRepo, tracer: Tracer, message_repo: MessageRepo | None = None, admin_token: str = "", page_size: int = 20, agent_stale_seconds: int = 300):
    _check_admin = _admin_required(admin_token)

    async def list_agents(request: Request):
        agents = await registry.list_agents()
        result = []
        for r in agents:
            result.append({
                "name": r.name,
                "description": "",
                "url": f"/agent/{r.name}",
                "status": r.status,
                "type": r.type,
                "skills": _json_load(r.skills_json) if r.skills_json else [],
            })
            conn = registry.get_client(r.name)
            if conn:
                result[-1]["description"] = conn.card.description
                result[-1]["version"] = conn.card.version
        return JSONResponse(result)

    async def get_agent(request: Request):
        name = request.path_params["name"]
        record = await registry.get_agent(name)
        if record is None:
            return JSONResponse({"error": f"Agent '{name}' not found"}, status_code=404)
        conn = registry.get_client(name)
        info = {
            "name": record.name,
            "description": conn.card.description if conn else "",
            "url": f"/agent/{name}",
            "status": record.status,
            "type": record.type,
            "version": conn.card.version if conn else "",
            "skills": _json_load(record.skills_json) if record.skills_json else [],
            "error_message": record.error_message,
            "agent_card_json": record.agent_card_json or "{}",
        }
        return JSONResponse(info)

    async def get_capabilities(request: Request):
        return JSONResponse(CAPABILITIES)

    async def list_tasks(request: Request):
        agent_name = request.query_params.get("agent_name")
        state = request.query_params.get("state")
        search = request.query_params.get("search")
        page = int(request.query_params.get("page", 1))
        size = int(request.query_params.get("size", page_size))
        if size > 100:
            size = 100
        tasks, total = await task_repo.list(agent_name=agent_name, state=state, search=search, page=page, size=size)
        return JSONResponse({
            "items": [
                {
                    "local_task_id": t.local_task_id,
                    "display_id": (t.server_task_id or t.local_task_id)[:12],
                    "agent_name": t.agent_name,
                    "state": t.state,
                    "context_id": t.context_id,
                    "created_at": t.created_at,
                    "updated_at": t.updated_at,
                }
                for t in tasks
            ],
            "total": total,
            "page": page,
            "size": size,
        })

    async def get_task_trace(request: Request):
        task_id = request.path_params["task_id"]
        trace = await tracer.get_debug_trace(task_id)
        return JSONResponse({"task_id": task_id, "trace": trace})

    async def get_context_trace(request: Request):
        context_id = request.path_params["context_id"]
        trace = await tracer.get_debug_trace_by_context(context_id)
        return JSONResponse({"context_id": context_id, "trace": trace})

    async def get_context_messages(request: Request):
        if message_repo is None:
            return JSONResponse({"error": "message repo not available"}, status_code=500)
        context_id = request.path_params["context_id"]
        msgs = await message_repo.get_by_context(context_id)
        return JSONResponse([
            {
                "id": m.id,
                "task_id": m.task_id,
                "role": m.role,
                "content": m.content,
                "timestamp": m.timestamp,
            }
            for m in msgs
        ])

    async def list_contexts(request: Request):
        agent_name = request.query_params.get("agent_name")
        db = task_repo._db.db
        params: list = []
        where = "WHERE context_id IS NOT NULL"
        if agent_name:
            where += " AND agent_name = ?"
            params.append(agent_name)
        cursor = await db.execute(
            f"""SELECT context_id, agent_name, COUNT(*) as task_count,
                MAX(updated_at) as latest_at, MAX(state) as latest_state
                FROM tasks {where}
                GROUP BY context_id, agent_name
                ORDER BY latest_at DESC""",
            params,
        )
        rows = await cursor.fetchall()
        await cursor.close()
        result = []
        for r in rows:
            ctx_id = r["context_id"]
            if not ctx_id:
                continue
            agent_name = r["agent_name"]
            if "->" in agent_name:
                agent_name = agent_name.split("->", 1)[1]
            result.append({
                "context_id": ctx_id,
                "agent_name": agent_name,
                "task_count": r["task_count"],
                "latest_at": r["latest_at"],
                "latest_state": r["latest_state"],
            })
        return JSONResponse(result)

    async def update_agent_card(request: Request):
        auth_error = _check_admin(request)
        if auth_error:
            return auth_error
        name = request.path_params["name"]
        body = await request.json()
        record = await registry.get_agent(name)
        if record is None:
            return JSONResponse({"error": f"Agent '{name}' not found"}, status_code=404)
        from host.data.repository import AgentRepo
        agent_repo = registry._repo
        card_json = body.get("agent_card_json", "{}")
        record.agent_card_json = card_json
        await agent_repo.upsert(record)
        conn = registry.get_client(name)
        if conn:
            # Update in-memory card description if parsed
            try:
                import json
                card_data = json.loads(card_json)
                if hasattr(conn.card, "description"):
                    conn.card.description = card_data.get("description", conn.card.description)
                if hasattr(conn.card, "version"):
                    conn.card.version = card_data.get("version", conn.card.version)
                if hasattr(conn.card, "skills") and "skills" in card_data:
                    # Skills are complex objects; skip in-memory update for now
                    pass
            except Exception:
                pass
        return JSONResponse({"ok": True})

    async def register_agent(request: Request):
        """Agent self-registration endpoint."""
        body = await request.json()
        name = body.get("name", "").strip()
        agent_type = body.get("type", "").strip()
        port = body.get("port")
        url = body.get("url", "").strip()
        skills = body.get("skills", [])
        secret = body.get("secret", "").strip()

        if not name:
            return JSONResponse({"error": "name required"}, status_code=400)
        if not agent_type:
            return JSONResponse({"error": "type required"}, status_code=400)
        if port is None:
            return JSONResponse({"error": "port required"}, status_code=400)

        # derive URL from caller if not provided
        # Respect X-Forwarded-For so agents behind a reverse proxy get the correct IP.
        if not url:
            forwarded = request.headers.get("x-forwarded-for", "")
            if forwarded:
                client_host = forwarded.split(",")[0].strip()
            else:
                client_host = request.client.host if request.client else "127.0.0.1"
            url = f"http://{client_host}:{port}"

        # Check idempotency before calling register_agent so we can report re_registered
        existing = await registry.get_agent(name)
        is_re_registration = existing is not None and secret and existing.secret == secret

        try:
            conn = await registry.register_agent(
                name=name,
                agent_type=agent_type,
                url=url,
                port=int(port),
                skills=skills,
                secret=secret,
                stale_seconds=agent_stale_seconds,
            )
        except ValueError as e:
            if "already registered" in str(e):
                return JSONResponse({"error": str(e)}, status_code=409)
            return JSONResponse({"error": str(e)}, status_code=400)
        except Exception as e:
            return JSONResponse({"error": str(e)}, status_code=500)

        return JSONResponse({
            "ok": True,
            "name": conn.name,
            "url": url,
            "status": "connected",
            "re_registered": is_re_registration,
        })

    async def add_agent(request: Request):
        """Legacy manual-add endpoint (kept for backward compat).
        Now proxies to register_agent if possible, otherwise falls back to connect_agent_by_url.
        """
        body = await request.json()
        url = body.get("url", "").strip()
        if not url:
            return JSONResponse({"error": "url required"}, status_code=400)

        # If the caller also passed name/type/port/skills, try full registration first
        name = body.get("name", "").strip()
        agent_type = body.get("type", "").strip() or body.get("agent_type", "").strip()
        port = body.get("port")
        skills = body.get("skills", [])

        if name and agent_type and port is not None:
            try:
                conn = await registry.register_agent(
                    name=name,
                    agent_type=agent_type,
                    url=url,
                    port=int(port),
                    skills=skills,
                )
                return JSONResponse({
                    "ok": True,
                    "name": conn.name,
                    "url": url,
                    "status": "connected",
                })
            except ValueError as e:
                if "already registered" in str(e):
                    return JSONResponse({"error": str(e)}, status_code=409)
                # fall through to legacy connect_agent_by_url
            except Exception:
                pass  # fall through

        try:
            await registry.connect_agent_by_url(url)
            return JSONResponse({"ok": True})
        except Exception as e:
            return JSONResponse({"error": str(e)}, status_code=500)

    async def remove_agent(request: Request):
        name = request.path_params["name"]
        await registry.disconnect_agent(name)
        return JSONResponse({"ok": True})

    return [
        ("/api/agents", list_agents, ["GET"]),
        ("/api/agents/register", register_agent, ["POST"]),
        ("/api/agents", add_agent, ["POST"]),
        ("/api/agents/{name}", get_agent, ["GET"]),
        ("/api/agents/{name}", remove_agent, ["DELETE"]),
        ("/api/agents/{name}/card", update_agent_card, ["PUT"]),
        ("/api/capabilities", get_capabilities, ["GET"]),
        ("/api/tasks", list_tasks, ["GET"]),
        ("/api/tasks/{task_id}/trace", get_task_trace, ["GET"]),
        ("/api/traces/{context_id}", get_context_trace, ["GET"]),
        ("/api/contexts", list_contexts, ["GET"]),
        ("/api/contexts/{context_id}/messages", get_context_messages, ["GET"]),
    ]


def _json_load(s: str) -> list | dict:
    try:
        return __import__("json").loads(s)
    except (__import__("json").JSONDecodeError, TypeError):
        return []
