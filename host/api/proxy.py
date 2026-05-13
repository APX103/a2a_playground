"""Reverse proxy — forwards requests to agents' real endpoints."""

from __future__ import annotations

import httpx
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse

from host.core.registry import Registry

_client: httpx.AsyncClient | None = None


def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=300.0)
    return _client


async def close_client():
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


def create_proxy_routes(registry: Registry):
    async def proxy_request(request: Request):
        name = request.path_params["name"]
        path = request.path_params.get("path", "")
        conn = registry.get_client(name)
        if conn is None:
            return JSONResponse({"error": f"Agent '{name}' not found"}, status_code=404)

        target_url = conn.url
        if path:
            target_url = f"{conn.url.rstrip('/')}/{path}"
        if request.query_params:
            target_url += f"?{request.query_params}"

        body = await request.body()

        headers = {}
        for key, value in request.headers.items():
            kl = key.lower()
            if kl not in ("host", "content-length", "connection", "accept-encoding"):
                headers[key] = value
        if "a2a-version" not in headers and "A2A-Version" not in headers:
            headers["A2A-Version"] = "1.0"

        accepts_sse = "text/event-stream" in request.headers.get("accept", "")
        http_client = _get_client()

        if accepts_sse:
            # Use send() / aread() to fetch headers without context-manager
            # so the StreamingResponse can consume the body later.
            req = http_client.build_request(
                method=request.method, url=target_url,
                headers=headers, content=body,
            )
            proxy_resp = await http_client.send(req, stream=True)

            resp_headers = {
                k: v for k, v in proxy_resp.headers.items()
                if k.lower() not in ("transfer-encoding", "content-encoding", "connection")
            }

            async def _stream():
                try:
                    async for chunk in proxy_resp.aiter_raw():
                        yield chunk
                finally:
                    await proxy_resp.aclose()

            return StreamingResponse(
                _stream(),
                status_code=proxy_resp.status_code,
                headers=resp_headers,
                media_type=proxy_resp.headers.get("content-type"),
            )
        else:
            proxy_resp = await http_client.request(
                method=request.method, url=target_url,
                headers=headers, content=body,
            )
            resp_headers = {
                k: v for k, v in proxy_resp.headers.items()
                if k.lower() not in ("transfer-encoding", "content-encoding", "connection")
            }
            return Response(
                content=proxy_resp.content,
                status_code=proxy_resp.status_code,
                headers=resp_headers,
            )

    return [
        ("/{name}/{path:path}", proxy_request),
        ("/{name}", proxy_request),
    ]
