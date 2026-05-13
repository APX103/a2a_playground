"""Host entry point — wires layers and starts services."""

from __future__ import annotations

import asyncio
import threading
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn

from host.api.app import create_app
from host.api.mcp_server import create_mcp_server
from host.config import load_config
from host.core.messaging import MessageBus
from host.core.registry import Registry
from host.core.tracing import Tracer
from host.data.database import Database
from host.data.repository import AgentRepo, MessageRepo, TaskRepo, TraceRepo

_state: dict = {}


def _load_config():
    config_path = Path(__file__).resolve().parent.parent / "config.yaml"
    return load_config(config_path)


async def _init(config):
    db = Database(config.host.database_path)
    await db.connect()

    agent_repo = AgentRepo(db)
    task_repo = TaskRepo(db)
    message_repo = MessageRepo(db)
    trace_repo = TraceRepo(db)

    tracer = Tracer(trace_repo)
    registry = Registry(agent_repo)
    message_bus = MessageBus(registry, tracer, message_repo, task_repo)

    # Restore previously-registered agents from DB instead of scanning config
    await registry.restore_connections()

    return db, registry, message_bus, task_repo, message_repo, tracer


def _add_ui_routes(app, html_path: Path):
    """Add static file routes and SPA fallback for the React UI."""
    from starlette.routing import Mount, Route
    from starlette.staticfiles import StaticFiles
    from starlette.responses import FileResponse

    ui_dir = html_path.parent
    if (ui_dir / "assets").exists():
        app.routes.append(
            Mount("/assets", app=StaticFiles(directory=str(ui_dir / "assets")), name="assets")
        )
    for name in ("favicon.svg", "icons.svg", "vite.svg"):
        if (ui_dir / name).exists():

            def make_handler(p: Path):
                def handler(request):
                    return FileResponse(str(p))
                return handler

            app.routes.append(Route(f"/{name}", make_handler(ui_dir / name), methods=["GET"]))

    def serve_index(request):
        return FileResponse(str(html_path))

    app.routes.append(Route("/", serve_index, methods=["GET"]))
    app.routes.append(Route("/{path:path}", serve_index, methods=["GET"]))


@asynccontextmanager
async def _api_lifespan(app):
    config = _load_config()
    components = await _init(config)
    _state.update(
        zip(
            ["db", "registry", "message_bus", "task_repo", "message_repo", "tracer"],
            components,
        )
    )

    from host.api.chat import create_chat_route
    from host.api.discovery import create_discovery_routes
    from host.api.proxy import create_proxy_routes
    from starlette.routing import Mount, Route

    discovery_routes = create_discovery_routes(
        _state["registry"],
        _state["task_repo"],
        _state["tracer"],
        message_repo=_state["message_repo"],
        admin_token=config.host.admin_token,
        page_size=config.host.page_size,
    )
    proxy_routes = create_proxy_routes(_state["registry"])
    chat_routes = create_chat_route(_state["message_bus"])

    api_routes = [
        Route(path.removeprefix("/api"), endpoint, methods=methods)
        for path, endpoint, methods in discovery_routes
    ] + [
        Route(path.removeprefix("/api"), endpoint, methods=methods)
        for path, endpoint, methods in chat_routes
    ]
    agent_routes = [
        Route(path, endpoint, methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"])
        for path, endpoint in proxy_routes
    ]

    html_path = Path(__file__).resolve().parent / "ui" / "index.html"
    app.routes.append(Mount("/api", routes=api_routes))
    app.routes.append(Mount("/agent", routes=agent_routes))
    if html_path.exists():
        _add_ui_routes(app, html_path)

    yield

    await components[0].close()


@asynccontextmanager
async def _mcp_lifespan(app):
    config = _load_config()
    components = await _init(config)
    _state.update(
        zip(
            ["db", "registry", "message_bus", "task_repo", "message_repo", "tracer"],
            components,
        )
    )

    from host.api.mcp_server import create_mcp_server

    mcp = create_mcp_server(_state["registry"], _state["message_bus"])
    mcp_app = mcp.sse_app()
    for route in (mcp_app.routes if hasattr(mcp_app, "routes") else []):
        app.routes.append(route)

    yield

    await components[0].close()


def _create_api_app():
    from starlette.applications import Starlette

    return Starlette(lifespan=_api_lifespan)


def _create_mcp_app():
    from starlette.applications import Starlette

    return Starlette(lifespan=_mcp_lifespan)


def main() -> None:
    config = _load_config()

    async def _run():
        db, registry, message_bus, task_repo, message_repo, tracer = await _init(config)

        html_path = Path(__file__).resolve().parent / "ui" / "index.html"
        api_app = create_app(
            registry,
            task_repo,
            tracer,
            message_bus,
            message_repo=message_repo,
            html_path=html_path,
            admin_token=config.host.admin_token,
            page_size=config.host.page_size,
            agent_stale_seconds=config.host.agent_stale_seconds,
        )
        api_port = config.host.port

        mcp = create_mcp_server(registry, message_bus)
        mcp_port = config.host.port + 1
        mcp_app = mcp.sse_app()

        mcp_thread = threading.Thread(
            target=uvicorn.run,
            args=(mcp_app,),
            kwargs={"host": config.host.host, "port": mcp_port, "log_level": "warning"},
            daemon=True,
        )
        mcp_thread.start()
        print(f"MCP server at http://127.0.0.1:{mcp_port}/sse")

        api_thread = threading.Thread(
            target=uvicorn.run,
            args=(api_app,),
            kwargs={"host": config.host.host, "port": api_port, "log_level": "info"},
            daemon=True,
        )
        api_thread.start()
        print(f"API server at http://127.0.0.1:{api_port}/api/agents")
        print(f"UI at http://127.0.0.1:{api_port}/")

        await registry.close()
        await db.close()

    asyncio.run(_run())


if __name__ == "__main__":
    main()
