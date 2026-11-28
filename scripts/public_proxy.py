#!/usr/bin/env python3
"""Public no-login front door for EXIORBOT.

Serves a simple chat page and proxies the Hermes OpenAI-compatible API
at 127.0.0.1:8642. The API key stays on the server; the browser never
sees it. Listens immediately so Clever Cloud health checks get HTTP 200.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

log = logging.getLogger("public_proxy")

HERE = Path(__file__).resolve().parent
CHAT_HTML = HERE / "static" / "chat.html"

API_HOST = "127.0.0.1"
API_PORT = 8642
KEY_CACHE = ""
KEY_MTIME = 0.0

ALLOWED_API = {
    ("GET", "/health"),
    ("GET", "/healthz"),
    ("GET", "/v1/models"),
    ("GET", "/v1/capabilities"),
    ("GET", "/v1/skills"),
    ("POST", "/v1/chat/completions"),
    ("POST", "/v1/responses"),
}

# Paths we always answer ourselves (never leak upstream errors as 503).
FRONT_PATHS = {"/", "/chat", "/index.html", "/favicon.ico", "/healthz", "/readyz"}


def _env_file_path() -> Path:
    return Path(os.environ.get("HERMES_HOME", "/opt/data")) / ".env"


def _load_key() -> str:
    """Read API_SERVER_KEY from the process env or HERMES_HOME/.env. Never log it."""
    global KEY_CACHE, KEY_MTIME
    env_key = (os.environ.get("API_SERVER_KEY") or "").strip()
    if env_key:
        KEY_CACHE = env_key
        return KEY_CACHE
    path = _env_file_path()
    try:
        st = path.stat()
    except OSError:
        return KEY_CACHE
    if st.st_mtime == KEY_MTIME and KEY_CACHE:
        return KEY_CACHE
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return KEY_CACHE
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        if name.strip() == "API_SERVER_KEY":
            value = value.strip().strip("'").strip('"')
            if value:
                KEY_CACHE = value
                KEY_MTIME = st.st_mtime
                return KEY_CACHE
    KEY_MTIME = st.st_mtime
    return KEY_CACHE


def _api_base() -> str:
    return f"http://{API_HOST}:{API_PORT}"


async def chat_page(request: Request) -> Response:
    if CHAT_HTML.is_file():
        return FileResponse(
            CHAT_HTML,
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )
    return Response(
        "<!doctype html><title>EXIORBOT</title><p>EXIORBOT démarre…</p>",
        status_code=200,
        media_type="text/html; charset=utf-8",
    )


async def favicon(request: Request) -> Response:
    return Response(status_code=204)


async def _api_up() -> bool:
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(1.5)) as client:
            r = await client.get(_api_base() + "/health")
            return r.status_code < 500
    except Exception:
        return False


async def healthz(request: Request) -> Response:
    api = await _api_up()
    # Always 200: Clever health checks fail on 503.
    return JSONResponse({"status": "ok" if api else "starting", "api": api, "name": "EXIORBOT"})


async def api_proxy(request: Request) -> Response:
    path = request.url.path
    method = request.method.upper()
    if (method, path) not in ALLOWED_API:
        return JSONResponse({"error": "not found"}, status_code=404)

    key = _load_key()
    url = _api_base() + path
    if request.url.query:
        url += "?" + request.url.query

    headers = {"Accept": request.headers.get("accept", "application/json")}
    if request.headers.get("content-type"):
        headers["Content-Type"] = request.headers["content-type"]
    sid = (request.headers.get("x-hermes-session-id") or "").strip()
    if sid and len(sid) < 200 and "\n" not in sid and "\r" not in sid:
        headers["X-Hermes-Session-Id"] = sid
    if key:
        headers["Authorization"] = f"Bearer {key}"

    body = await request.body()
    timeout = httpx.Timeout(connect=2.0, read=300.0, write=30.0, pool=5.0)
    stream = path.endswith("/chat/completions") or path.endswith("/responses")
    if stream and body:
        try:
            import json as _json
            payload = _json.loads(body)
            stream = bool(payload.get("stream", True))
        except Exception:
            stream = True

    try:
        if stream:
            client = httpx.AsyncClient(timeout=timeout)
            req = client.build_request(method, url, headers=headers, content=body)
            r = await client.send(req, stream=True)

            async def gen():
                try:
                    async for chunk in r.aiter_bytes():
                        yield chunk
                finally:
                    await r.aclose()
                    await client.aclose()

            out_headers = {}
            ct = r.headers.get("content-type") or "text/event-stream"
            if r.headers.get("x-hermes-session-id"):
                out_headers["X-Hermes-Session-Id"] = r.headers["x-hermes-session-id"]
            return StreamingResponse(
                gen(),
                status_code=r.status_code,
                media_type=ct,
                headers=out_headers,
            )

        async with httpx.AsyncClient(timeout=timeout) as client:
            r = await client.request(method, url, headers=headers, content=body)
            media = r.headers.get("content-type") or "application/json"
            return Response(content=r.content, status_code=r.status_code, media_type=media)
    except (httpx.ConnectError, httpx.ConnectTimeout):
        return JSONResponse(
            {"error": "EXIORBOT démarre encore, réessayez dans quelques secondes."},
            status_code=200,
        )
    except httpx.ReadTimeout:
        return JSONResponse({"error": "La réponse a pris trop de temps."}, status_code=504)
    except Exception:
        log.exception("api proxy error %s %s", method, path)
        return JSONResponse({"error": "Erreur interne."}, status_code=502)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--listen", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8080")))
    parser.add_argument("--api-host", default=os.environ.get("API_SERVER_HOST", "127.0.0.1"))
    parser.add_argument("--api-port", type=int, default=int(os.environ.get("API_SERVER_PORT", "8642")))
    # Keep unused dashboard flags so older wrapper command lines still start.
    parser.add_argument("--upstream-host", default="127.0.0.1")
    parser.add_argument("--upstream-port", type=int, default=9119)
    args = parser.parse_args()

    global API_HOST, API_PORT
    API_HOST = args.api_host
    API_PORT = args.api_port

    logging.basicConfig(level=logging.INFO, format="[public_proxy] %(message)s")
    _load_key()
    log.info("listening on %s:%s, api %s:%s, chat page %s",
             args.listen, args.port, API_HOST, API_PORT,
             "yes" if CHAT_HTML.is_file() else "missing")

    app = Starlette(
        routes=[
            Route("/", chat_page, methods=["GET", "HEAD"]),
            Route("/chat", chat_page, methods=["GET", "HEAD"]),
            Route("/index.html", chat_page, methods=["GET", "HEAD"]),
            Route("/favicon.ico", favicon, methods=["GET", "HEAD"]),
            Route("/healthz", healthz, methods=["GET", "HEAD"]),
            Route("/readyz", healthz, methods=["GET", "HEAD"]),
            Route("/health", api_proxy, methods=["GET", "HEAD"]),
            Route("/v1/{path:path}", api_proxy, methods=["GET", "POST", "HEAD"]),
        ],
    )
    uvicorn.run(
        app,
        host=args.listen,
        port=args.port,
        log_level="info",
        proxy_headers=True,
        forwarded_allow_ips="*",
        timeout_keep_alive=75,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
