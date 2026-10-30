"""Small dependency-free JSON HTTP layer for the initial backend."""

from __future__ import annotations

import json
import re
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Optional


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


Route = Callable[["Request"], tuple[int, dict[str, Any] | bytes]]


class Request:
    def __init__(self, handler: BaseHTTPRequestHandler, body: bytes, request_id: str) -> None:
        self.handler = handler
        self.body = body
        self.request_id = request_id

    def json(self) -> dict[str, Any]:
        if not self.body:
            return {}
        try:
            value = json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError(HTTPStatus.BAD_REQUEST, "invalid_json", "Request body must be valid JSON") from exc
        if not isinstance(value, dict):
            raise ApiError(HTTPStatus.BAD_REQUEST, "invalid_json", "Request body must be a JSON object")
        return value

    def bearer_token(self) -> Optional[str]:
        value = self.handler.headers.get("Authorization", "")
        if value.startswith("Bearer "):
            return value[7:].strip() or None
        return None


class ApiHandler(BaseHTTPRequestHandler):
    routes: dict[tuple[str, str], Route] = {}
    max_body_bytes = 5 * 1024 * 1024
    max_artifact_body_bytes = 1024 * 1024 * 1024
    request_id_header = "X-Request-ID"
    rate_limiter: Any = None
    rate_limited_routes: tuple[tuple[str, str], ...] = ()

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_PATCH(self) -> None:  # noqa: N802
        self._dispatch("PATCH")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch("DELETE")

    def do_PUT(self) -> None:  # noqa: N802
        self._dispatch("PUT")

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._write(HTTPStatus.NO_CONTENT, {})

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _dispatch(self, method: str) -> None:
        request_id = self.headers.get(self.request_id_header) or str(uuid.uuid4())
        content_length = int(self.headers.get("Content-Length", "0"))
        request_path = self.path.split("?", 1)[0]
        if request_path.startswith("/api/"):
            request_path = request_path[4:]
        body_limit = self.max_artifact_body_bytes if method == "PUT" and re.fullmatch(r"/v1/admin/releases/[^/]+/artifacts", request_path) else self.max_body_bytes
        if content_length > body_limit:
            self._write_error(ApiError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "body_too_large", "Request body is too large"), request_id)
            return
        if self.rate_limiter is not None:
            for route_method, route_pattern in self.rate_limited_routes:
                pattern = "^" + re.escape(route_pattern).replace(r"\*", "[^/]+") + "$"
                if route_method == method and re.fullmatch(pattern, request_path):
                    allowed, retry_after = self.rate_limiter.check(
                        f"{self.client_address[0]}:{method}:{route_pattern}"
                    )
                    if not allowed:
                        self._write(
                            HTTPStatus.TOO_MANY_REQUESTS,
                            {"error": {"code": "rate_limit_exceeded", "message": "Request rate limit exceeded"}},
                            request_id,
                            {"Retry-After": str(retry_after), "Connection": "close"},
                        )
                        self.close_connection = True
                        return
                    break
        body = self.rfile.read(content_length) if content_length else b""
        if self.path.startswith("/api/"):
            self.path = self.path[4:]
        path = self.path.split("?", 1)[0]
        route = self.routes.get((method, path))
        if route is None:
            wildcard_routes = sorted(self.routes.items(), key=lambda item: len(item[0][1]), reverse=True)
            for (route_method, route_path), candidate in wildcard_routes:
                pattern = "^" + re.escape(route_path).replace(r"\*", "[^/]+") + "$"
                if route_method == method and "*" in route_path and re.match(pattern, path):
                    route = candidate
                    break
        try:
            if route is None:
                raise ApiError(HTTPStatus.NOT_FOUND, "not_found", "Route not found")
            status, payload = route(Request(self, body, request_id))
            self._write(status, payload, request_id)
        except ApiError as error:
            self._write_error(error, request_id)
        except Exception:
            self._write_error(ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, "internal_error", "Internal server error"), request_id)

    def _write_error(self, error: ApiError, request_id: str) -> None:
        self._write(error.status, {"error": {"code": error.code, "message": error.message}}, request_id)

    def _write(
        self,
        status: int,
        payload: dict[str, Any] | bytes,
        request_id: Optional[str] = None,
        headers: Optional[dict[str, str]] = None,
    ) -> None:
        binary = isinstance(payload, bytes)
        body = (payload if binary else json.dumps(payload, ensure_ascii=False).encode("utf-8")) if status != HTTPStatus.NO_CONTENT else b""
        self.send_response(status)
        self.send_header("Content-Type", "application/octet-stream" if binary else "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if request_id:
            self.send_header(self.request_id_header, request_id)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if body:
            self.wfile.write(body)


def serve(handler: type[ApiHandler], host: str, port: int) -> None:
    with ThreadingHTTPServer((host, port), handler) as server:
        server.serve_forever()
