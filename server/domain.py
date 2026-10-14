"""Application services for identity, catalog, versions, and releases."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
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


class DomainError(Exception):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class BackendService:
    """Transactional application services over the foundation schema."""

    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path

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
        return {"id": developer_id, "email": email.casefold(), "display_name": display_name.strip()}

    def login(self, email: str, password: str, ttl_hours: int = 24) -> Session:
        with database(self.database_path) as connection:
            row = connection.execute(
                "SELECT id, password_digest, status FROM developers WHERE email = ?", (email.casefold(),)
            ).fetchone()
            if not row or row["status"] != "active" or not _verify_password(password, row["password_digest"]):
                raise DomainError("invalid_credentials", "Email or password is incorrect", 401)
            token = secrets.token_urlsafe(32)
            expires = _now() + timedelta(hours=ttl_hours)
            connection.execute(
                "INSERT INTO sessions(id, developer_id, token_digest, expires_at) VALUES (?, ?, ?, ?)",
                (str(uuid.uuid4()), row["id"], _token_digest(token), _stamp(expires)),
            )
        return Session(row["id"], token, _stamp(expires))

    def authenticate(self, token: str) -> str:
        with database(self.database_path) as connection:
            row = connection.execute(
                "SELECT developer_id, expires_at, revoked_at FROM sessions WHERE token_digest = ?",
                (_token_digest(token),),
            ).fetchone()
        if not row or row["revoked_at"]:
            raise DomainError("invalid_session", "Session is invalid", 401)
        if datetime.fromisoformat(row["expires_at"]) <= _now():
            raise DomainError("expired_session", "Session has expired", 401)
        return row["developer_id"]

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
    ) -> Dict[str, Any]:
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
                        platforms_json, changelog
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (version_id, plugin["id"], version, channel, min_ide_version, max_ide_version, json.dumps(platforms or []), changelog),
                )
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
            connection.execute("UPDATE plugin_versions SET status = 'published' WHERE id = ?", (version_id,))
            connection.execute("UPDATE plugins SET status = 'published', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (row["id"],))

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
                "INSERT INTO ide_releases(id, version, channel, platform, architecture, changelog, status) VALUES (?, ?, ?, ?, ?, ?, 'published')",
                (release_id, version, channel, platform, architecture, changelog),
            )
        return {"id": release_id, "version": version, "channel": channel, "status": "published"}

    def list_ide_releases(self, channel: Optional[str] = None, platform: Optional[str] = None) -> List[Dict[str, Any]]:
        clauses = ["status = 'published'"]
        values: List[str] = []
        if channel:
            clauses.append("channel = ?")
            values.append(channel)
        if platform:
            clauses.append("platform = ?")
            values.append(platform)
        with database(self.database_path) as connection:
            rows = connection.execute(
                f"SELECT id, version, channel, platform, architecture, sha256, size_bytes, changelog FROM ide_releases WHERE {' AND '.join(clauses)} ORDER BY created_at DESC",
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
        def parts(value: str) -> List[int]:
            return [int(piece) if piece.isdigit() else 0 for piece in value.split(".")[:3]] + [0, 0, 0]

        return (parts(left) > parts(right)) - (parts(left) < parts(right))
