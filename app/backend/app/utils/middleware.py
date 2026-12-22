"""Custom Starlette middleware for security headers and body size limits."""

from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

# Content-Security-Policy tuned for a Mirador-hosting SPA: Mirador performs
# cross-origin fetches to IIIF services and renders inline styles. Keep it
# explicit rather than relying on "unsafe-*" blanket allowances.
_BASE_CSP = (
    "default-src 'self'; "
    "img-src 'self' data: blob: https:; "
    "connect-src 'self' https:; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "font-src 'self' data: https:; "
    "base-uri 'self'"
)

_SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
}


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Attach baseline security headers to every response.

    ``X-Frame-Options`` is left out on purpose: it cannot name an allowed
    embedder, and every current browser follows ``frame-ancestors`` instead.
    """

    def __init__(self, app: ASGIApp, *, frame_ancestors: str = "'none'") -> None:
        super().__init__(app)
        self._headers = {
            **_SECURITY_HEADERS,
            "Content-Security-Policy": f"{_BASE_CSP}; frame-ancestors {frame_ancestors}",
        }

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        response = await call_next(request)
        for header, value in self._headers.items():
            response.headers.setdefault(header, value)
        return response


class BodySizeLimitMiddleware(BaseHTTPMiddleware):
    """Reject requests whose declared Content-Length exceeds ``max_bytes``.

    Only declared length is enforced; streaming clients that lie about their
    size are limited instead by the ASGI server / reverse proxy. The goal is
    a cheap early rejection against naive DoS payloads.
    """

    def __init__(self, app, *, max_bytes: int) -> None:
        super().__init__(app)
        if max_bytes <= 0:
            raise ValueError("max_bytes must be > 0")
        self._max_bytes = max_bytes

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                length = int(content_length)
            except ValueError:
                return JSONResponse(
                    status_code=400,
                    content={"error": "bad_request", "details": "invalid content-length"},
                )
            if length > self._max_bytes:
                return JSONResponse(
                    status_code=413,
                    content={"error": "payload_too_large", "details": None},
                )
        return await call_next(request)
