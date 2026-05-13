"""Starlette main app — mounts all HTTP routes."""

from __future__ import annotations

from pathlib import Path

from starlette.applications import Starlette
from starlette.responses import FileResponse
from starlette.routing import Mount, Route

from host.api.chat import create_chat_route
from host.api.discovery import create_discovery_routes
from host.api.proxy import create_proxy_routes
from host.core.messaging import MessageBus
from host.core.registry import Registry
from host.core.tracing import Tracer
from host.data.repository import TaskRepo


def create_app(
    registry: Registry,
    task_repo: TaskRepo,
    tracer: Tracer,
    message_bus: MessageBus | None = None,
    html_path: str | Path | None = None,
) -> Starlette:
    discovery_routes = create_discovery_routes(registry, task_repo, tracer)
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
        _html = str(html_path)
        def serve_index(request):
            return FileResponse(_html)
        routes.append(Route("/", serve_index, methods=["GET"]))

    return Starlette(routes=routes)
