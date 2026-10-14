"""Application assembly and foundation endpoints."""

from __future__ import annotations

from http import HTTPStatus
from typing import Optional, Type

from .config import Settings
from .db import initialize
from .http import ApiHandler, Request, serve


def create_handler(settings: Settings) -> Type[ApiHandler]:
    class Handler(ApiHandler):
        max_body_bytes = settings.max_body_bytes
        request_id_header = settings.request_id_header

    def health(_: Request) -> tuple[int, dict[str, object]]:
        return HTTPStatus.OK, {"status": "ok", "service": "axyne-api"}

    def ready(_: Request) -> tuple[int, dict[str, object]]:
        initialize(settings.database_path)
        return HTTPStatus.OK, {"status": "ready", "database": "ok"}

    Handler.routes = {
        ("GET", "/healthz"): health,
        ("GET", "/readyz"): ready,
    }
    return Handler


def create_app(settings: Optional[Settings] = None) -> Type[ApiHandler]:
    resolved = settings or Settings.from_env()
    resolved.ensure_directories()
    initialize(resolved.database_path)
    return create_handler(resolved)


def run(settings: Optional[Settings] = None) -> None:
    resolved = settings or Settings.from_env()
    serve(create_app(resolved), resolved.host, resolved.port)
