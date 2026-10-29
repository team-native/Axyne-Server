"""Application services for identity, catalog, versions, and releases."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .db import database


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(value: datetime) -> str:
    return value.isoformat()


def _password_digest(password: str, salt: Optional[bytes] = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
    return f"pbkdf2_sha256$120000${salt.hex()}${digest.hex()}"


def _verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, rounds, salt_hex, digest_hex = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(rounds))
        return hmac.compare_digest(actual.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def _token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Session:
    developer_id: str
    token: str
    expires_at: str
    token_kind: str = "access"
    role: str = "developer"
    refresh_token: Optional[str] = None
    refresh_expires_at: Optional[str] = None
    expires_in: int = 0

    def as_dict(self) -> Dict[str, Any]:
        value: Dict[str, Any] = {"developer_id": self.developer_id, "role": self.role, "access_token": self.token, "token": self.token, "expires_at": self.expires_at}
        if self.refresh_token:
            value.update({"refresh_token": self.refresh_token, "refresh_expires_at": self.refresh_expires_at})
        return value


class DomainError(Exception):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class BackendService:
    """Transactional application services over the foundation schema."""

    def __init__(self, database_path: Path, oauth_settings: Any = None) -> None:
        self.database_path = database_path
        self.oauth_settings = oauth_settings

    def register_developer(self, email: str, display_name: str, password: str) -> Dict[str, str]:
        if not email or "@" not in email:
            raise DomainError("invalid_email", "A valid email is required")
        if len(password) < 8:
            raise DomainError("weak_password", "Password must contain at least 8 characters")
        developer_id = str(uuid.uuid4())
        with database(self.database_path) as connection:
            try:
                connection.execute(
                    "INSERT INTO developers(id, email, display_name, password_digest) VALUES (?, ?, ?, ?)",
                    (developer_id, email.casefold(), display_name.strip(), _password_digest(password)),
                )
            except Exception as exc:
                if "UNIQUE constraint failed" in str(exc):
                    raise DomainError("email_taken", "Email is already registered", 409) from exc
                raise
        return {"id": developer_id, "email": email.casefold(), "display_name": display_name.strip(), "role": "developer"}

    def login(self, email: str, password: str, ttl_hours: int = 24) -> Session:
        with database(self.database_path) as connection:
            row = connection.execute(
                "SELECT id, password_digest, status, role FROM developers WHERE email = ?", (email.casefold(),)
            ).fetchone()
            if not row or row["status"] != "active" or not _verify_password(password, row["password_digest"]):
                raise DomainError("invalid_credentials", "Email or password is incorrect", 401)
            access = self._issue_session(connection, row["id"], "access", timedelta(hours=ttl_hours))
            refresh = self._issue_session(connection, row["id"], "refresh", timedelta(days=30))
            return Session(row["id"], access.token, access.expires_at, "access", row["role"], refresh.token, refresh.expires_at, access.expires_in)

    @staticmethod
    def _issue_session(connection: Any, developer_id: str, token_kind: str, lifetime: timedelta) -> Session:
        token = secrets.token_urlsafe(32)
        expires = _now() + lifetime
        connection.execute(
            "INSERT INTO sessions(id, developer_id, token_digest, token_kind, expires_at) VALUES (?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), developer_id, _token_digest(token), token_kind, _stamp(expires)),
        )
        return Session(developer_id, token, _stamp(expires), token_kind, expires_in=int(lifetime.total_seconds()))

    def authenticate(self, token: str, token_kind: str = "access") -> str:
        with database(self.database_path) as connection:
            row = connection.execute(
                "SELECT developer_id, expires_at, revoked_at, token_kind FROM sessions WHERE token_digest = ?",
                (_token_digest(token),),
            ).fetchone()
        if not row or row["revoked_at"] or row["token_kind"] != token_kind:
            raise DomainError("invalid_session", "Session is invalid", 401)
        if datetime.fromisoformat(row["expires_at"]) <= _now():
            raise DomainError("expired_session", "Session has expired", 401)
        return row["developer_id"]

    def refresh(self, refresh_token: str) -> Session:
        with database(self.database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            developer_id = self.authenticate(refresh_token, "refresh")
            row = connection.execute("SELECT role, status FROM developers WHERE id = ?", (developer_id,)).fetchone()
            if not row:
                raise DomainError("developer_not_found", "Developer was not found", 404)
            if row["status"] != "active":
                raise DomainError("developer_suspended", "Developer account is suspended", 403)
            rotated = connection.execute(
                "UPDATE sessions SET revoked_at = CURRENT_TIMESTAMP "
                "WHERE token_digest = ? AND token_kind = 'refresh' AND revoked_at IS NULL",
                (_token_digest(refresh_token),),
            )
            if rotated.rowcount != 1:
                raise DomainError("invalid_session", "Session is invalid", 401)
            access = self._issue_session(connection, developer_id, "access", timedelta(hours=1))
            refresh = self._issue_session(connection, developer_id, "refresh", timedelta(days=30))
            return Session(developer_id, access.token, access.expires_at, "access", row["role"], refresh.token, refresh.expires_at, access.expires_in)

    def revoke_session(self, token: str) -> None:
        with database(self.database_path) as connection:
            row = connection.execute("SELECT developer_id FROM sessions WHERE token_digest = ? AND revoked_at IS NULL", (_token_digest(token),)).fetchone()
            if not row:
                raise DomainError("invalid_session", "Session is invalid", 401)
            connection.execute("UPDATE sessions SET revoked_at = CURRENT_TIMESTAMP WHERE developer_id = ? AND revoked_at IS NULL", (row["developer_id"],))

    def get_developer(self, developer_id: str) -> Dict[str, Any]:
        with database(self.database_path) as connection:
            row = connection.execute("SELECT id, email, display_name, role, status, created_at FROM developers WHERE id = ?", (developer_id,)).fetchone()
        if not row:
            raise DomainError("developer_not_found", "Developer was not found", 404)
        return dict(row)

    def require_role(self, developer_id: str, *roles: str) -> Dict[str, Any]:
        with database(self.database_path) as connection:
            return self._require_role(connection, developer_id, *roles)

    def admin_stats(self, actor_id: str) -> Dict[str, int]:
        self.require_role(actor_id, "admin")
        with database(self.database_path) as connection:
            return {
                "developers": connection.execute("SELECT COUNT(*) FROM developers").fetchone()[0],
                "plugins": connection.execute("SELECT COUNT(*) FROM plugins").fetchone()[0],
                "published_plugins": connection.execute("SELECT COUNT(*) FROM plugins WHERE status = 'published'").fetchone()[0],
                "plugin_versions": connection.execute("SELECT COUNT(*) FROM plugin_versions").fetchone()[0],
                "reports_open": connection.execute("SELECT COUNT(*) FROM reports WHERE status IN ('open', 'reviewing')").fetchone()[0],
                "downloads": connection.execute("SELECT COUNT(*) FROM download_events").fetchone()[0],
                "releases": connection.execute("SELECT COUNT(*) FROM ide_releases").fetchone()[0],
            }

    def audit_logs(self, actor_id: str, limit: int = 100) -> List[Dict[str, Any]]:
        self.require_role(actor_id, "admin")
        with database(self.database_path) as connection:
            rows = connection.execute("SELECT id, actor_id, action, resource_type, resource_id, request_id, metadata_json, created_at FROM audit_logs ORDER BY created_at DESC LIMIT ?", (min(max(limit, 1), 500),)).fetchall()
        result = []
        for row in rows:
            value = dict(row)
            value["metadata"] = json.loads(value.pop("metadata_json") or "{}")
            result.append(value)
        return result

    def list_reports(self, actor_id: str, status: Optional[str] = None) -> List[Dict[str, Any]]:
        self.require_role(actor_id, "admin")
        with database(self.database_path) as connection:
            if status:
                rows = connection.execute("SELECT * FROM reports WHERE status = ? ORDER BY created_at DESC", (status,)).fetchall()
            else:
                rows = connection.execute("SELECT * FROM reports ORDER BY created_at DESC").fetchall()
        return [dict(row) for row in rows]

    def get_report(self, actor_id: str, report_id: str) -> Dict[str, Any]:
        self.require_role(actor_id, "admin")
        with database(self.database_path) as connection:
            row = connection.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
        if not row:
            raise DomainError("report_not_found", "Report was not found", 404)
        return dict(row)

    def update_report(self, actor_id: str, report_id: str, status: str, resolution: str = "") -> Dict[str, Any]:
        self.require_role(actor_id, "admin")
        if status not in {"open", "reviewing", "resolved", "rejected"}:
            raise DomainError("invalid_report_status", "Report status is invalid", 400)
        if status in {"resolved", "rejected"} and not resolution.strip():
            raise DomainError("missing_resolution", "A resolution is required", 400)
        with database(self.database_path) as connection:
            current = connection.execute("SELECT status FROM reports WHERE id = ?", (report_id,)).fetchone()
            if not current:
                raise DomainError("report_not_found", "Report was not found", 404)
            allowed = {"open": {"open", "reviewing"}, "reviewing": {"reviewing", "resolved", "rejected"}, "resolved": {"resolved"}, "rejected": {"rejected"}}
            if status not in allowed[current["status"]]:
                raise DomainError("invalid_report_transition", "Report status transition is not allowed", 409)
            connection.execute("UPDATE reports SET status = ?, resolution = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (status, resolution, report_id))
            self._audit(connection, actor_id, "report_status", "report", report_id, {"status": status})
            row = connection.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
        return dict(row)

    def approve_version(self, actor_id: str, plugin_ref: str, version: str) -> None:
        self.require_role(actor_id, "admin")
        with database(self.database_path) as connection:
            plugin = self._plugin_row(connection, plugin_ref)
            row = connection.execute("SELECT id, status, storage_key FROM plugin_versions WHERE plugin_id = ? AND version = ?", (plugin["id"], version)).fetchone()
            if not row:
                raise DomainError("version_not_found", "Plugin version was not found", 404)
            if row["status"] != "pending" or not row["storage_key"]:
                raise DomainError("invalid_version_transition", "Only pending versions with an artifact can be approved", 409)
            connection.execute("UPDATE plugin_versions SET status = 'published', published_at = COALESCE(published_at, CURRENT_TIMESTAMP) WHERE id = ?", (row["id"],))
            connection.execute("UPDATE plugins SET status = 'published', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (plugin["id"],))
            self._audit(connection, actor_id, "approve", "plugin_version", row["id"], {})

    def reject_version(self, actor_id: str, plugin_ref: str, version: str, reason: str = "") -> None:
        self.require_role(actor_id, "admin")
        if not reason.strip():
            raise DomainError("missing_rejection_reason", "A rejection reason is required", 400)
        with database(self.database_path) as connection:
            plugin = self._plugin_row(connection, plugin_ref)
            row = connection.execute("SELECT id, status FROM plugin_versions WHERE plugin_id = ? AND version = ?", (plugin["id"], version)).fetchone()
            if not row:
                raise DomainError("version_not_found", "Plugin version was not found", 404)
            if row["status"] != "pending":
                raise DomainError("invalid_version_transition", "Only pending versions can be rejected", 409)
            connection.execute("UPDATE plugin_versions SET status = 'blocked' WHERE id = ?", (row["id"],))
            self._audit(connection, actor_id, "reject", "plugin_version", row["id"], {"reason": reason})

    def set_plugin_blocked(self, actor_id: str, plugin_ref: str, blocked: bool, reason: str = "") -> None:
        self.require_role(actor_id, "admin")
        with database(self.database_path) as connection:
            plugin = self._plugin_row(connection, plugin_ref)
            status = "blocked" if blocked else ("published" if connection.execute("SELECT 1 FROM plugin_versions WHERE plugin_id = ? AND status = 'published' LIMIT 1", (plugin["id"],)).fetchone() else "draft")
            connection.execute("UPDATE plugins SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (status, plugin["id"]))
            if blocked:
                connection.execute("UPDATE plugin_versions SET status = 'blocked' WHERE plugin_id = ?", (plugin["id"],))
            self._audit(connection, actor_id, "block" if blocked else "unblock", "plugin", plugin["id"], {"reason": reason})

    def create_ide_release(self, actor_id: str, version: str, platform: str, architecture: str, channel: str = "stable", changelog: str = "", min_supported_version: Optional[str] = None) -> Dict[str, Any]:
        self.require_role(actor_id, "admin")
        release_id = str(uuid.uuid4())
        with database(self.database_path) as connection:
            try:
                connection.execute("INSERT INTO ide_releases(id, version, channel, platform, architecture, changelog, min_supported_version, status) VALUES (?, ?, ?, ?, ?, ?, ?, 'draft')", (release_id, version, channel, platform, architecture, changelog, min_supported_version))
            except Exception as exc:
                if "UNIQUE constraint failed" in str(exc):
                    raise DomainError("release_exists", "Release version already exists", 409) from exc
                raise
            self._audit(connection, actor_id, "create", "ide_release", release_id, {"version": version})
        return {"id": release_id, "version": version, "channel": channel, "platform": platform, "architecture": architecture, "min_supported_version": min_supported_version, "status": "draft"}

    def get_ide_release(self, version: str, include_unpublished: bool = False, actor_id: Optional[str] = None) -> Dict[str, Any]:
        with database(self.database_path) as connection:
            row = connection.execute("SELECT * FROM ide_releases WHERE version = ?", (version,)).fetchone()
            artifacts = connection.execute(
                "SELECT os, arch, size_bytes AS size, sha256 FROM ide_release_artifacts WHERE release_id = ? ORDER BY os, arch",
                (row["id"],),
            ).fetchall() if row else []
        if not row or (row["status"] != "published" and not include_unpublished):
            raise DomainError("release_not_found", "Release was not found", 404)
        result = dict(row)
        result["artifacts"] = [dict(item) for item in artifacts]
        if row["storage_key"] and not any(item["os"] == row["platform"] and item["arch"] == row["architecture"] for item in result["artifacts"]):
            result["artifacts"].append({"os": row["platform"], "arch": row["architecture"], "size": row["size_bytes"], "sha256": row["sha256"]})
        return result

    def publish_ide_release_admin(self, actor_id: str, version: str) -> Dict[str, Any]:
        self.require_role(actor_id, "admin")
        with database(self.database_path) as connection:
            row = connection.execute("SELECT id, status, storage_key FROM ide_releases WHERE version = ?", (version,)).fetchone()
            if not row:
                raise DomainError("release_not_found", "Release was not found", 404)
            artifact_count = connection.execute("SELECT COUNT(*) FROM ide_release_artifacts WHERE release_id = ?", (row["id"],)).fetchone()[0]
            if row["status"] != "draft" or (not row["storage_key"] and artifact_count == 0):
                raise DomainError("invalid_release_transition", "Only draft releases with an artifact can be published", 409)
            connection.execute("UPDATE ide_releases SET status = 'published', published_at = CURRENT_TIMESTAMP WHERE version = ?", (version,))
            self._audit(connection, actor_id, "publish", "ide_release", version, {})
        return self.get_ide_release(version, include_unpublished=True)

    def withdraw_ide_release(self, actor_id: str, version: str) -> None:
        self.require_role(actor_id, "admin")
        with database(self.database_path) as connection:
            changed = connection.execute("UPDATE ide_releases SET status = 'disabled' WHERE version = ?", (version,)).rowcount
            if not changed:
                raise DomainError("release_not_found", "Release was not found", 404)
            self._audit(connection, actor_id, "withdraw", "ide_release", version, {})

    def latest_release(self, channel: str = "stable", platform: Optional[str] = None, architecture: Optional[str] = None) -> Dict[str, Any]:
        rows = self.list_ide_releases(channel, platform, architecture)
        if not rows:
            raise DomainError("release_not_found", "No matching release was found", 404)
        selected = max(rows, key=lambda row: self._version_key(row["version"]))
        return self.get_ide_release(selected["version"])

    @staticmethod
    def _version_key(value: str) -> tuple[int, int, int, str]:
        parts = value.split("-", 1)
        numbers = [int(piece) if piece.isdigit() else 0 for piece in parts[0].split(".")[:3]]
        numbers += [0] * (3 - len(numbers))
        return numbers[0], numbers[1], numbers[2], parts[1] if len(parts) > 1 else ""

    def update_check(self, current_version: str, channel: str = "stable", platform: Optional[str] = None, architecture: Optional[str] = None) -> Dict[str, Any]:
        latest = self.latest_release(channel, platform, architecture)
        return {"update_available": self._compare_versions(latest["version"], current_version) > 0, "current_version": current_version, "latest": latest}

    @staticmethod
    def _audit(connection: Any, actor_id: str, action: str, resource_type: str, resource_id: str, metadata: Dict[str, Any]) -> None:
        connection.execute("INSERT INTO audit_logs(id, actor_id, action, resource_type, resource_id, metadata_json) VALUES (?, ?, ?, ?, ?, ?)", (str(uuid.uuid4()), actor_id, action, resource_type, resource_id, json.dumps(metadata)))

    def oauth_start(self, provider: str) -> Dict[str, str]:
        provider_config = self._oauth_config(provider)
        if not provider_config["client_id"] or not provider_config["client_secret"]:
            raise DomainError("oauth_not_configured", "OAuth provider is not configured", 503)
        state = secrets.token_urlsafe(32)
        expires = _now() + timedelta(minutes=10)
        with database(self.database_path) as connection:
            connection.execute("INSERT INTO oauth_states(state, provider, expires_at) VALUES (?, ?, ?)", (state, provider, _stamp(expires)))
        redirect_uri = self._oauth_redirect_uri(provider)
        query = urllib.parse.urlencode({"client_id": provider_config["client_id"], "redirect_uri": redirect_uri, "response_type": "code", "scope": provider_config["scope"], "state": state})
        return {"provider": provider, "state": state, "authorization_url": f"{provider_config['authorize_url']}?{query}"}

    def _oauth_config(self, provider: str) -> Dict[str, str]:
        settings = self.oauth_settings
        if provider == "github":
            return {"client_id": getattr(settings, "github_oauth_client_id", os.getenv("AXYNE_GITHUB_OAUTH_CLIENT_ID", "")), "client_secret": getattr(settings, "github_oauth_client_secret", os.getenv("AXYNE_GITHUB_OAUTH_CLIENT_SECRET", "")), "authorize_url": "https://github.com/login/oauth/authorize", "token_url": "https://github.com/login/oauth/access_token", "user_url": "https://api.github.com/user", "scope": "read:user user:email"}
        if provider == "google":
            return {"client_id": getattr(settings, "google_oauth_client_id", os.getenv("AXYNE_GOOGLE_OAUTH_CLIENT_ID", "")), "client_secret": getattr(settings, "google_oauth_client_secret", os.getenv("AXYNE_GOOGLE_OAUTH_CLIENT_SECRET", "")), "authorize_url": "https://accounts.google.com/o/oauth2/v2/auth", "token_url": "https://oauth2.googleapis.com/token", "user_url": "https://openidconnect.googleapis.com/v1/userinfo", "scope": "openid email profile"}
        raise DomainError("unsupported_oauth_provider", "OAuth provider is not supported", 400)

    def _oauth_redirect_uri(self, provider: str) -> str:
        base = getattr(self.oauth_settings, "public_base_url", os.getenv("AXYNE_PUBLIC_BASE_URL", "http://127.0.0.1:8080")).rstrip("/")
        return f"{base}/api/v1/auth/oauth/{provider}/callback"

    def _oauth_identity(self, provider: str, code: str, state: str) -> Dict[str, str]:
        config = self._oauth_config(provider)
        with database(self.database_path) as connection:
            state_row = connection.execute("SELECT provider, expires_at FROM oauth_states WHERE state = ?", (state,)).fetchone()
            connection.execute("DELETE FROM oauth_states WHERE state = ?", (state,))
        if not state_row or state_row["provider"] != provider or datetime.fromisoformat(state_row["expires_at"]) <= _now():
            raise DomainError("invalid_oauth_state", "OAuth state is invalid or expired", 400)
        form = urllib.parse.urlencode({"client_id": config["client_id"], "client_secret": config["client_secret"], "code": code, "redirect_uri": self._oauth_redirect_uri(provider)}).encode()
        token_request = urllib.request.Request(config["token_url"], data=form, headers={"Accept": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(token_request, timeout=10) as response:
                token_payload = json.loads(response.read().decode("utf-8"))
            access_token = token_payload.get("access_token", "")
            if not access_token:
                raise DomainError("oauth_token_exchange_failed", "OAuth token exchange failed", 502)
            user_request = urllib.request.Request(config["user_url"], headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"})
            with urllib.request.urlopen(user_request, timeout=10) as response:
                identity = json.loads(response.read().decode("utf-8"))
        except DomainError:
            raise
        except Exception as exc:
            raise DomainError("oauth_provider_unavailable", "OAuth provider is unavailable", 502) from exc
        email = identity.get("email", "")
        if not email or "@" not in email:
            raise DomainError("oauth_email_unavailable", "OAuth provider did not return a verified email", 400)
        return {"email": email, "display_name": identity.get("name") or identity.get("login") or email.split("@", 1)[0]}

    def oauth_callback(self, provider: str, code: str, state: str) -> Session:
        if not code or not state:
            raise DomainError("missing_oauth_parameters", "OAuth code and state are required", 400)
        identity = self._oauth_identity(provider, code, state)
        email, display_name = identity["email"], identity["display_name"]
        try:
            with database(self.database_path) as connection:
                row = connection.execute("SELECT id, role, status FROM developers WHERE email = ?", (email.casefold(),)).fetchone()
                if row and row["status"] != "active":
                    raise DomainError("developer_suspended", "Developer account is suspended", 403)
                if not row:
                    developer_id = str(uuid.uuid4())
                    connection.execute("INSERT INTO developers(id, email, display_name, password_digest) VALUES (?, ?, ?, ?)", (developer_id, email.casefold(), display_name, _password_digest(secrets.token_urlsafe(32))))
                    role = "developer"
                else:
                    developer_id, role = row["id"], row["role"]
                access = self._issue_session(connection, developer_id, "access", timedelta(hours=24))
                refresh = self._issue_session(connection, developer_id, "refresh", timedelta(days=30))
                return Session(developer_id, access.token, access.expires_at, "access", role, refresh.token, refresh.expires_at)
        except DomainError:
            raise
        except Exception as exc:
            if "UNIQUE constraint failed" in str(exc):
                raise DomainError("email_taken", "Email is already registered", 409) from exc
            raise

    @staticmethod
    def _require_role(connection: Any, developer_id: str, *roles: str) -> Dict[str, Any]:
        row = connection.execute("SELECT id, email, display_name, role, status FROM developers WHERE id = ?", (developer_id,)).fetchone()
        if not row or row["status"] != "active":
            raise DomainError("developer_not_found", "Developer was not found", 404)
        if roles and row["role"] not in roles:
            raise DomainError("forbidden", "Required role is missing", 403)
        return dict(row)

    def create_plugin(self, owner_id: str, slug: str, name: str, description: str = "", category: str = "", license_name: str = "") -> Dict[str, Any]:
        plugin_id = str(uuid.uuid4())
        with database(self.database_path) as connection:
            self._require_developer(connection, owner_id)
            try:
                connection.execute(
                    "INSERT INTO plugins(id, slug, name, description, category, license, owner_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (plugin_id, slug, name, description, category, license_name, owner_id),
                )
            except Exception as exc:
                if "UNIQUE constraint failed" in str(exc):
                    raise DomainError("slug_taken", "Plugin slug is already registered", 409) from exc
                raise
        return {"id": plugin_id, "slug": slug, "name": name, "status": "draft", "owner_id": owner_id}

    def add_plugin_version(
        self,
        actor_id: str,
        plugin_slug: str,
        version: str,
        *,
        channel: str = "stable",
        min_ide_version: Optional[str] = None,
        max_ide_version: Optional[str] = None,
        platforms: Optional[List[str]] = None,
        changelog: str = "",
        permissions: Optional[List[str]] = None,
        dependencies: Optional[List[Dict[str, str]]] = None,
    ) -> Dict[str, Any]:
        if permissions is not None and (not isinstance(permissions, list) or not all(isinstance(item, str) for item in permissions)):
            raise DomainError("invalid_permissions", "permissions must be a list of strings", 400)
        if dependencies is not None and (not isinstance(dependencies, list) or any(not isinstance(item, dict) or not isinstance(item.get("pluginId"), str) or not isinstance(item.get("versionRange"), str) for item in dependencies)):
            raise DomainError("invalid_dependencies", "dependencies must contain pluginId and versionRange", 400)
        with database(self.database_path) as connection:
            plugin = connection.execute("SELECT * FROM plugins WHERE slug = ?", (plugin_slug,)).fetchone()
            if not plugin:
                raise DomainError("plugin_not_found", "Plugin was not found", 404)
            self._require_owner(connection, plugin["id"], actor_id)
            version_id = str(uuid.uuid4())
            try:
                connection.execute(
                    """INSERT INTO plugin_versions(
                        id, plugin_id, version, channel, min_ide_version, max_ide_version,
                        platforms_json, changelog, permissions_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (version_id, plugin["id"], version, channel, min_ide_version, max_ide_version, json.dumps(platforms or []), changelog, json.dumps(permissions or [])),
                )
                for dependency in dependencies or []:
                    target = connection.execute("SELECT slug FROM plugins WHERE id = ? OR slug = ?", (dependency["pluginId"], dependency["pluginId"])).fetchone()
                    if not target:
                        raise DomainError("dependency_not_found", f"Dependency plugin was not found: {dependency['pluginId']}", 404)
                    connection.execute("INSERT INTO plugin_dependencies(plugin_version_id, dependency_plugin_slug, version_range) VALUES (?, ?, ?)", (version_id, target["slug"], dependency["versionRange"]))
            except Exception as exc:
                if "UNIQUE constraint failed" in str(exc):
                    raise DomainError("version_taken", "Plugin version already exists for this channel", 409) from exc
                raise
        return {"id": version_id, "plugin_slug": plugin_slug, "version": version, "channel": channel, "status": "draft"}

    def publish_plugin_version(self, actor_id: str, version_id: str) -> None:
        with database(self.database_path) as connection:
            row = connection.execute(
                "SELECT p.id, p.status AS plugin_status FROM plugin_versions v JOIN plugins p ON p.id = v.plugin_id WHERE v.id = ?",
                (version_id,),
            ).fetchone()
            if not row:
                raise DomainError("version_not_found", "Plugin version was not found", 404)
            self._require_owner(connection, row["id"], actor_id)
            connection.execute("UPDATE plugin_versions SET status = 'published', published_at = COALESCE(published_at, CURRENT_TIMESTAMP) WHERE id = ?", (version_id,))
            connection.execute("UPDATE plugins SET status = 'published', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (row["id"],))

    def publish_plugin_version_ref(self, actor_id: str, plugin_ref: str, version: str) -> None:
        with database(self.database_path) as connection:
            plugin = self._plugin_row(connection, plugin_ref)
            self._require_owner(connection, plugin["id"], actor_id)
            row = connection.execute("SELECT id FROM plugin_versions WHERE plugin_id = ? AND version = ?", (plugin["id"], version)).fetchone()
            if not row:
                raise DomainError("version_not_found", "Plugin version was not found", 404)
        self.publish_plugin_version(actor_id, row["id"])

    def request_plugin_version_publish(self, actor_id: str, plugin_ref: str, version: str) -> None:
        with database(self.database_path) as connection:
            plugin = self._plugin_row(connection, plugin_ref)
            self._require_owner(connection, plugin["id"], actor_id)
            row = connection.execute("SELECT id, status, storage_key FROM plugin_versions WHERE plugin_id = ? AND version = ?", (plugin["id"], version)).fetchone()
            if not row:
                raise DomainError("version_not_found", "Plugin version was not found", 404)
            if row["status"] not in {"draft", "pending"} or not row["storage_key"]:
                raise DomainError("invalid_version_transition", "Only an uploaded draft version can be submitted", 409)
            connection.execute("UPDATE plugin_versions SET status = 'pending' WHERE id = ?", (row["id"],))
            connection.execute("UPDATE plugins SET status = 'pending', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (plugin["id"],))

    def publish_ide_release(
        self,
        version: str,
        platform: str,
        architecture: str,
        *,
        channel: str = "stable",
        changelog: str = "",
    ) -> Dict[str, str]:
        release_id = str(uuid.uuid4())
        with database(self.database_path) as connection:
            connection.execute(
                "INSERT INTO ide_releases(id, version, channel, platform, architecture, changelog, status, published_at) VALUES (?, ?, ?, ?, ?, ?, 'published', CURRENT_TIMESTAMP)",
                (release_id, version, channel, platform, architecture, changelog),
            )
        return {"id": release_id, "version": version, "channel": channel, "status": "published"}

    def list_ide_releases(self, channel: Optional[str] = None, platform: Optional[str] = None, architecture: Optional[str] = None) -> List[Dict[str, Any]]:
        clauses = ["r.status = 'published'"]
        values: List[Any] = []
        if channel:
            clauses.append("r.channel = ?")
            values.append(channel)
        if platform and architecture:
            clauses.append("(EXISTS (SELECT 1 FROM ide_release_artifacts a WHERE a.release_id = r.id AND a.os = ? AND a.arch = ?) OR (r.platform = ? AND r.architecture = ?))")
            values.extend((platform, architecture, platform, architecture))
        elif platform:
            clauses.append("(EXISTS (SELECT 1 FROM ide_release_artifacts a WHERE a.release_id = r.id AND a.os = ?) OR r.platform = ?)")
            values.extend((platform, platform))
        elif architecture:
            clauses.append("(EXISTS (SELECT 1 FROM ide_release_artifacts a WHERE a.release_id = r.id AND a.arch = ?) OR r.architecture = ?)")
            values.extend((architecture, architecture))
        with database(self.database_path) as connection:
            rows = connection.execute(
                f"SELECT r.id, r.version, r.channel, r.platform, r.architecture, r.sha256, r.size_bytes, r.changelog, r.min_supported_version, COALESCE(r.published_at, r.created_at) AS published_at FROM ide_releases r WHERE {' AND '.join(clauses)} ORDER BY r.created_at DESC",
                values,
            ).fetchall()
        return [dict(row) for row in rows]

    def compatible_plugins(self, ide_version: str, platform: str, channel: str = "stable") -> List[Dict[str, Any]]:
        with database(self.database_path) as connection:
            rows = connection.execute(
                """SELECT p.slug, p.name, v.version, v.channel, v.platforms_json, v.min_ide_version, v.max_ide_version
                   FROM plugin_versions v JOIN plugins p ON p.id = v.plugin_id
                   WHERE v.status = 'published' AND p.status = 'published' AND v.channel = ?""",
                (channel,),
            ).fetchall()
        result: List[Dict[str, Any]] = []
        for row in rows:
            platforms = json.loads(row["platforms_json"] or "[]")
            if platforms and platform not in platforms:
                continue
            if row["min_ide_version"] and self._compare_versions(ide_version, row["min_ide_version"]) < 0:
                continue
            if row["max_ide_version"] and self._compare_versions(ide_version, row["max_ide_version"]) > 0:
                continue
            result.append({"slug": row["slug"], "name": row["name"], "version": row["version"], "channel": row["channel"]})
        return result

    def plugin_compatibility(self, plugin_ref: str, ide_version: str, platform: str, channel: str = "stable") -> Dict[str, Any]:
        plugin = self.get_plugin(plugin_ref, include_versions=False)
        matches = [item for item in self.compatible_plugins(ide_version, platform, channel) if item["slug"] == plugin["slug"]]
        return {"plugin_id": plugin["id"], "slug": plugin["slug"], "compatible": bool(matches), "versions": matches}

    def list_plugins(self, query: str = "", category: str = "", page: int = 1, page_size: int = 20, platform: Optional[str] = None, ide_version: Optional[str] = None) -> Dict[str, Any]:
        page = max(page, 1)
        page_size = min(max(page_size, 1), 100)
        pattern = f"%{query}%"
        clauses = ["p.status = 'published'", "(p.name LIKE ? OR p.slug LIKE ? OR p.description LIKE ?)"]
        values: List[Any] = [pattern, pattern, pattern]
        if category:
            clauses.append("p.category = ?")
            values.append(category)
        where = " AND ".join(clauses)
        with database(self.database_path) as connection:
            rows = connection.execute(
                f"""SELECT p.id, p.slug, p.name, p.description, p.category, p.license, p.updated_at, d.id AS publisher_id, d.display_name AS developer
                    FROM plugins p JOIN developers d ON d.id = p.owner_id WHERE {where} ORDER BY p.name""",
                values,
            ).fetchall()
            items: List[Dict[str, Any]] = []
            for row in rows:
                latest = self._latest_published_version(connection, row["id"], platform, ide_version)
                if latest is None:
                    continue
                item = dict(row)
                item["latest_version"] = latest
                item["download_count"] = self._download_count(connection, row["id"])
                items.append(item)
        total = len(items)
        start = (page - 1) * page_size
        return {"items": items[start:start + page_size], "page": page, "page_size": page_size, "total": total}

    def _latest_published_version(self, connection: Any, plugin_id: str, platform: Optional[str] = None, ide_version: Optional[str] = None, channel: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Newest published version, optionally restricted to an IDE version, platform and channel."""
        rows = connection.execute(
            "SELECT id, version, channel, min_ide_version, max_ide_version, platforms_json, changelog, permissions_json, published_at, sha256, size_bytes, created_at FROM plugin_versions WHERE plugin_id = ? AND status = 'published'",
            (plugin_id,),
        ).fetchall()
        candidates = []
        for row in rows:
            if channel and row["channel"] != channel:
                continue
            platforms = json.loads(row["platforms_json"] or "[]")
            if platform and platforms and platform not in platforms:
                continue
            if ide_version and row["min_ide_version"] and self._compare_versions(ide_version, row["min_ide_version"]) < 0:
                continue
            if ide_version and row["max_ide_version"] and self._compare_versions(ide_version, row["max_ide_version"]) > 0:
                continue
            candidates.append(row)
        if not candidates:
            return None
        best = candidates[0]
        for row in candidates[1:]:
            if self._compare_versions(row["version"], best["version"]) > 0:
                best = row
        return self._version_dict(best)

    @staticmethod
    def _download_count(connection: Any, plugin_id: str) -> int:
        return connection.execute(
            "SELECT COUNT(*) FROM download_events e JOIN plugin_versions v ON e.resource_type = 'plugin_version' AND e.resource_id = v.id WHERE v.plugin_id = ?",
            (plugin_id,),
        ).fetchone()[0]

    def list_public_plugin_versions(self, plugin_ref: str, page: int = 1, page_size: int = 20) -> Dict[str, Any]:
        page = max(page, 1)
        page_size = min(max(page_size, 1), 100)
        with database(self.database_path) as connection:
            plugin = self._plugin_row(connection, plugin_ref)
            if plugin["status"] != "published":
                raise DomainError("plugin_not_found", "Plugin was not found", 404)
            rows = connection.execute(
                "SELECT id, version, channel, status, min_ide_version, max_ide_version, platforms_json, changelog, permissions_json, published_at, sha256, size_bytes, created_at FROM plugin_versions WHERE plugin_id = ? AND status = 'published'",
                (plugin["id"],),
            ).fetchall()
        ordered = sorted(rows, key=lambda row: (_release_order(row["version"]), row["created_at"] or ""), reverse=True)
        total = len(ordered)
        start = (page - 1) * page_size
        return {"items": [self._version_dict(row) for row in ordered[start:start + page_size]], "page": page, "page_size": page_size, "total": total}

    def resolve_download_version(self, plugin_ref: str, version: str = "", ide_version: str = "", platform: str = "") -> Dict[str, Any]:
        """The requested published version, or the newest stable one compatible with the IDE and platform."""
        if version:
            selected = self.get_plugin_version(plugin_ref, version)
            if ((platform and selected["platforms"] and platform not in selected["platforms"])
                    or (ide_version and selected["min_ide_version"] and self._compare_versions(ide_version, selected["min_ide_version"]) < 0)
                    or (ide_version and selected["max_ide_version"] and self._compare_versions(ide_version, selected["max_ide_version"]) > 0)):
                raise DomainError("no_compatible_version", "Requested version is not compatible with this IDE and platform", 409)
            return selected
        with database(self.database_path) as connection:
            plugin = self._plugin_row(connection, plugin_ref)
            if plugin["status"] != "published":
                raise DomainError("plugin_not_found", "Plugin was not found", 404)
            latest = self._latest_published_version(connection, plugin["id"], platform or None, ide_version or None, "stable")
        if latest is None:
            raise DomainError("no_compatible_version", "No published version is compatible with this IDE and platform", 409)
        return latest

    def get_plugin(self, plugin_ref: str, include_versions: bool = True, actor_id: Optional[str] = None) -> Dict[str, Any]:
        with database(self.database_path) as connection:
            plugin = connection.execute("SELECT id, slug, name, description, category, license, status, owner_id, created_at, updated_at FROM plugins WHERE id = ? OR slug = ?", (plugin_ref, plugin_ref)).fetchone()
            if not plugin:
                raise DomainError("plugin_not_found", "Plugin was not found", 404)
            if actor_id != plugin["owner_id"] and plugin["status"] != "published":
                raise DomainError("plugin_not_found", "Plugin was not found", 404)
            result = {key: plugin[key] for key in ("id", "slug", "name", "description", "category", "license", "status")}
            developer = connection.execute("SELECT id, display_name FROM developers WHERE id = ?", (plugin["owner_id"],)).fetchone()
            result["publisher"] = {"id": developer["id"], "name": developer["display_name"]} if developer else {"id": plugin["owner_id"], "name": ""}
            result["developer"] = developer["display_name"] if developer else ""
            result["latest_version"] = self._latest_published_version(connection, plugin["id"])
            result["permissions"] = result["latest_version"].get("permissions", []) if result["latest_version"] else []
            result["supported_os"] = result["latest_version"].get("platforms", []) if result["latest_version"] else []
            result["download_count"] = self._download_count(connection, plugin["id"])
            if include_versions:
                version_clause = "" if actor_id == plugin["owner_id"] else " AND status = 'published'"
                versions = connection.execute(f"SELECT id, version, channel, status, min_ide_version, max_ide_version, platforms_json, changelog, permissions_json, published_at, sha256, size_bytes, created_at FROM plugin_versions WHERE plugin_id = ?{version_clause} ORDER BY created_at DESC", (plugin["id"],)).fetchall()
                result["versions"] = [self._version_dict(row, public=actor_id != plugin["owner_id"]) for row in versions]
            return result

    def update_plugin(self, actor_id: str, plugin_ref: str, fields: Dict[str, Any]) -> Dict[str, Any]:
        allowed = {key: fields[key] for key in ("name", "description", "category", "license") if key in fields}
        if not allowed:
            raise DomainError("no_updates", "At least one editable field is required", 400)
        with database(self.database_path) as connection:
            plugin = self._plugin_row(connection, plugin_ref)
            self._require_owner(connection, plugin["id"], actor_id)
            assignments = ", ".join(f"{key} = ?" for key in allowed)
            connection.execute(f"UPDATE plugins SET {assignments}, updated_at = CURRENT_TIMESTAMP WHERE id = ?", list(allowed.values()) + [plugin["id"]])
        return self.get_plugin(plugin["id"], include_versions=False, actor_id=actor_id)

    def list_developer_plugins(self, actor_id: str, page: int = 1, page_size: int = 20) -> Dict[str, Any]:
        page = max(page, 1)
        page_size = min(max(page_size, 1), 100)
        with database(self.database_path) as connection:
            total = connection.execute("SELECT COUNT(*) FROM plugins WHERE owner_id = ?", (actor_id,)).fetchone()[0]
            rows = connection.execute("SELECT id, slug, name, description, category, license, status, created_at, updated_at FROM plugins WHERE owner_id = ? ORDER BY updated_at DESC LIMIT ? OFFSET ?", (actor_id, page_size, (page - 1) * page_size)).fetchall()
        return {"items": [dict(row) for row in rows], "page": page, "page_size": page_size, "total": total}

    def list_plugin_versions(self, plugin_ref: str, actor_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with database(self.database_path) as connection:
            plugin = self._plugin_row(connection, plugin_ref)
            if actor_id != plugin["owner_id"]:
                raise DomainError("forbidden", "Plugin ownership is required", 403)
            rows = connection.execute("SELECT id, version, channel, status, min_ide_version, max_ide_version, platforms_json, changelog, storage_key, sha256, size_bytes, created_at FROM plugin_versions WHERE plugin_id = ? ORDER BY created_at DESC", (plugin["id"],)).fetchall()
            return [self._version_dict(row) for row in rows]

    def get_plugin_version(self, plugin_ref: str, version: str, actor_id: Optional[str] = None) -> Dict[str, Any]:
        with database(self.database_path) as connection:
            plugin = self._plugin_row(connection, plugin_ref)
            row = connection.execute("SELECT * FROM plugin_versions WHERE plugin_id = ? AND version = ?", (plugin["id"], version)).fetchone()
            if not row:
                raise DomainError("version_not_found", "Plugin version was not found", 404)
            if actor_id is not None and actor_id != plugin["owner_id"]:
                raise DomainError("forbidden", "Plugin ownership is required", 403)
            if actor_id is None and (plugin["status"] != "published" or row["status"] != "published"):
                raise DomainError("version_not_found", "Plugin version was not found", 404)
            result = self._version_dict(row, public=actor_id is None)
            dependencies = connection.execute(
                "SELECT p.id AS plugin_id, d.version_range FROM plugin_dependencies d JOIN plugins p ON p.slug = d.dependency_plugin_slug WHERE d.plugin_version_id = ? ORDER BY p.id",
                (row["id"],),
            ).fetchall()
            result["dependencies"] = [{"pluginId": item["plugin_id"], "versionRange": item["version_range"]} for item in dependencies]
            return result

    def delete_plugin_version(self, actor_id: str, plugin_ref: str, version: str) -> None:
        with database(self.database_path) as connection:
            plugin = self._plugin_row(connection, plugin_ref)
            self._require_owner(connection, plugin["id"], actor_id)
            row = connection.execute("SELECT id, status FROM plugin_versions WHERE plugin_id = ? AND version = ?", (plugin["id"], version)).fetchone()
            if not row:
                raise DomainError("version_not_found", "Plugin version was not found", 404)
            if row["status"] == "published":
                raise DomainError("published_version_immutable", "Published versions cannot be deleted", 409)
            connection.execute("DELETE FROM plugin_versions WHERE id = ?", (row["id"],))

    def plugin_stats(self, actor_id: str, plugin_ref: str) -> Dict[str, Any]:
        with database(self.database_path) as connection:
            plugin = self._plugin_row(connection, plugin_ref)
            self._require_owner(connection, plugin["id"], actor_id)
            versions = connection.execute("SELECT COUNT(*) FROM plugin_versions WHERE plugin_id = ?", (plugin["id"],)).fetchone()[0]
            downloads = connection.execute("SELECT COUNT(*) FROM download_events e JOIN plugin_versions v ON e.resource_type = 'plugin_version' AND e.resource_id = v.id WHERE v.plugin_id = ?", (plugin["id"],)).fetchone()[0]
        return {"plugin_id": plugin["id"], "slug": plugin["slug"], "version_count": versions, "download_count": downloads}

    def plugin_categories(self) -> List[str]:
        with database(self.database_path) as connection:
            rows = connection.execute("SELECT DISTINCT category FROM plugins WHERE status = 'published' AND category <> '' ORDER BY category").fetchall()
        return [row[0] for row in rows]

    @staticmethod
    def _version_dict(row: Any, public: bool = False) -> Dict[str, Any]:
        value = dict(row)
        if "platforms_json" in value:
            value["platforms"] = json.loads(value.pop("platforms_json") or "[]")
        if "permissions_json" in value:
            value["permissions"] = json.loads(value.pop("permissions_json") or "[]")
        if public:
            for key in ("storage_key", "size_bytes"):
                value.pop(key, None)
        return value

    @staticmethod
    def _plugin_row(connection: Any, plugin_ref: str) -> Any:
        row = connection.execute("SELECT * FROM plugins WHERE id = ? OR slug = ?", (plugin_ref, plugin_ref)).fetchone()
        if not row:
            raise DomainError("plugin_not_found", "Plugin was not found", 404)
        return row

    @staticmethod
    def _require_developer(connection: Any, developer_id: str) -> None:
        if not connection.execute("SELECT 1 FROM developers WHERE id = ?", (developer_id,)).fetchone():
            raise DomainError("developer_not_found", "Developer was not found", 404)

    @staticmethod
    def _require_owner(connection: Any, plugin_id: str, actor_id: str) -> None:
        if not connection.execute("SELECT 1 FROM plugins WHERE id = ? AND owner_id = ?", (plugin_id, actor_id)).fetchone():
            raise DomainError("forbidden", "Owner permission is required", 403)

    @staticmethod
    def _compare_versions(left: str, right: str) -> int:
        left_key, right_key = _release_order(left), _release_order(right)
        return (left_key > right_key) - (left_key < right_key)


def _release_order(value: str) -> tuple:
    """Semantic version order: numeric MAJOR.MINOR.PATCH, a pre-release sorts below its release."""
    core = value.split("+", 1)[0]
    base, _, pre = core.partition("-")
    numbers = [int(piece) if piece.isdigit() else 0 for piece in base.split(".")[:3]]
    numbers += [0] * (3 - len(numbers))
    return (numbers[0], numbers[1], numbers[2], 0 if pre else 1, pre)
