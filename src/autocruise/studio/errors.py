"""Local browser boundary and safe, machine-readable error responses."""

import logging
from ipaddress import ip_address
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException

from .schemas import ApiError, ErrorDetail

logger = logging.getLogger(__name__)


class Problem(Exception):
    def __init__(self, status: int, code: str, message: str, **fields):
        self.status = status
        self.detail = ErrorDetail(code=code, message=message, **fields)
        super().__init__(message)

    def response(self):
        return JSONResponse(ApiError(error=self.detail).model_dump(), status_code=self.status)


class LocalRequests:
    """Keep the transport send directly awaitable by streaming responses."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request = Request(scope)
        if not allowed(request):
            response = Problem(403, "forbidden", "Only local, same-origin requests are allowed.").response()
            return await response(scope, receive, send)

        async def forward(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Frame-Options"] = "DENY"
                if request.url.path.startswith("/api/"):
                    headers["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, receive, forward)


def allowed(request: Request):
    host = request.headers.get("host", "")
    origin = request.headers.get("origin")
    peer = request.client.host if request.client else ""
    try:
        address = urlsplit("//" + host)
        local = (peer == "testclient" and host == "testserver") or (
            ip_address(peer).is_loopback
            and address.hostname in {"localhost", "127.0.0.1", "::1"}
            and address.netloc == host
            and address.username is None
        )
    except ValueError:
        local = False
    return not (
        not local
        or len(request.headers.getlist("host")) != 1
        or len(request.headers.getlist("origin")) > 1
        or origin not in (None, f"{request.url.scheme}://{host}")
        or request.headers.get("sec-fetch-site") in {"cross-site", "same-site"}
    )


def install_errors(app: FastAPI) -> None:
    @app.exception_handler(Problem)
    async def problem(request, exc):
        return exc.response()

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        if any(err["loc"] == ("header", "if-match") and err["type"] == "missing" for err in exc.errors()):
            return Problem(428, "revision_required", "Supply the document ETag in If-Match.").response()
        return Problem(422, "invalid_request", "Check the request fields.").response()

    @app.exception_handler(HTTPException)
    async def http(request, exc):
        code = "method_not_allowed" if exc.status_code == 405 else "not_found"
        return Problem(exc.status_code, code, "Check the API path and method.").response()

    @app.exception_handler(OSError)
    async def storage(request, exc):
        return Problem(500, "storage_error", "Could not access project files.").response()

    @app.exception_handler(Exception)
    async def unexpected(request, exc):
        logger.error("Studio request failed (%s)", type(exc).__name__)
        return Problem(500, "internal_error", "Studio could not complete the request.").response()
