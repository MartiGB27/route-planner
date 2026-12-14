"""Request context: request id, one log line per request, usage statistics."""

from __future__ import annotations

import logging
import re
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.core.logging import request_id_var, user_id_var
from app.core.usage import UsageStats

logger = logging.getLogger("app.request")

REQUEST_ID_HEADER = "X-Request-ID"
_VALID_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class RequestContextMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, usage: UsageStats) -> None:
        super().__init__(app)
        self.usage = usage

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        incoming = request.headers.get(REQUEST_ID_HEADER, "")
        request_id = incoming if _VALID_ID.match(incoming) else uuid.uuid4().hex
        id_token = request_id_var.set(request_id)
        user_token = user_id_var.set(None)
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers[REQUEST_ID_HEADER] = request_id
            return response
        finally:
            duration_ms = (time.perf_counter() - started) * 1000
            route = request.scope.get("route")
            # The route template (/users/{user_id}) keeps the statistics readable.
            endpoint = f"{request.method} {route.path}" if route else f"{request.method} (unmatched)"
            user_id = getattr(request.state, "user_id", None)
            if request.method != "OPTIONS":
                self.usage.record(endpoint, status, duration_ms, user_id)
            logger.info(
                "request completed",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "endpoint": endpoint,
                    "status_code": status,
                    "duration_ms": round(duration_ms, 1),
                    "user_id": user_id,
                },
            )
            request_id_var.reset(id_token)
            user_id_var.reset(user_token)
