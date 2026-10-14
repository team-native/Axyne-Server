"""Application assembly and foundation endpoints."""

from __future__ import annotations

import base64
import binascii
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
        return HTTPStatus.OK, {"data": session.as_dict()}

    def current_developer(request: Request) -> str:
        token = request.bearer_token()
        if not token:
            raise ApiError(HTTPStatus.UNAUTHORIZED, "missing_token", "Bearer token is required")
        return domain_call(lambda: domain.authenticate(token))

    def auth_refresh(request: Request) -> tuple[int, dict[str, object]]:
        body = request.json()
        result = domain_call(lambda: domain.refresh(body.get("refresh_token", "")))
        return HTTPStatus.OK, {"data": result.as_dict()}

    def auth_logout(request: Request) -> tuple[int, dict[str, object]]:
        token = request.bearer_token()
        if not token:
            raise ApiError(HTTPStatus.UNAUTHORIZED, "missing_token", "Bearer token is required")
        domain_call(lambda: domain.revoke_session(token))
        return HTTPStatus.OK, {"data": {"status": "logged_out"}}

    def auth_me(request: Request) -> tuple[int, dict[str, object]]:
        return HTTPStatus.OK, {"data": domain_call(lambda: domain.get_developer(current_developer(request)))}

    def oauth_start(request: Request) -> tuple[int, dict[str, object]]:
        provider = request.handler.path.rsplit("/", 1)[-1]
        return HTTPStatus.OK, {"data": domain_call(lambda: domain.oauth_start(provider))}

    def oauth_callback(request: Request) -> tuple[int, dict[str, object]]:
        provider = request.handler.path.split("/oauth/", 1)[1].split("/", 1)[0]
        query = parse_qs(urlsplit(request.handler.path).query)
        body = request.json()
        result = domain_call(lambda: domain.oauth_callback(provider, query.get("code", [body.get("code", "")])[0], body.get("email", ""), body.get("display_name", "")))
        return HTTPStatus.OK, {"data": result.as_dict()}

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

    def compatible(request: Request) -> tuple[int, dict[str, object]]:
        query = parse_qs(urlsplit(request.handler.path).query)
        ide_version = query.get("ide_version", [""])[0]
        platform = query.get("platform", [""])[0]
        if not ide_version or not platform:
            raise ApiError(HTTPStatus.BAD_REQUEST, "missing_compatibility_input", "ide_version and platform are required")
        return HTTPStatus.OK, {"data": domain.compatible_plugins(ide_version, platform, query.get("channel", ["stable"])[0])}

    def releases(request: Request) -> tuple[int, dict[str, object]]:
        query = parse_qs(urlsplit(request.handler.path).query)
        return HTTPStatus.OK, {"data": domain.list_ide_releases(query.get("channel", [None])[0], query.get("platform", [None])[0])}

    def upload(request: Request) -> tuple[int, dict[str, object]]:
        actor = current_developer(request)
        body = request.json()
        encoded = body.get("content_base64", "")
        try:
            content = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ApiError(HTTPStatus.BAD_REQUEST, "invalid_content", "content_base64 must be valid base64") from exc
        result = domain_call(lambda: distribution.upload_plugin_package(actor, body.get("plugin_slug", ""), body.get("version", ""), content))
        return HTTPStatus.CREATED, {"data": result}

    def publish(request: Request) -> tuple[int, dict[str, object]]:
        actor = current_developer(request)
        body = request.json()
        domain_call(lambda: domain.publish_plugin_version(actor, body.get("version_id", "")))
        return HTTPStatus.OK, {"data": {"status": "published", "version_id": body.get("version_id", "")}}

    def download_token(request: Request) -> tuple[int, dict[str, object]]:
        query = parse_qs(urlsplit(request.handler.path).query)
        version_id = query.get("version_id", [""])[0]
        if not version_id:
            raise ApiError(HTTPStatus.BAD_REQUEST, "missing_version_id", "version_id is required")
        token = domain_call(lambda: distribution.issue_download_token(version_id))
        return HTTPStatus.OK, {"data": {"token": token, "expires_in": 300}}

    def download(request: Request) -> tuple[int, dict[str, object]]:
        query = parse_qs(urlsplit(request.handler.path).query)
        token = query.get("token", [""])[0]
        if not token:
            raise ApiError(HTTPStatus.BAD_REQUEST, "missing_token", "token is required")
        content, sha256 = domain_call(lambda: distribution.download(token))
        distribution.record_download("plugin_version", "downloaded", request_id=request.request_id)
        return HTTPStatus.OK, {"data": {"content_base64": base64.b64encode(content).decode("ascii"), "sha256": sha256}}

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
        ("POST", "/v1/auth/refresh"): auth_refresh,
        ("POST", "/v1/auth/logout"): auth_logout,
        ("GET", "/v1/auth/me"): auth_me,
        ("GET", "/v1/auth/oauth/github"): oauth_start,
        ("GET", "/v1/auth/oauth/google"): oauth_start,
        ("GET", "/v1/auth/oauth/github/callback"): oauth_callback,
        ("GET", "/v1/auth/oauth/google/callback"): oauth_callback,
        ("POST", "/v1/plugins"): create_plugin,
        ("POST", "/v1/plugins/versions"): add_version,
        ("GET", "/v1/plugins/search"): search,
        ("GET", "/v1/plugins/compatible"): compatible,
        ("GET", "/v1/releases"): releases,
        ("POST", "/v1/plugins/upload"): upload,
        ("POST", "/v1/plugins/publish"): publish,
        ("GET", "/v1/download-tokens"): download_token,
        ("GET", "/v1/download"): download,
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
