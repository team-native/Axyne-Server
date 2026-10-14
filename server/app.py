"""Application assembly and foundation endpoints."""

from __future__ import annotations

from http import HTTPStatus
from typing import Optional, Type
from urllib.parse import parse_qs, urlsplit

from .config import Settings
from .db import initialize
from .distribution import DistributionService
from .domain import BackendService, DomainError
from .http import ApiError, ApiHandler, Request, serve
from .storage import LocalArtifactStorage


def create_handler(settings: Settings) -> Type[ApiHandler]:
    class Handler(ApiHandler):
        max_body_bytes = settings.max_body_bytes
        request_id_header = settings.request_id_header

    domain = BackendService(settings.database_path)
    distribution = DistributionService(settings.database_path, LocalArtifactStorage(settings.database_path.parent / "artifacts"))

    def domain_call(call):
        try:
            return call()
        except DomainError as error:
            raise ApiError(error.status, error.code, error.message)

    def register(request: Request) -> tuple[int, dict[str, object]]:
        body = request.json()
        result = domain_call(lambda: domain.register_developer(body.get("email", ""), body.get("display_name", ""), body.get("password", "")))
        return HTTPStatus.CREATED, {"data": result}

    def login(request: Request) -> tuple[int, dict[str, object]]:
        body = request.json()
        session = domain_call(lambda: domain.login(body.get("email", ""), body.get("password", "")))
        return HTTPStatus.OK, {"data": {"developer_id": session.developer_id, "token": session.token, "expires_at": session.expires_at}}

    def current_developer(request: Request) -> str:
        token = request.bearer_token()
        if not token:
            raise ApiError(HTTPStatus.UNAUTHORIZED, "missing_token", "Bearer token is required")
        return domain_call(lambda: domain.authenticate(token))

    def create_plugin(request: Request) -> tuple[int, dict[str, object]]:
        actor = current_developer(request)
        body = request.json()
        result = domain_call(lambda: domain.create_plugin(actor, body.get("slug", ""), body.get("name", ""), body.get("description", ""), body.get("category", ""), body.get("license", "")))
        return HTTPStatus.CREATED, {"data": result}

    def add_version(request: Request) -> tuple[int, dict[str, object]]:
        actor = current_developer(request)
        body = request.json()
        result = domain_call(
            lambda: domain.add_plugin_version(
                actor,
                body.get("plugin_slug", ""),
                body.get("version", ""),
                channel=body.get("channel", "stable"),
                min_ide_version=body.get("min_ide_version"),
                max_ide_version=body.get("max_ide_version"),
                platforms=body.get("platforms", []),
                changelog=body.get("changelog", ""),
            )
        )
        return HTTPStatus.CREATED, {"data": result}

    def search(request: Request) -> tuple[int, dict[str, object]]:
        query = parse_qs(urlsplit(request.handler.path).query)
        value = query.get("q", [""])[0]
        try:
            page = int(query.get("page", ["1"])[0])
        except ValueError:
            raise ApiError(HTTPStatus.BAD_REQUEST, "invalid_page", "page must be an integer")
        return HTTPStatus.OK, {"data": distribution.search_plugins(value, page)}

    def health(_: Request) -> tuple[int, dict[str, object]]:
        return HTTPStatus.OK, {"status": "ok", "service": "axyne-api"}

    def ready(_: Request) -> tuple[int, dict[str, object]]:
        initialize(settings.database_path)
        return HTTPStatus.OK, {"status": "ready", "database": "ok"}

    Handler.routes = {
        ("GET", "/healthz"): health,
        ("GET", "/readyz"): ready,
        ("POST", "/v1/auth/register"): register,
        ("POST", "/v1/auth/login"): login,
        ("POST", "/v1/plugins"): create_plugin,
        ("POST", "/v1/plugins/versions"): add_version,
        ("GET", "/v1/plugins/search"): search,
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
