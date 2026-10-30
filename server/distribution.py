"""Package validation, download authorization, search, and operations."""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import re
import secrets
import threading
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .db import database
from .domain import BackendService, DomainError
from .storage import LocalArtifactStorage, StoredArtifact


PLUGIN_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9.-]{1,63}$")
VERSION_PATTERN = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")


@dataclass(frozen=True)
class PackageManifest:
    plugin_id: str
    version: str
    name: str
    fields: Dict[str, Any] = field(default_factory=dict)


class PackageValidator:
    """Checks the plugin package contract shared with the IDE plugin loader.

    A package is a zip archive with ``manifest.json`` at its root. ``id`` is a
    lower-case slug, ``version`` is MAJOR.MINOR.PATCH (optionally with a
    pre-release/build suffix), and every entry must stay inside the archive
    root because the IDE extracts it into its plugins directory.
    """

    def __init__(self, max_bytes: int = 50 * 1024 * 1024) -> None:
        self.max_bytes = max_bytes
        self.max_entries = 1000
        self.max_entry_uncompressed_bytes = 100 * 1024 * 1024
        self.max_total_uncompressed_bytes = 512 * 1024 * 1024

    def validate(self, content: bytes) -> PackageManifest:
        if len(content) > self.max_bytes:
            raise DomainError("package_too_large", "Package exceeds the size limit", 413)
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                entries = archive.infolist()
                if len(entries) > self.max_entries:
                    raise DomainError("package_entry_limit", "Package contains too many entries", 413)
                if any(info.file_size < 0 or info.file_size > self.max_entry_uncompressed_bytes for info in entries):
                    raise DomainError("package_entry_too_large", "Package entry exceeds the uncompressed size limit", 413)
                if sum(info.file_size for info in entries) > self.max_total_uncompressed_bytes:
                    raise DomainError("package_expanded_too_large", "Package exceeds the total uncompressed size limit", 413)
                names = [info.filename for info in entries]
                if len(set(names)) != len(names):
                    raise DomainError("duplicate_package_entry", "Package contains duplicate entries")
                for info in archive.infolist():
                    name = info.filename
                    parts = name.replace("\\", "/").split("/")
                    if name.startswith(("/", "\\")) or any(":" in part for part in parts) or ".." in parts:
                        raise DomainError("unsafe_package_path", f"Package entry escapes the archive root: {name}")
                    if (info.external_attr >> 16) & 0o170000 == 0o120000:
                        raise DomainError("unsafe_package_path", f"Package must not contain symbolic links: {name}")
                if "manifest.json" not in names:
                    raise DomainError("manifest_missing", "Package must contain manifest.json")
                manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        except zipfile.BadZipFile as exc:
            raise DomainError("invalid_package", "Package must be a valid zip archive") from exc
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise DomainError("invalid_manifest", "manifest.json must contain valid JSON") from exc
        if not isinstance(manifest, dict) or not all(isinstance(manifest.get(key), str) and manifest[key] for key in ("id", "version", "name")):
            raise DomainError("invalid_manifest", "manifest.json requires id, version, and name")
        if not PLUGIN_ID_PATTERN.match(manifest["id"]):
            raise DomainError("invalid_manifest", "manifest id must be a lower-case slug (a-z, 0-9, '.', '-')")
        if not VERSION_PATTERN.match(manifest["version"]):
            raise DomainError("invalid_manifest", "manifest version must be MAJOR.MINOR.PATCH")
        platforms = manifest.get("platforms", [])
        if not isinstance(platforms, list) or not all(item in ("windows", "macos") for item in platforms):
            raise DomainError("invalid_manifest", "manifest platforms must list windows and/or macos")
        permissions = manifest.get("permissions")
        if permissions is not None and (not isinstance(permissions, list) or not all(isinstance(item, str) for item in permissions)):
            raise DomainError("invalid_manifest", "manifest permissions must be a list of strings")
        return PackageManifest(manifest["id"], manifest["version"], manifest["name"], manifest)


class DistributionService:
    def __init__(self, database_path: Path, storage: LocalArtifactStorage, secret: bytes = b"development-only-change-me") -> None:
        self.database_path = database_path
        self.storage = storage
        self.secret = secret
        self.validator = PackageValidator()
        self.domain = BackendService(database_path)

    def upload_plugin_package(self, actor_id: str, plugin_slug: str, version: str, content: bytes) -> Dict[str, Any]:
        manifest = self.validator.validate(content)
        if manifest.version != version:
            raise DomainError("version_mismatch", "Manifest version does not match upload version")
        if manifest.plugin_id != plugin_slug:
            raise DomainError("plugin_mismatch", "Manifest id does not match the plugin slug")
        with database(self.database_path) as connection:
            plugin = connection.execute("SELECT id FROM plugins WHERE slug = ?", (plugin_slug,)).fetchone()
            if not plugin:
                raise DomainError("plugin_not_found", "Plugin was not found", 404)
            self.domain._require_owner(connection, plugin["id"], actor_id)
            row = connection.execute(
                "SELECT id FROM plugin_versions WHERE plugin_id = ? AND version = ?",
                (plugin["id"], version),
            ).fetchone()
            if not row:
                raise DomainError("version_not_found", "Plugin version must be registered before upload", 404)
            key = f"plugins/{plugin_slug}/{version}.zip"
            stored = self.storage.put(key, content)
            permissions = manifest.fields.get("permissions", [])
            connection.execute(
                "UPDATE plugin_versions SET storage_key = ?, sha256 = ?, size_bytes = ?, permissions_json = ?, status = 'pending' WHERE id = ?",
                (stored.key, stored.sha256, stored.size_bytes, json.dumps(permissions), row["id"]),
            )
        return {"version_id": row["id"], "storage_key": stored.key, "sha256": stored.sha256, "size_bytes": stored.size_bytes, "status": "pending"}

    def issue_upload_token(self, kind: str, actor_id: str, resource: str, version: str, ttl_seconds: int = 300) -> str:
        payload = {"kind": kind, "actor_id": actor_id, "resource": resource, "version": version, "exp": int(time.time()) + ttl_seconds, "nonce": secrets.token_urlsafe(12)}
        encoded = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")
        signature = hmac.new(self.secret, encoded.encode(), hashlib.sha256).hexdigest()
        return f"{encoded}.{signature}"

    def validate_upload_token(self, token: str, kind: str, actor_id: str, resource: str, version: str) -> None:
        payload = self.decode_upload_token(token)
        if payload.get("kind") != kind or payload.get("actor_id") != actor_id or payload.get("resource") != resource or payload.get("version") != version:
            raise DomainError("invalid_upload_token", "Upload token scope does not match", 403)

    def decode_upload_token(self, token: str) -> Dict[str, Any]:
        try:
            encoded, signature = token.split(".", 1)
            expected = hmac.new(self.secret, encoded.encode(), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(signature, expected):
                raise DomainError("invalid_upload_token", "Upload token is invalid", 401)
            padded = encoded + "=" * (-len(encoded) % 4)
            payload = json.loads(base64.urlsafe_b64decode(padded).decode())
        except (ValueError, KeyError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise DomainError("invalid_upload_token", "Upload token is invalid", 401) from exc
        if int(payload.get("exp", 0)) < int(time.time()):
            raise DomainError("expired_upload_token", "Upload token has expired", 401)
        return payload

    def upload_release_artifact(self, actor_id: str, version: str, content: bytes, *, os_name: Optional[str] = None, arch: Optional[str] = None, file_name: str = "", content_type: str = "application/octet-stream") -> Dict[str, Any]:
        self.domain.require_role(actor_id, "admin")
        if os_name and arch:
            max_bytes = self.max_artifact_bytes
        else:
            max_bytes = self.validator.max_bytes
        if len(content) > max_bytes:
            raise DomainError("artifact_too_large", "Release artifact exceeds the size limit", 413)
        with database(self.database_path) as connection:
            row = connection.execute("SELECT id, status FROM ide_releases WHERE version = ?", (version,)).fetchone()
            if not row:
                raise DomainError("release_not_found", "Release was not found", 404)
            if row["status"] != "draft":
                raise DomainError("release_immutable", "Only draft releases accept artifacts", 409)
        if os_name and arch:
            key = f"releases/{version}/{os_name}/{arch}/{file_name or 'artifact'}"
            stored = self.storage.put(key, content)
            with database(self.database_path) as connection:
                connection.execute(
                    "INSERT INTO ide_release_artifacts(id, release_id, os, arch, storage_key, sha256, size_bytes, file_name, content_type) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(release_id, os, arch) DO UPDATE SET storage_key = excluded.storage_key, sha256 = excluded.sha256, size_bytes = excluded.size_bytes, file_name = excluded.file_name, content_type = excluded.content_type, created_at = CURRENT_TIMESTAMP",
                    (str(uuid.uuid4()), row["id"], os_name, arch, stored.key, stored.sha256, stored.size_bytes, file_name, content_type),
                )
            return {"version": version, "os": os_name, "arch": arch, "storage_key": stored.key, "sha256": stored.sha256, "size_bytes": stored.size_bytes}
        stored = self.storage.put(f"releases/{version}.artifact", content)
        with database(self.database_path) as connection:
            connection.execute("UPDATE ide_releases SET storage_key = ?, sha256 = ?, size_bytes = ? WHERE version = ?", (stored.key, stored.sha256, stored.size_bytes, version))
        return {"version": version, "storage_key": stored.key, "sha256": stored.sha256, "size_bytes": stored.size_bytes}

    @property
    def max_artifact_bytes(self) -> int:
        return int(getattr(self, "artifact_max_bytes", 1024 * 1024 * 1024))

    def issue_release_upload(self, actor_id: str, version: str, os_name: str, arch: str, file_name: str, size: int, content_type: str, ttl_seconds: int = 300) -> Dict[str, str]:
        self.domain.require_role(actor_id, "admin")
        if type(size) is not int or size < 0 or size > self.max_artifact_bytes:
            raise DomainError("invalid_artifact_size", "Artifact size is outside the allowed range", 413)
        safe_segment = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
        if (not isinstance(version, str) or not version or version in {".", ".."}
                or "/" in version or "\\" in version or any(ord(char) < 32 for char in version)):
            raise DomainError("invalid_release_version", "Release version must be a safe path segment", 400)
        if (not isinstance(os_name, str) or not isinstance(arch, str)
                or not safe_segment.fullmatch(os_name) or not safe_segment.fullmatch(arch)):
            raise DomainError("invalid_artifact_platform", "os and arch must be safe path segments", 400)
        if (not isinstance(file_name, str) or not file_name or len(file_name) > 255
                or "/" in file_name or "\\" in file_name or file_name in {".", ".."}
                or any(ord(char) < 32 for char in file_name)):
            raise DomainError("invalid_file_name", "fileName must be a single file name", 400)
        if not isinstance(content_type, str) or "\r" in content_type or "\n" in content_type:
            raise DomainError("invalid_content_type", "contentType must be a valid non-empty value", 400)
        content_type = content_type.split(";", 1)[0].strip().lower()
        if not content_type:
            raise DomainError("invalid_content_type", "contentType must be a valid non-empty value", 400)
        with database(self.database_path) as connection:
            row = connection.execute("SELECT status FROM ide_releases WHERE version = ?", (version,)).fetchone()
        if not row:
            raise DomainError("release_not_found", "Release was not found", 404)
        if row["status"] != "draft":
            raise DomainError("release_immutable", "Only draft releases accept artifacts", 409)
        expires = int(time.time()) + ttl_seconds
        key = f"releases/{version}/{os_name}/{arch}/{file_name}"
        payload = {"kind": "release_artifact", "actor_id": actor_id, "version": version, "os": os_name, "arch": arch,
                   "file_name": file_name, "size": size, "content_type": content_type, "key": key,
                   "exp": expires, "nonce": secrets.token_urlsafe(12)}
        encoded = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")
        signature = hmac.new(self.secret, encoded.encode(), hashlib.sha256).hexdigest()
        token = f"{encoded}.{signature}"
        expires_at = datetime.fromtimestamp(expires, timezone.utc).isoformat().replace("+00:00", "Z")
        return {"token": token, "objectKey": key, "expiresAt": expires_at}

    def upload_release_with_token(self, token: str, version: str, content: bytes, content_type: str) -> Dict[str, Any]:
        payload = self.decode_upload_token(token)
        if payload.get("kind") != "release_artifact" or payload.get("version") != version:
            raise DomainError("invalid_upload_token", "Upload token scope does not match", 403)
        normalized_content_type = content_type.split(";", 1)[0].strip().lower()
        if len(content) != payload.get("size") or normalized_content_type != payload.get("content_type"):
            raise DomainError("upload_metadata_mismatch", "Uploaded artifact does not match the signed metadata", 400)
        if len(content) > self.max_artifact_bytes:
            raise DomainError("artifact_too_large", "Release artifact exceeds the size limit", 413)
        return self.upload_release_artifact(payload["actor_id"], version, content, os_name=payload["os"], arch=payload["arch"],
                                            file_name=payload["file_name"], content_type=normalized_content_type)

    def issue_release_download(self, version: str, os_name: str, arch: str, ttl_seconds: int = 300) -> Dict[str, Any]:
        with database(self.database_path) as connection:
            row = connection.execute(
                "SELECT r.status, a.storage_key, a.sha256, a.size_bytes FROM ide_releases r JOIN ide_release_artifacts a ON a.release_id = r.id WHERE r.version = ? AND r.status = 'published' AND a.os = ? AND a.arch = ?",
                (version, os_name, arch),
            ).fetchone()
            if not row:
                legacy = connection.execute("SELECT status, storage_key, sha256, size_bytes FROM ide_releases WHERE version = ? AND platform = ? AND architecture = ?", (version, os_name, arch)).fetchone()
                row = legacy if legacy and legacy["status"] == "published" and legacy["storage_key"] else None
        if not row:
            raise DomainError("artifact_unavailable", "Published release artifact is not available for this platform", 404)
        expires = int(time.time()) + ttl_seconds
        payload = {"kind": "release_download", "version": version, "os": os_name, "arch": arch,
                   "key": row["storage_key"], "sha256": row["sha256"], "size": row["size_bytes"], "exp": expires}
        encoded = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")
        signature = hmac.new(self.secret, encoded.encode(), hashlib.sha256).hexdigest()
        token = f"{encoded}.{signature}"
        expires_at = datetime.fromtimestamp(expires, timezone.utc).isoformat().replace("+00:00", "Z")
        return {"token": token, "expiresAt": expires_at, "sha256": row["sha256"], "size": row["size_bytes"]}

    def download_release_with_token(self, token: str, version: str) -> bytes:
        payload = self.decode_upload_token(token)
        if payload.get("kind") != "release_download" or payload.get("version") != version:
            raise DomainError("invalid_download_token", "Download token scope does not match", 401)
        content = self.storage.get(payload["key"])
        if len(content) != payload.get("size") or hashlib.sha256(content).hexdigest() != payload.get("sha256"):
            raise DomainError("artifact_integrity_error", "Stored artifact does not match its signed metadata", 500)
        return content

    def download_release(self, version: str) -> Tuple[bytes, str]:
        with database(self.database_path) as connection:
            row = connection.execute("SELECT storage_key, sha256, status FROM ide_releases WHERE version = ?", (version,)).fetchone()
        if not row or row["status"] != "published" or not row["storage_key"]:
            raise DomainError("artifact_unavailable", "Published release artifact is not available", 404)
        return self.storage.get(row["storage_key"]), row["sha256"]

    def issue_download_token(self, version_id: str, ttl_seconds: int = 300) -> str:
        with database(self.database_path) as connection:
            row = connection.execute(
                "SELECT v.storage_key, v.sha256, v.status, p.status AS plugin_status FROM plugin_versions v JOIN plugins p ON p.id = v.plugin_id WHERE v.id = ?", (version_id,)
            ).fetchone()
        if not row or row["status"] != "published" or row["plugin_status"] != "published" or not row["storage_key"]:
            raise DomainError("artifact_unavailable", "Published artifact is not available", 404)
        payload = {"version_id": version_id, "key": row["storage_key"], "sha256": row["sha256"], "exp": int(time.time()) + ttl_seconds}
        encoded = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")
        signature = hmac.new(self.secret, encoded.encode(), hashlib.sha256).hexdigest()
        return f"{encoded}.{signature}"

    def download(self, token: str) -> Tuple[bytes, str]:
        try:
            encoded, signature = token.split(".", 1)
            expected = hmac.new(self.secret, encoded.encode(), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(signature, expected):
                raise DomainError("invalid_download_token", "Download token is invalid", 401)
            padded = encoded + "=" * (-len(encoded) % 4)
            payload = json.loads(base64.urlsafe_b64decode(padded).decode())
        except (ValueError, KeyError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise DomainError("invalid_download_token", "Download token is invalid", 401) from exc
        if int(payload.get("exp", 0)) < int(time.time()):
            raise DomainError("expired_download_token", "Download token has expired", 401)
        return self.storage.get(payload["key"]), payload["sha256"]

    def download_version(self, version_id: str) -> Tuple[bytes, str]:
        with database(self.database_path) as connection:
            row = connection.execute("SELECT v.storage_key, v.sha256, v.status, p.status AS plugin_status FROM plugin_versions v JOIN plugins p ON p.id = v.plugin_id WHERE v.id = ?", (version_id,)).fetchone()
        if not row or row["status"] != "published" or row["plugin_status"] != "published" or not row["storage_key"]:
            raise DomainError("artifact_unavailable", "Published artifact is not available", 404)
        return self.storage.get(row["storage_key"]), row["sha256"]

    def search_plugins(self, query: str = "", page: int = 1, page_size: int = 20) -> Dict[str, Any]:
        page = max(page, 1)
        page_size = min(max(page_size, 1), 100)
        pattern = f"%{query}%"
        with database(self.database_path) as connection:
            total = connection.execute(
                "SELECT COUNT(*) FROM plugins WHERE status = 'published' AND (name LIKE ? OR slug LIKE ? OR description LIKE ?)",
                (pattern, pattern, pattern),
            ).fetchone()[0]
            rows = connection.execute(
                """SELECT slug, name, description, category, license FROM plugins
                   WHERE status = 'published' AND (name LIKE ? OR slug LIKE ? OR description LIKE ?)
                   ORDER BY name LIMIT ? OFFSET ?""",
                (pattern, pattern, pattern, page_size, (page - 1) * page_size),
            ).fetchall()
        return {"items": [dict(row) for row in rows], "page": page, "page_size": page_size, "total": total}

    def record_download(self, resource_type: str, resource_id: str, actor_id: Optional[str] = None, request_id: Optional[str] = None) -> None:
        with database(self.database_path) as connection:
            connection.execute(
                "INSERT INTO download_events(id, resource_type, resource_id, actor_id, request_id) VALUES (?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), resource_type, resource_id, actor_id, request_id),
            )

    def open_report(self, plugin_version_id: str, reason: str, reporter_id: Optional[str] = None) -> str:
        report_id = str(uuid.uuid4())
        with database(self.database_path) as connection:
            if not connection.execute("SELECT 1 FROM plugin_versions WHERE id = ?", (plugin_version_id,)).fetchone():
                raise DomainError("version_not_found", "Plugin version was not found", 404)
            connection.execute(
                "INSERT INTO reports(id, reporter_id, plugin_version_id, reason) VALUES (?, ?, ?, ?)",
                (report_id, reporter_id, plugin_version_id, reason),
            )
        return report_id

    def block_version(self, version_id: str, actor_id: str, reason: str) -> None:
        with database(self.database_path) as connection:
            connection.execute("UPDATE plugin_versions SET status = 'blocked' WHERE id = ?", (version_id,))
            connection.execute(
                "INSERT INTO audit_logs(id, actor_id, action, resource_type, resource_id, metadata_json) VALUES (?, ?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), actor_id, "block", "plugin_version", version_id, json.dumps({"reason": reason})),
            )


class FixedWindowRateLimiter:
    def __init__(self, limit: int = 60, window_seconds: int = 60) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._windows: Dict[str, Tuple[int, int]] = {}
        self._lock = threading.Lock()
        self._operations = 0

    def allow(self, key: str) -> bool:
        allowed, _ = self.check(key)
        return allowed

    def check(self, key: str) -> Tuple[bool, int]:
        with self._lock:
            now = int(time.time())
            window = now // self.window_seconds
            self._operations += 1
            if self._operations % 512 == 0:
                self._windows = {
                    bucket: value for bucket, value in self._windows.items()
                    if value[0] == window
                }
            current_window, count = self._windows.get(key, (window, 0))
            if current_window != window:
                count = 0
            count += 1
            self._windows[key] = (window, count)
            if count <= self.limit:
                return True, 0
            retry_after = max(1, (window + 1) * self.window_seconds - now)
            return False, retry_after
