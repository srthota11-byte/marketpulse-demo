"""Request boundaries for the loopback terminal and its API."""

import asyncio
import logging
import re

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

LOCAL_AUTHORITY = re.compile(r"(?:localhost|127\.0\.0\.1)(?::([1-9][0-9]{0,4}))?")
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
WRITE_METHODS = {"POST", "PUT", "DELETE"}
MAX_API_BODY = 16 * 1024
MAX_API_REQUESTS = 24
BODY_TIMEOUT = 5
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Content-Security-Policy": (
        "default-src 'self'; connect-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self'"
    ),
}
logger = logging.getLogger(__name__)


def api_policy_error(scope: Scope, authority: str, headers: Headers) -> JSONResponse | None:
    origins = headers.getlist("origin")
    fetch_sites = headers.getlist("sec-fetch-site")
    method = scope["method"]
    here = f"{scope['scheme']}://{authority}"
    if (origins and origins != [here]) or fetch_sites not in ([], ["none"], ["same-origin"]):
        return JSONResponse({"detail": "Cross-origin API requests are disabled"}, 403)
    if method in WRITE_METHODS and (
        origins != [here]
        or headers.getlist("x-marketpulse-client") != ["terminal"]
        or fetch_sites not in ([], ["same-origin"])
    ):
        return JSONResponse({"detail": "Use the same-origin MarketPulse client"}, 403)
    if method not in SAFE_METHODS | WRITE_METHODS:
        return JSONResponse({"detail": "Unsupported API method"}, 405)
    target_length = len(scope.get("raw_path") or scope["path"].encode()) + len(
        scope["query_string"]
    )
    if target_length > 8192:
        return JSONResponse({"detail": "The API request URL is too long"}, 414)
    return None


async def api_body(method: str, headers: Headers, receive: Receive) -> bytes | JSONResponse | None:
    lengths = headers.getlist("content-length")
    if lengths:
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,20}", lengths[0]):
            return JSONResponse({"detail": "Invalid request length"}, 400)
        if int(lengths[0]) > MAX_API_BODY:
            return JSONResponse({"detail": "The API request body is too large"}, 413)

    body = bytearray()
    try:
        async with asyncio.timeout(BODY_TIMEOUT):
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return None
                chunk = message.get("body", b"")
                if len(body) + len(chunk) > MAX_API_BODY:
                    return JSONResponse({"detail": "The API request body is too large"}, 413)
                body.extend(chunk)
                if not message.get("more_body", False):
                    break
    except TimeoutError:
        return JSONResponse({"detail": "The API request body timed out"}, 408)

    if body:
        if method in SAFE_METHODS:
            return JSONResponse({"detail": "This API method does not accept a request body"}, 400)
        types = headers.getlist("content-type")
        encoding = headers.getlist("content-encoding")
        if (
            len(types) != 1
            or types[0].partition(";")[0].strip().lower() != "application/json"
            or encoding not in ([], ["identity"])
        ):
            return JSONResponse({"detail": "Send an application/json request body"}, 415)
    return bytes(body)


class LocalRequestBoundary:
    def __init__(self, app: ASGIApp):
        self.app = app
        self.active = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        api = scope["path"] == "/api" or scope["path"].startswith("/api/")
        started = False

        async def send_secure(message: Message):
            nonlocal started
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.update(SECURITY_HEADERS)
                if api:
                    headers["Cache-Control"] = "no-store"
                started = True
            await send(message)

        headers = Headers(scope=scope)
        authorities = headers.getlist("host")
        match = LOCAL_AUTHORITY.fullmatch(authorities[0]) if len(authorities) == 1 else None
        if match is None or (match[1] and int(match[1]) > 65535):
            await JSONResponse({"detail": "Invalid loopback host"}, 400)(
                scope, receive, send_secure
            )
            return
        if not api:
            await self.app(scope, receive, send_secure)
            return
        denial = api_policy_error(scope, authorities[0], headers)
        if denial is not None:
            await denial(scope, receive, send_secure)
            return

        if self.active >= MAX_API_REQUESTS:
            busy = JSONResponse({"detail": "The local API is busy. Retry shortly."}, 503)
            busy.headers["Retry-After"] = "1"
            await busy(scope, receive, send_secure)
            return
        self.active += 1
        try:
            body = await api_body(scope["method"], headers, receive)
            if isinstance(body, JSONResponse):
                await body(scope, receive, send_secure)
                return
            if body is None:
                return

            async def replay_body() -> Message:
                nonlocal body
                if body is None:
                    return await receive()
                data, body = body, None
                return {"type": "http.request", "body": data}

            await self.app(scope, replay_body, send_secure)
        except Exception:
            if started:
                raise
            logger.error("An unexpected MarketPulse API request failure occurred")
            await JSONResponse({"detail": "The local API request failed"}, 500)(
                scope, receive, send_secure
            )
        finally:
            self.active -= 1
