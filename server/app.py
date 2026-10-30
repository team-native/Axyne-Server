"""Application assembly and foundation endpoints."""

from __future__ import annotations

import base64
import binascii
import json
from datetime import datetime, timezone
from http import HTTPStatus
from typing import Optional, Type
from urllib.parse import parse_qs, urlencode, urlsplit

from .config import Settings
from .db import initialize
from .distribution import DistributionService, FixedWindowRateLimiter
from .domain import BackendService, DomainError
from .http import ApiError, ApiHandler, Request, serve
from .storage import LocalArtifactStorage


def create_handler(settings: Settings) -> Type[ApiHandler]:
    request_rate_limiter = FixedWindowRateLimiter()

    class Handler(ApiHandler):
        max_body_bytes = settings.max_body_bytes
        max_artifact_body_bytes = settings.max_artifact_bytes
        request_id_header = settings.request_id_header
        rate_limiter = request_rate_limiter
        rate_limited_routes = (
            ("POST", "/v1/auth/register"),
            ("POST", "/v1/auth/login"),
            ("GET", "/v1/auth/oauth/*"),
            ("GET", "/v1/auth/oauth/*/callback"),
            ("GET", "/v1/plugins/search"),
            ("GET", "/v1/plugins/*/download"),
            ("GET", "/v1/releases/*/download"),
            ("GET", "/v1/download"),
            ("POST", "/v1/plugins/upload"),
            ("POST", "/v1/developer/plugins/*/versions/*/upload-url"),
            ("POST", "/v1/admin/releases/*/artifacts"),
            ("POST", "/v1/admin/releases/*/artifacts/upload-url"),
            ("PUT", "/v1/admin/releases/*/artifacts"),
        )

    domain = BackendService(settings.database_path, oauth_settings=settings)
    distribution = DistributionService(settings.database_path, LocalArtifactStorage(settings.database_path.parent / "artifacts"), secret=settings.artifact_secret.encode("utf-8"))
    distribution.artifact_max_bytes = settings.max_artifact_bytes

    def domain_call(call):
        try:
            return call()
        except DomainError as error:
            raise ApiError(error.status, error.code, error.message)

    def path_parts(request: Request) -> list[str]:
        return [part for part in urlsplit(request.handler.path).path.split("/") if part]

    def query_int(request: Request, name: str, default: int) -> int:
        value = parse_qs(urlsplit(request.handler.path).query).get(name, [str(default)])[0]
        try:
            return int(value)
        except ValueError as exc:
            raise ApiError(HTTPStatus.BAD_REQUEST, f"invalid_{name}", f"{name} must be an integer") from exc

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

    def current_admin(request: Request) -> str:
        actor = current_developer(request)
        domain_call(lambda: domain.require_role(actor, "admin"))
        return actor

    def auth_refresh(request: Request) -> tuple[int, dict[str, object]]:
        body = request.json()
        try:
            result = domain_call(lambda: domain.refresh(body.get("refreshToken", body.get("refresh_token", ""))))
        except ApiError as error:
            if error.status == HTTPStatus.UNAUTHORIZED:
                return HTTPStatus.UNAUTHORIZED, {"message": "유효하지 않은 리프레시 토큰이에요."}
            raise
        return HTTPStatus.OK, {
            "accessToken": result.token,
            "refreshToken": result.refresh_token or "",
            "expiresIn": result.expires_in,
            "data": result.as_dict(),
        }

    def auth_logout(request: Request) -> tuple[int, dict[str, object]]:
        token = request.bearer_token()
        if not token:
            raise ApiError(HTTPStatus.UNAUTHORIZED, "missing_token", "Bearer token is required")
        domain_call(lambda: domain.revoke_session(token))
        return HTTPStatus.OK, {"data": {"status": "logged_out"}}

    def auth_me(request: Request) -> tuple[int, dict[str, object]]:
        result = domain_call(lambda: domain.get_developer(current_developer(request)))
        return HTTPStatus.OK, {"data": result, "id": result["id"], "name": result["display_name"],
                               "avatarUrl": None, "role": result["role"], "developerStatus": result["status"]}

    def oauth_start(request: Request) -> tuple[int, dict[str, object]]:
        provider = urlsplit(request.handler.path).path.rsplit("/", 1)[-1]
        return HTTPStatus.OK, {"data": domain_call(lambda: domain.oauth_start(provider))}

    def oauth_callback(request: Request) -> tuple[int, dict[str, object]]:
        provider = request.handler.path.split("/oauth/", 1)[1].split("/", 1)[0]
        query = parse_qs(urlsplit(request.handler.path).query)
        result = domain_call(lambda: domain.oauth_callback(provider, query.get("code", [""])[0], query.get("state", [""])[0]))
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
        page = query_int(request, "page", 1)
        limit = query_int(request, "limit", 20)
        if page < 1 or limit < 1:
            raise ApiError(HTTPStatus.BAD_REQUEST, "invalid_pagination", "page and limit must be positive")
        result = domain.list_ide_releases(
            query.get("channel", [None])[0], query.get("os", query.get("platform", [None]))[0],
            query.get("arch", query.get("architecture", [None]))[0],
        )
        start = (page - 1) * limit
        items = [{"version": row["version"], "channel": row["channel"], "publishedAt": row["published_at"]}
                 for row in result[start:start + limit]]
        return HTTPStatus.OK, {"data": result, "items": items, "page": page, "total": len(result)}

    def upload(request: Request) -> tuple[int, dict[str, object]]:
        actor = current_developer(request)
        body = request.json()
        query = parse_qs(urlsplit(request.handler.path).query)
        upload_token = query.get("upload_token", [body.get("upload_token", "")])[0]
        plugin_slug = body.get("plugin_slug", "")
        version = body.get("version", "")
        if upload_token:
            payload = domain_call(lambda: distribution.decode_upload_token(upload_token))
            domain_call(lambda: distribution.validate_upload_token(upload_token, "plugin", actor, payload["resource"], payload["version"]))
            plugin_slug, version = payload["resource"], payload["version"]
        encoded = body.get("content_base64", "")
        try:
            content = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ApiError(HTTPStatus.BAD_REQUEST, "invalid_content", "content_base64 must be valid base64") from exc
        result = domain_call(lambda: distribution.upload_plugin_package(actor, plugin_slug, version, content))
        return HTTPStatus.CREATED, {"data": result}

    def publish(request: Request) -> tuple[int, dict[str, object]]:
        actor = current_developer(request)
        body = request.json()
        domain_call(lambda: domain.publish_plugin_version(actor, body.get("version_id", "")))
        return HTTPStatus.OK, {"data": {"status": "published", "version_id": body.get("version_id", "")}}

    def plugin_list(request: Request) -> tuple[int, dict[str, object]]:
        query = parse_qs(urlsplit(request.handler.path).query)
        page_size = query_int(request, "limit", query_int(request, "page_size", 20))
        platform = query.get("os", query.get("platform", [""]))[0]
        ide_version = query.get("ideVersion", query.get("ide_version", [""]))[0]
        result = domain.list_plugins(query.get("q", [""])[0], query.get("category", [""])[0], query_int(request, "page", 1), page_size, platform or None, ide_version or None)
        items = [{"id": row["id"], "name": row["name"], "summary": row["description"],
                  "latestVersion": row["latest_version"]["version"], "publisher": {"id": row["publisher_id"], "name": row["developer"]}}
                 for row in result["items"]]
        return HTTPStatus.OK, {"data": result, "items": items, "page": result["page"], "total": result["total"]}

    def public_plugin_versions(request: Request) -> tuple[int, dict[str, object]]:
        segments = path_parts(request)
        page_size = query_int(request, "limit", query_int(request, "page_size", 20))
        result = domain_call(lambda: domain.list_public_plugin_versions(segments[2], query_int(request, "page", 1), page_size))
        items = [{"version": row["version"], "releaseNotes": row["changelog"], "publishedAt": row.get("published_at") or row.get("created_at")}
                 for row in result["items"]]
        return HTTPStatus.OK, {"data": result, "items": items, "page": result["page"], "total": result["total"]}

    def plugin_categories(request: Request) -> tuple[int, dict[str, object]]:
        return HTTPStatus.OK, {"data": domain.plugin_categories()}

    def developer_plugins(request: Request) -> tuple[int, dict[str, object]]:
        actor = current_developer(request)
        if request.handler.command == "POST":
            body = request.json()
            result = domain_call(lambda: domain.create_plugin(actor, body.get("slug", ""), body.get("name", ""), body.get("description", ""), body.get("category", ""), body.get("license", "")))
            return HTTPStatus.CREATED, {"data": result}
        query = parse_qs(urlsplit(request.handler.path).query)
        return HTTPStatus.OK, {"data": domain.list_developer_plugins(actor, query_int(request, "page", 1), query_int(request, "page_size", 20))}

    def plugin_detail(request: Request) -> tuple[int, dict[str, object]]:
        segments = path_parts(request)
        plugin_ref = segments[2] if len(segments) > 2 and segments[1] == "plugins" else segments[3]
        if request.handler.command == "PATCH":
            result = domain_call(lambda: domain.update_plugin(current_developer(request), plugin_ref, request.json()))
        else:
            result = domain_call(lambda: domain.get_plugin(plugin_ref))
        latest = result.get("latest_version") or {}
        contract = {"id": result["id"], "name": result["name"], "description": result["description"],
                    "publisher": result.get("publisher", {"id": "", "name": result.get("developer", "")}),
                    "latestVersion": latest.get("version"), "permissions": result.get("permissions", []),
                    "supportedOs": result.get("supported_os", []), "status": result["status"]}
        return HTTPStatus.OK, {"data": result, **contract}

    def developer_plugin_stats(request: Request) -> tuple[int, dict[str, object]]:
        segments = path_parts(request)
        return HTTPStatus.OK, {"data": domain_call(lambda: domain.plugin_stats(current_developer(request), segments[3]))}

    def plugin_versions(request: Request) -> tuple[int, dict[str, object]]:
        segments = path_parts(request)
        plugin_ref = segments[3]
        if request.handler.command == "POST":
            body = request.json()
            result = domain_call(lambda: domain.add_plugin_version(current_developer(request), plugin_ref, body.get("version", ""), channel=body.get("channel", "stable"), min_ide_version=body.get("minIdeVersion", body.get("min_ide_version")), max_ide_version=body.get("maxIdeVersion", body.get("max_ide_version")), platforms=body.get("supportedOs", body.get("platforms", [])), changelog=body.get("releaseNotes", body.get("changelog", "")), permissions=body.get("permissions"), dependencies=body.get("dependencies")))
            return HTTPStatus.CREATED, {"data": result}
        actor = current_developer(request)
        return HTTPStatus.OK, {"data": domain_call(lambda: domain.list_plugin_versions(plugin_ref, actor))}

    def plugin_version_detail(request: Request) -> tuple[int, dict[str, object]]:
        segments = path_parts(request)
        developer_path = len(segments) > 1 and segments[1] == "developer"
        plugin_ref, version = (segments[3], segments[5]) if developer_path else (segments[2], segments[4])
        if request.handler.command == "DELETE":
            domain_call(lambda: domain.delete_plugin_version(current_developer(request), plugin_ref, version))
            return HTTPStatus.OK, {"data": {"status": "deleted"}}
        result = domain_call(lambda: domain.get_plugin_version(plugin_ref, version, current_developer(request) if developer_path else None))
        if developer_path:
            return HTTPStatus.OK, {"data": result}
        return HTTPStatus.OK, {"data": result, "version": result["version"], "releaseNotes": result["changelog"],
                               "minIdeVersion": result.get("min_ide_version"), "maxIdeVersion": result.get("max_ide_version"),
                               "supportedOs": result.get("platforms", []), "dependencies": result.get("dependencies", []),
                               "sha256": result.get("sha256")}

    def developer_publish(request: Request) -> tuple[int, dict[str, object]]:
        segments = path_parts(request)
        domain_call(lambda: domain.request_plugin_version_publish(current_developer(request), segments[3], segments[5]))
        return HTTPStatus.OK, {"data": {"status": "pending", "plugin_id": segments[3], "version": segments[5]}}

    def report_plugin(request: Request) -> tuple[int, dict[str, object]]:
        segments = path_parts(request)
        body = request.json()
        reporter = current_developer(request) if request.bearer_token() else None
        version = body.get("version", "")
        if not version or not body.get("reason", "").strip():
            raise ApiError(HTTPStatus.BAD_REQUEST, "invalid_report", "version and reason are required")
        plugin = domain_call(lambda: domain.get_plugin(segments[2], include_versions=False))
        version_row = domain_call(lambda: domain.get_plugin_version(plugin["id"], version, reporter))
        report_id = domain_call(lambda: distribution.open_report(version_row["id"], body.get("reason", ""), reporter))
        return HTTPStatus.CREATED, {"data": {"id": report_id, "status": "open"}}

    def plugin_download(request: Request) -> tuple[int, dict[str, object]]:
        segments = path_parts(request)
        query = parse_qs(urlsplit(request.handler.path).query)
        version = query.get("version", [""])[0]
        ide_version = query.get("ideVersion", query.get("ide_version", [""]))[0]
        platform = query.get("os", query.get("platform", [""]))[0]
        plugin = domain_call(lambda: domain.get_plugin(segments[2], include_versions=False))
        version_row = domain_call(lambda: domain.resolve_download_version(plugin["id"], version, ide_version, platform))
        version = version_row["version"]
        content, sha256 = domain_call(lambda: distribution.download_version(version_row["id"]))
        token = domain_call(lambda: distribution.issue_download_token(version_row["id"]))
        # Match expiresAt to the signed token's exact expiry.
        encoded = token.split(".", 1)[0]
        expires = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))["exp"]
        download_url = settings.public_base_url.rstrip("/") + "/api/v1/download?" + urlencode({"token": token, "raw": "1"})
        distribution.record_download("plugin_version", version_row["id"], request_id=request.request_id)
        return HTTPStatus.OK, {"data": {"plugin_id": plugin["id"], "version": version, "content_base64": base64.b64encode(content).decode("ascii"), "sha256": sha256},
                               "downloadUrl": download_url, "expiresAt": datetime.fromtimestamp(expires, timezone.utc).isoformat(),
                               "sha256": sha256, "size": len(content)}

    def plugin_compatibility(request: Request) -> tuple[int, dict[str, object]]:
        segments = path_parts(request)
        query = parse_qs(urlsplit(request.handler.path).query)
        ide_version = query.get("ide_version", [""])[0]
        platform = query.get("platform", [""])[0]
        if not ide_version or not platform:
            raise ApiError(HTTPStatus.BAD_REQUEST, "missing_compatibility_input", "ide_version and platform are required")
        return HTTPStatus.OK, {"data": domain_call(lambda: domain.plugin_compatibility(segments[2], ide_version, platform, query.get("channel", ["stable"])[0]))}

    def admin_stats(request: Request) -> tuple[int, dict[str, object]]:
        return HTTPStatus.OK, {"data": domain_call(lambda: domain.admin_stats(current_admin(request)))}

    def admin_audit_logs(request: Request) -> tuple[int, dict[str, object]]:
        return HTTPStatus.OK, {"data": domain_call(lambda: domain.audit_logs(current_admin(request), query_int(request, "limit", 100)))}

    def admin_reports(request: Request) -> tuple[int, dict[str, object]]:
        actor = current_admin(request)
        segments = path_parts(request)
        if len(segments) > 3:
            if request.handler.command == "PATCH":
                body = request.json()
                result = domain_call(lambda: domain.update_report(actor, segments[3], body.get("status", ""), body.get("resolution", "")))
            else:
                result = domain_call(lambda: domain.get_report(actor, segments[3]))
            return HTTPStatus.OK, {"data": result}
        query = parse_qs(urlsplit(request.handler.path).query)
        return HTTPStatus.OK, {"data": domain_call(lambda: domain.list_reports(actor, query.get("status", [None])[0]))}

    def admin_version_moderation(request: Request) -> tuple[int, dict[str, object]]:
        actor = current_admin(request)
        segments = path_parts(request)
        body = request.json()
        action = segments[6]
        if action == "approve":
            domain_call(lambda: domain.approve_version(actor, segments[3], segments[5]))
        else:
            domain_call(lambda: domain.reject_version(actor, segments[3], segments[5], body.get("reason", "")))
        return HTTPStatus.OK, {"data": {"status": action, "plugin_id": segments[3], "version": segments[5]}}

    def admin_plugin_block(request: Request) -> tuple[int, dict[str, object]]:
        actor = current_admin(request)
        segments = path_parts(request)
        body = request.json()
        blocked = segments[4] == "block"
        domain_call(lambda: domain.set_plugin_blocked(actor, segments[3], blocked, body.get("reason", "")))
        return HTTPStatus.OK, {"data": {"status": "blocked" if blocked else "unblocked", "plugin_id": segments[3]}}

    def admin_releases(request: Request) -> tuple[int, dict[str, object]]:
        actor = current_admin(request)
        segments = path_parts(request)
        if len(segments) == 3 and request.handler.command == "POST":
            body = request.json()
            version = body.get("version", "")
            channel = body.get("channel", "stable")
            release_notes = body.get("releaseNotes", body.get("changelog", ""))
            min_supported_version = body.get("minSupportedVersion")
            if not isinstance(version, str) or not version.strip():
                raise ApiError(HTTPStatus.BAD_REQUEST, "invalid_release", "version is required")
            if not isinstance(channel, str) or channel not in {"stable", "beta"}:
                raise ApiError(HTTPStatus.BAD_REQUEST, "invalid_release_channel", "channel must be stable or beta")
            if not isinstance(release_notes, str) or (min_supported_version is not None and not isinstance(min_supported_version, str)):
                raise ApiError(HTTPStatus.BAD_REQUEST, "invalid_release", "releaseNotes and minSupportedVersion must be strings")
            try:
                result = domain_call(lambda: domain.create_ide_release(
                    actor, version, body.get("platform", ""), body.get("architecture", ""),
                    channel, release_notes, min_supported_version,
                ))
            except ApiError as error:
                if error.status == HTTPStatus.CONFLICT and error.code == "release_exists":
                    return HTTPStatus.CONFLICT, {"message": "이미 등록된 IDE 버전이에요."}
                raise
            return HTTPStatus.CREATED, {"data": result, "releaseId": result["id"], "status": "draft"}
        version = segments[3]
        action = segments[4] if len(segments) > 4 else ""
        if action == "publish":
            result = domain_call(lambda: domain.publish_ide_release_admin(actor, version))
            return HTTPStatus.OK, {"data": result, "version": result["version"], "status": "published", "publishedAt": result["published_at"]}
        if action == "withdraw":
            domain_call(lambda: domain.withdraw_ide_release(actor, version))
            return HTTPStatus.OK, {"data": {"version": version, "status": "disabled"}}
        if action == "artifacts" and len(segments) > 5 and segments[5] == "upload-url":
            domain_call(lambda: domain.get_ide_release(version, include_unpublished=True, actor_id=actor))
            body = request.json()
            required = ("os", "arch", "fileName", "size", "contentType")
            supplied = set(required).intersection(body)
            if supplied and supplied != set(required):
                raise ApiError(HTTPStatus.BAD_REQUEST, "invalid_upload_metadata", "os, arch, fileName, size and contentType are required together")
            if supplied == set(required):
                if (not isinstance(body["os"], str) or not isinstance(body["arch"], str)
                        or not isinstance(body["fileName"], str) or type(body["size"]) is not int
                        or not isinstance(body["contentType"], str)):
                    raise ApiError(HTTPStatus.BAD_REQUEST, "invalid_upload_metadata", "Upload metadata has invalid field types")
                signed = domain_call(lambda: distribution.issue_release_upload(actor, version, body["os"], body["arch"], body["fileName"], body["size"], body["contentType"]))
                upload_url = f"{settings.public_base_url}/api/v1/admin/releases/{version}/artifacts?token={signed['token']}"
                legacy_token = distribution.issue_upload_token("release", actor, version, version)
                legacy = {"upload_url": f"/v1/admin/releases/{version}/artifacts?upload_token={legacy_token}",
                          "upload_token": legacy_token, "method": "POST", "expires_in": 300}
                return HTTPStatus.OK, {"data": legacy, "uploadUrl": upload_url, "objectKey": signed["objectKey"], "expiresAt": signed["expiresAt"]}
            token = distribution.issue_upload_token("release", actor, version, version)
            return HTTPStatus.OK, {"data": {"upload_url": f"/v1/admin/releases/{version}/artifacts?upload_token={token}", "upload_token": token, "method": "POST", "expires_in": 300}}
        if action == "artifacts" and request.handler.command == "POST":
            body = request.json()
            query = parse_qs(urlsplit(request.handler.path).query)
            upload_token = query.get("upload_token", [body.get("upload_token", "")])[0]
            if upload_token:
                payload = domain_call(lambda: distribution.decode_upload_token(upload_token))
                domain_call(lambda: distribution.validate_upload_token(upload_token, "release", actor, payload["resource"], payload["version"]))
                if payload["resource"] != version:
                    raise ApiError(HTTPStatus.FORBIDDEN, "invalid_upload_token", "Upload token scope does not match")
            try:
                content = base64.b64decode(body.get("content_base64", ""), validate=True)
            except (ValueError, binascii.Error) as exc:
                raise ApiError(HTTPStatus.BAD_REQUEST, "invalid_content", "content_base64 must be valid base64") from exc
            return HTTPStatus.CREATED, {"data": domain_call(lambda: distribution.upload_release_artifact(actor, version, content))}
        raise ApiError(HTTPStatus.NOT_FOUND, "not_found", "Route not found")

    def upload_release_put(request: Request) -> tuple[int, dict[str, object]]:
        version = path_parts(request)[3]
        query = parse_qs(urlsplit(request.handler.path).query)
        token = query.get("token", [""])[0]
        if not token:
            raise ApiError(HTTPStatus.BAD_REQUEST, "missing_token", "Signed upload token is required")
        content_type = request.handler.headers.get("Content-Type", "application/octet-stream").split(";", 1)[0].strip()
        result = domain_call(lambda: distribution.upload_release_with_token(token, version, request.body, content_type))
        return HTTPStatus.CREATED, {"data": result, "objectKey": result["storage_key"], "sha256": result["sha256"], "size": result["size_bytes"]}

    def release_detail(request: Request) -> tuple[int, dict[str, object]]:
        segments = path_parts(request)
        version = segments[2]
        if len(segments) > 3 and segments[3] == "download":
            query = parse_qs(urlsplit(request.handler.path).query)
            token = query.get("token", [""])[0]
            if token:
                content = domain_call(lambda: distribution.download_release_with_token(token, version))
                distribution.record_download("ide_release", version, request_id=request.request_id)
                return HTTPStatus.OK, content
            os_name = query.get("os", query.get("platform", [""]))[0]
            arch = query.get("arch", query.get("architecture", [""]))[0]
            if not os_name or not arch:
                content, sha256 = domain_call(lambda: distribution.download_release(version))
                distribution.record_download("ide_release", version, request_id=request.request_id)
                return HTTPStatus.OK, {"data": {"version": version, "content_base64": base64.b64encode(content).decode("ascii"), "sha256": sha256}}
            signed = domain_call(lambda: distribution.issue_release_download(version, os_name, arch))
            download_url = f"{settings.public_base_url}/api/v1/releases/{version}/download?{urlencode({'os': os_name, 'arch': arch, 'token': signed['token']})}"
            return HTTPStatus.OK, {"data": {"download_url": download_url, "expires_at": signed["expiresAt"], "sha256": signed["sha256"], "size": signed["size"]},
                                   "downloadUrl": download_url, "expiresAt": signed["expiresAt"], "sha256": signed["sha256"], "size": signed["size"]}
        result = domain_call(lambda: domain.get_ide_release(version))
        artifacts = [{"os": item["os"], "arch": item["arch"], "size": item["size"], "sha256": item["sha256"]} for item in result["artifacts"]]
        return HTTPStatus.OK, {"data": result, "version": result["version"], "channel": result["channel"],
                               "releaseNotes": result["changelog"], "publishedAt": result["published_at"], "artifacts": artifacts}

    def latest_release(request: Request) -> tuple[int, dict[str, object]]:
        query = parse_qs(urlsplit(request.handler.path).query)
        platform = query.get("os", query.get("platform", [None]))[0]
        result = domain_call(lambda: domain.latest_release(query.get("channel", ["stable"])[0], platform, query.get("arch", [None])[0]))
        return HTTPStatus.OK, {"data": result, "version": result["version"], "channel": result["channel"],
                               "publishedAt": result["published_at"], "releaseNotes": result["changelog"],
                               "minSupportedVersion": result.get("min_supported_version")}

    def update_check(request: Request) -> tuple[int, dict[str, object]]:
        query = parse_qs(urlsplit(request.handler.path).query)
        current = query.get("version", query.get("current_version", [""]))[0]
        if not current:
            raise ApiError(HTTPStatus.BAD_REQUEST, "missing_version", "version is required")
        platform = query.get("os", query.get("platform", [None]))[0]
        result = domain_call(lambda: domain.update_check(current, query.get("channel", ["stable"])[0], platform, query.get("arch", [None])[0]))
        # No mandatory-update metadata is stored, so existing releases remain optional.
        return HTTPStatus.OK, {"data": result, "updateAvailable": result["update_available"],
                               "latestVersion": result["latest"]["version"], "required": False,
                               "releaseNotes": result["latest"]["changelog"] or None}

    def developer_upload_url(request: Request) -> tuple[int, dict[str, object]]:
        segments = path_parts(request)
        actor = current_developer(request)
        domain_call(lambda: domain.get_plugin_version(segments[3], segments[5], actor))
        plugin = domain_call(lambda: domain.get_plugin(segments[3], include_versions=False, actor_id=actor))
        token = distribution.issue_upload_token("plugin", actor, plugin["slug"], segments[5])
        return HTTPStatus.OK, {"data": {"upload_url": f"/v1/plugins/upload?upload_token={token}", "upload_token": token, "method": "POST", "expires_in": 300, "plugin_id": segments[3], "version": segments[5]}}

    def download_token(request: Request) -> tuple[int, dict[str, object]]:
        query = parse_qs(urlsplit(request.handler.path).query)
        version_id = query.get("version_id", [""])[0]
        if not version_id:
            raise ApiError(HTTPStatus.BAD_REQUEST, "missing_version_id", "version_id is required")
        token = domain_call(lambda: distribution.issue_download_token(version_id))
        return HTTPStatus.OK, {"data": {"token": token, "expires_in": 300}}

    def download(request: Request) -> tuple[int, dict[str, object] | bytes]:
        query = parse_qs(urlsplit(request.handler.path).query)
        token = query.get("token", [""])[0]
        if not token:
            raise ApiError(HTTPStatus.BAD_REQUEST, "missing_token", "token is required")
        content, sha256 = domain_call(lambda: distribution.download(token))
        distribution.record_download("plugin_version", "downloaded", request_id=request.request_id)
        if query.get("raw", [""])[0] == "1":
            return HTTPStatus.OK, content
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
        ("GET", "/v1/auth/oauth/*/callback"): oauth_callback,
        ("GET", "/v1/auth/oauth/*"): oauth_start,
        ("POST", "/v1/plugins"): create_plugin,
        ("POST", "/v1/plugins/versions"): add_version,
        ("GET", "/v1/plugins/search"): search,
        ("GET", "/v1/plugins/compatible"): compatible,
        ("GET", "/v1/releases"): releases,
        ("POST", "/v1/plugins/upload"): upload,
        ("POST", "/v1/plugins/publish"): publish,
        ("GET", "/v1/plugins"): plugin_list,
        ("GET", "/v1/plugin-categories"): plugin_categories,
        ("GET", "/v1/plugins/*"): plugin_detail,
        ("GET", "/v1/plugins/*/download"): plugin_download,
        ("GET", "/v1/plugins/*/compatibility"): plugin_compatibility,
        ("GET", "/v1/plugins/*/versions"): public_plugin_versions,
        ("GET", "/v1/plugins/*/versions/*"): plugin_version_detail,
        ("POST", "/v1/plugins/*/reports"): report_plugin,
        ("GET", "/v1/developer/plugins"): developer_plugins,
        ("POST", "/v1/developer/plugins"): developer_plugins,
        ("PATCH", "/v1/developer/plugins/*"): plugin_detail,
        ("GET", "/v1/developer/plugins/*/stats"): developer_plugin_stats,
        ("POST", "/v1/developer/plugins/*/versions"): plugin_versions,
        ("GET", "/v1/developer/plugins/*/versions"): plugin_versions,
        ("GET", "/v1/developer/plugins/*/versions/*"): plugin_version_detail,
        ("DELETE", "/v1/developer/plugins/*/versions/*"): plugin_version_detail,
        ("POST", "/v1/developer/plugins/*/versions/*/upload-url"): developer_upload_url,
        ("POST", "/v1/developer/plugins/*/versions/*/publish"): developer_publish,
        ("GET", "/v1/admin/stats"): admin_stats,
        ("GET", "/v1/admin/audit-logs"): admin_audit_logs,
        ("GET", "/v1/admin/reports"): admin_reports,
        ("GET", "/v1/admin/reports/*"): admin_reports,
        ("PATCH", "/v1/admin/reports/*"): admin_reports,
        ("POST", "/v1/admin/plugins/*/versions/*/approve"): admin_version_moderation,
        ("POST", "/v1/admin/plugins/*/versions/*/reject"): admin_version_moderation,
        ("POST", "/v1/admin/plugins/*/block"): admin_plugin_block,
        ("POST", "/v1/admin/plugins/*/unblock"): admin_plugin_block,
        ("POST", "/v1/admin/releases"): admin_releases,
        ("POST", "/v1/admin/releases/*/publish"): admin_releases,
        ("POST", "/v1/admin/releases/*/withdraw"): admin_releases,
        ("POST", "/v1/admin/releases/*/artifacts"): admin_releases,
        ("POST", "/v1/admin/releases/*/artifacts/upload-url"): admin_releases,
        ("PUT", "/v1/admin/releases/*/artifacts"): upload_release_put,
        ("GET", "/v1/releases/latest"): latest_release,
        ("GET", "/v1/releases/*/download"): release_detail,
        ("GET", "/v1/releases/*"): release_detail,
        ("GET", "/v1/update/check"): update_check,
        ("GET", "/v1/health"): health,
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
