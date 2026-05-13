"""Starlette main app — mounts all HTTP routes."""

from __future__ import annotations

from pathlib import Path

from starlette.applications import Starlette
from starlette.responses import FileResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from host.api.chat import create_chat_route
from host.api.discovery import create_discovery_routes
from host.api.proxy import create_proxy_routes
from host.core.messaging import MessageBus
from host.core.registry import Registry
from host.core.tracing import Tracer
from host.data.repository import MessageRepo, TaskRepo


def create_app(
    registry: Registry,
    task_repo: TaskRepo,
    tracer: Tracer,
    message_bus: MessageBus | None = None,
    message_repo: MessageRepo | None = None,
    html_path: str | Path | None = None,
    admin_token: str = "",
    page_size: int = 20,
    agent_stale_seconds: int = 300,
) -> Starlette:
    discovery_routes = create_discovery_routes(registry, task_repo, tracer, message_repo=message_repo, admin_token=admin_token, page_size=page_size, agent_stale_seconds=agent_stale_seconds)
    proxy_routes = create_proxy_routes(registry)

    all_routes = [
        Route(path.removeprefix("/api"), endpoint, methods=methods)
        for path, endpoint, methods in discovery_routes
    ]

    if message_bus is not None:
        chat_routes = create_chat_route(message_bus)
        all_routes.extend(
            Route(path.removeprefix("/api"), endpoint, methods=methods)
            for path, endpoint, methods in chat_routes
        )

    agent_routes = [
        Route(path, endpoint, methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"])
        for path, endpoint in proxy_routes
    ]

    routes = [
        Mount("/api", routes=all_routes),
        Mount("/agent", routes=agent_routes),
    ]

    if html_path:
        ui_dir = Path(html_path).parent
        # Serve static assets from Vite build
        if (ui_dir / "assets").exists():
            routes.append(Mount("/assets", app=StaticFiles(directory=str(ui_dir / "assets")), name="assets"))
        # Serve other root-level static files (favicon, etc.)
        for name in ("favicon.svg", "icons.svg", "vite.svg"):
            if (ui_dir / name).exists():
                def make_handler(p: Path):
                    def handler(request):
                        return FileResponse(str(p))
                    return handler
                routes.append(Route(f"/{name}", make_handler(ui_dir / name), methods=["GET"]))
        # SPA fallback: all other paths -> index.html
        def serve_index(request):
            return FileResponse(str(html_path))
        routes.append(Route("/", serve_index, methods=["GET"]))
        routes.append(Route("/{path:path}", serve_index, methods=["GET"]))

    return Starlette(routes=routes)
