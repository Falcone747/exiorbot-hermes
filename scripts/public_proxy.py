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
import time

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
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
}

UP_HTTP = ""
UP_WS = ""


def _filter_headers(headers) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in headers.items():
        if k.lower() not in HOP:
            out[k] = v
    return out


async def wait_upstream(host: str, port: int, timeout: float = 180.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            reader, writer = await asyncio.open_connection(host, port)
            writer.close()
            await writer.wait_closed()
            log.info("upstream %s:%s is up", host, port)
            return
        except OSError:
            await asyncio.sleep(1)
    log.warning("upstream %s:%s not up after %ss; proxy will still listen", host, port, timeout)


async def http_proxy(request: Request) -> Response:
    url = UP_HTTP + request.url.path
    if request.url.query:
        url += "?" + request.url.query
    headers = _filter_headers(request.headers)
    headers["host"] = UP_HTTP.split("://", 1)[1]
    body = await request.body()
    timeout = httpx.Timeout(connect=5.0, read=None, write=30.0, pool=5.0)
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            req = client.build_request(request.method, url, headers=headers, content=body)
            r = await client.send(req, stream=True)
            out_headers = _filter_headers(r.headers)
            return StreamingResponse(
                r.aiter_raw(),
                status_code=r.status_code,
                headers=out_headers,
                background=r.aclose,
            )
    except httpx.ConnectError:
        return Response("dashboard starting", status_code=503, media_type="text/plain")
    except Exception:
        log.exception("http proxy error %s %s", request.method, request.url.path)
        return Response("proxy error", status_code=502, media_type="text/plain")


async def ws_proxy(websocket: WebSocket) -> None:
    path = websocket.scope.get("path") or "/"
    query = websocket.scope.get("query_string") or b""
    url = UP_WS + path
    if query:
        url += "?" + query.decode("latin1")
    extra = []
    for k, v in websocket.headers.items():
        if k.lower() in {"cookie", "authorization", "user-agent", "origin"}:
            extra.append((k, v))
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
    uvicorn.run(app, host=args.listen, port=args.port, log_level="info", proxy_headers=True, forwarded_allow_ips="*", ws="websockets")
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
