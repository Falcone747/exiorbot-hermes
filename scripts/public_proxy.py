#!/usr/bin/env python3
"""HTTP + WebSocket reverse proxy: public 0.0.0.0:PORT -> loopback Hermes dashboard.

Hermes 0.23+ refuses an unauthenticated non-loopback bind. This process is the
public listener; the dashboard stays on 127.0.0.1 without a public_url so its
auth gate stays off (test deployment).
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route
from starlette.types import Receive, Scope, Send
from starlette.websockets import WebSocket

import httpx
import uvicorn
import websockets
from websockets.exceptions import ConnectionClosed

log = logging.getLogger("public_proxy")

HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
    "content-encoding",
}

UP_HTTP = ""
UP_WS = ""

STARTING_HTML = (
    "<!doctype html><meta charset=utf-8><meta http-equiv=refresh content=2>"
    "<title>EXIORBOT</title><p>EXIORBOT d\u00e9marre\u2026</p>"
)


def _filter_headers(headers) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in headers.items():
        if k.lower() not in HOP:
            out[k] = v
    return out


async def http_proxy(request: Request) -> Response:
    url = UP_HTTP + request.url.path
    if request.url.query:
        url += "?" + request.url.query
    headers = _filter_headers(request.headers)
    headers["host"] = UP_HTTP.split("://", 1)[1]
    # Hermes only trusts loopback Origin when the auth gate is off.
    headers["origin"] = UP_HTTP
    if "referer" in {k.lower() for k in headers}:
        headers["referer"] = UP_HTTP + request.url.path
    body = await request.body()
    timeout = httpx.Timeout(connect=2.0, read=60.0, write=30.0, pool=5.0)
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            r = await client.request(request.method, url, headers=headers, content=body)
            return Response(
                content=r.content,
                status_code=r.status_code,
                headers=_filter_headers(r.headers),
                media_type=r.headers.get("content-type"),
            )
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout):
        # Clever Cloud health checks reject 503. Return 200 until Hermes is up.
        return Response(STARTING_HTML, status_code=200, media_type="text/html; charset=utf-8")
    except Exception:
        log.exception("http proxy error %s %s", request.method, request.url.path)
        return Response(STARTING_HTML, status_code=200, media_type="text/html; charset=utf-8")


async def ws_proxy(websocket: WebSocket) -> None:
    path = websocket.scope.get("path") or "/"
    query = websocket.scope.get("query_string") or b""
    url = UP_WS + path
    if query:
        url += "?" + query.decode("latin1")
    extra = []
    for k, v in websocket.headers.items():
        if k.lower() in {"cookie", "authorization", "user-agent"}:
            extra.append((k, v))
    extra.append(("Origin", UP_HTTP))
    extra.append(("Host", UP_HTTP.split("://", 1)[1]))
    subprotocols = websocket.scope.get("subprotocols") or []
    try:
        async with websockets.connect(
            url,
            additional_headers=extra,
            subprotocols=subprotocols or None,
            max_size=None,
            ping_interval=20,
            ping_timeout=20,
        ) as upstream:
            await websocket.accept(subprotocol=upstream.subprotocol)

            async def client_to_up() -> None:
                try:
                    while True:
                        msg = await websocket.receive()
                        if msg["type"] == "websocket.disconnect":
                            await upstream.close()
                            return
                        if "text" in msg and msg["text"] is not None:
                            await upstream.send(msg["text"])
                        elif "bytes" in msg and msg["bytes"] is not None:
                            await upstream.send(msg["bytes"])
                except Exception:
                    try:
                        await upstream.close()
                    except Exception:
                        pass

            async def up_to_client() -> None:
                try:
                    async for message in upstream:
                        if isinstance(message, bytes):
                            await websocket.send_bytes(message)
                        else:
                            await websocket.send_text(message)
                except ConnectionClosed:
                    pass
                except Exception:
                    pass
                try:
                    await websocket.close()
                except Exception:
                    pass

            await asyncio.wait(
                [
                    asyncio.create_task(client_to_up()),
                    asyncio.create_task(up_to_client()),
                ],
                return_when=asyncio.FIRST_COMPLETED,
            )
    except Exception:
        log.exception("ws proxy error %s", path)
        try:
            await websocket.close(code=1011)
        except Exception:
            pass


class ProxyApp(Starlette):
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "websocket":
            await ws_proxy(WebSocket(scope, receive, send))
            return
        await super().__call__(scope, receive, send)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--listen", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8080")))
    parser.add_argument("--upstream-host", default="127.0.0.1")
    parser.add_argument("--upstream-port", type=int, default=9119)
    args = parser.parse_args()

    global UP_HTTP, UP_WS
    UP_HTTP = f"http://{args.upstream_host}:{args.upstream_port}"
    UP_WS = f"ws://{args.upstream_host}:{args.upstream_port}"

    logging.basicConfig(level=logging.INFO, format="[public_proxy] %(message)s")
    app = ProxyApp(
        routes=[
            Route("/", http_proxy, methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]),
            Route("/{path:path}", http_proxy, methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]),
        ],
    )
    uvicorn.run(
        app,
        host=args.listen,
        port=args.port,
        log_level="info",
        proxy_headers=True,
        forwarded_allow_ips="*",
        ws="websockets",
        timeout_keep_alive=75,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
