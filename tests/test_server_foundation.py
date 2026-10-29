from __future__ import annotations

import json
import base64
import io
import sqlite3
import tempfile
import threading
import unittest
import zipfile
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

from server.app import create_app
from server.config import Settings
from server.db import database, initialize


class ServerFoundationTests(unittest.TestCase):
    def test_schema_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "axyne.db"
            settings = Settings(database_path=database_path)
            create_app(settings)
            create_app(settings)
            with database(database_path) as connection:
                tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertIn("schema_migrations", tables)
            self.assertIn("plugin_versions", tables)

    def test_legacy_release_rows_migrate_to_artifacts_and_publish_timestamps(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "legacy.db"
            connection = sqlite3.connect(database_path)
            try:
                connection.executescript("""
                    CREATE TABLE plugin_versions (
                        id TEXT PRIMARY KEY, plugin_id TEXT NOT NULL, version TEXT NOT NULL,
                        channel TEXT NOT NULL DEFAULT 'stable', status TEXT NOT NULL DEFAULT 'draft',
                        min_ide_version TEXT, max_ide_version TEXT, platforms_json TEXT NOT NULL DEFAULT '[]',
                        changelog TEXT NOT NULL DEFAULT '', storage_key TEXT, sha256 TEXT, size_bytes INTEGER,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE TABLE ide_releases (
                        id TEXT PRIMARY KEY, version TEXT NOT NULL UNIQUE,
                        channel TEXT NOT NULL DEFAULT 'stable', status TEXT NOT NULL DEFAULT 'draft',
                        platform TEXT NOT NULL, architecture TEXT NOT NULL, storage_key TEXT,
                        sha256 TEXT, size_bytes INTEGER, changelog TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    INSERT INTO plugin_versions(id, plugin_id, version, status, created_at)
                    VALUES ('plugin-version', 'plugin', '1.0.0', 'published', '2025-01-02 03:04:05');
                    INSERT INTO ide_releases(id, version, status, platform, architecture, storage_key, sha256, size_bytes, created_at)
                    VALUES ('release', '1.0.0', 'published', 'windows', 'x64', 'releases/1.0.0.artifact', 'digest', 7, '2025-01-02 03:04:05');
                """)
            finally:
                connection.close()

            initialize(database_path)
            with database(database_path) as migrated:
                plugin = migrated.execute("SELECT permissions_json, published_at FROM plugin_versions WHERE id = 'plugin-version'").fetchone()
                artifact = migrated.execute("SELECT os, arch, storage_key, sha256, size_bytes FROM ide_release_artifacts WHERE release_id = 'release'").fetchone()
                versions = {row[0] for row in migrated.execute("SELECT version FROM schema_migrations")}
            self.assertEqual(plugin["permissions_json"], "[]")
            self.assertEqual(plugin["published_at"], "2025-01-02 03:04:05")
            self.assertEqual(dict(artifact), {"os": "windows", "arch": "x64", "storage_key": "releases/1.0.0.artifact", "sha256": "digest", "size_bytes": 7})
            self.assertEqual(versions, {1, 2})

    def test_health_and_ready_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            settings = Settings(database_path=Path(directory) / "axyne.db")
            server = ThreadingHTTPServer(("127.0.0.1", 0), create_app(settings))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                connection = HTTPConnection(*server.server_address)
                connection.request("GET", "/healthz")
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(json.loads(response.read())["status"], "ok")
                connection.request("GET", "/readyz")
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(json.loads(response.read())["status"], "ready")
                self.assertTrue(response.getheader("X-Request-ID"))
            finally:
                server.shutdown()
                thread.join(timeout=2)
                server.server_close()

    def test_unknown_route_uses_structured_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            settings = Settings(database_path=Path(directory) / "axyne.db")
            server = ThreadingHTTPServer(("127.0.0.1", 0), create_app(settings))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                connection = HTTPConnection(*server.server_address)
                connection.request("GET", "/missing")
                response = connection.getresponse()
                self.assertEqual(response.status, 404)
                self.assertEqual(json.loads(response.read())["error"]["code"], "not_found")
            finally:
                server.shutdown()
                thread.join(timeout=2)
                server.server_close()

    def test_auth_refresh_returns_rotated_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            settings = Settings(database_path=Path(directory) / "axyne.db")
            server = ThreadingHTTPServer(("127.0.0.1", 0), create_app(settings))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                connection = HTTPConnection(*server.server_address)
                headers = {"Content-Type": "application/json"}
                connection.request(
                    "POST", "/api/v1/auth/register",
                    json.dumps({"email": "refresh@example.com", "display_name": "Refresh", "password": "correct horse"}),
                    headers,
                )
                self.assertEqual(connection.getresponse().status, 201)
                connection.request(
                    "POST", "/api/v1/auth/login",
                    json.dumps({"email": "refresh@example.com", "password": "correct horse"}),
                    headers,
                )
                login_response = connection.getresponse()
                self.assertEqual(login_response.status, 200)
                original_refresh = json.loads(login_response.read())["data"]["refresh_token"]

                connection.request("POST", "/api/v1/auth/refresh", json.dumps({"refreshToken": original_refresh}), headers)
                refreshed_response = connection.getresponse()
                self.assertEqual(refreshed_response.status, 200)
                refreshed = json.loads(refreshed_response.read())
                self.assertTrue(refreshed["accessToken"])
                self.assertTrue(refreshed["refreshToken"])
                self.assertEqual(refreshed["expiresIn"], 3600)
                self.assertNotEqual(refreshed["refreshToken"], original_refresh)
                self.assertIn("data", refreshed)

                connection.request("POST", "/api/v1/auth/refresh", json.dumps({"refreshToken": original_refresh}), headers)
                invalid_response = connection.getresponse()
                self.assertEqual(invalid_response.status, 401)
                self.assertEqual(json.loads(invalid_response.read()), {"message": "유효하지 않은 리프레시 토큰이에요."})
                connection.request("POST", "/api/v1/auth/refresh", json.dumps({"refreshToken": refreshed["refreshToken"]}), headers)
                self.assertEqual(connection.getresponse().status, 200)
                connection.close()
            finally:
                server.shutdown()
                thread.join(timeout=2)
                server.server_close()

    def test_domain_http_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            settings = Settings(database_path=Path(directory) / "axyne.db")
            server = ThreadingHTTPServer(("127.0.0.1", 0), create_app(settings))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                connection = HTTPConnection(*server.server_address)
                connection.request("POST", "/v1/auth/register", json.dumps({"email": "api@example.com", "display_name": "API", "password": "correct horse"}), {"Content-Type": "application/json"})
                response = connection.getresponse()
                self.assertEqual(response.status, 201)
                connection.request("POST", "/v1/auth/login", json.dumps({"email": "api@example.com", "password": "correct horse"}), {"Content-Type": "application/json"})
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                token = json.loads(response.read())["data"]["token"]
                headers = {"Content-Type": "application/json", "Authorization": f"Bearer {token}"}
                connection.request("POST", "/v1/plugins", json.dumps({"slug": "api-plugin", "name": "API Plugin", "category": "tools"}), headers)
                response = connection.getresponse()
                self.assertEqual(response.status, 201)
                connection.request("GET", "/v1/plugins/search?q=api")
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(json.loads(response.read())["data"]["total"], 0)

                archive = io.BytesIO()
                with zipfile.ZipFile(archive, "w") as package:
                    package.writestr("manifest.json", json.dumps({"id": "api-plugin", "version": "1.0.0", "name": "API Plugin"}))
                connection.request("POST", "/v1/plugins/versions", json.dumps({"plugin_slug": "api-plugin", "version": "1.0.0", "platforms": ["linux-x64"]}), headers)
                response = connection.getresponse()
                version = json.loads(response.read())["data"]
                connection.request("POST", "/v1/plugins/upload", json.dumps({"plugin_slug": "api-plugin", "version": "1.0.0", "content_base64": base64.b64encode(archive.getvalue()).decode("ascii")}), headers)
                response = connection.getresponse()
                uploaded = json.loads(response.read())["data"]
                connection.request("POST", "/v1/plugins/publish", json.dumps({"version_id": uploaded["version_id"]}), headers)
                self.assertEqual(connection.getresponse().status, 200)
                connection.request("GET", "/api/v1/plugins/api-plugin?include=versions")
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(json.loads(response.read())["data"]["slug"], "api-plugin")
                connection.request("GET", "/api/v1/plugin-categories")
                response = connection.getresponse()
                self.assertIn("tools", json.loads(response.read())["data"])
                connection.request("GET", "/api/v1/developer/plugins", headers=headers)
                response = connection.getresponse()
                self.assertEqual(json.loads(response.read())["data"]["total"], 1)
                connection.request("PATCH", "/api/v1/developer/plugins/api-plugin", json.dumps({"description": "Updated"}), headers)
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(json.loads(response.read())["data"]["description"], "Updated")
                connection.request("GET", "/api/v1/developer/plugins/api-plugin/versions/1.0.0?detail=true", headers=headers)
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                connection.request("GET", "/api/v1/plugins/api-plugin/versions/1.0.0?detail=true")
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                connection.request("GET", "/api/v1/developer/plugins/api-plugin/stats", headers=headers)
                response = connection.getresponse()
                self.assertEqual(json.loads(response.read())["data"]["version_count"], 1)
                connection.request("GET", "/v1/plugins/compatible?ide_version=1.0.0&platform=linux-x64")
                response = connection.getresponse()
                self.assertEqual(json.loads(response.read())["data"][0]["slug"], "api-plugin")
                connection.request("GET", f"/v1/download-tokens?version_id={version['id']}")
                response = connection.getresponse()
                token = json.loads(response.read())["data"]["token"]
                connection.request("GET", f"/v1/download?token={token}")
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
            finally:
                server.shutdown()
                thread.join(timeout=2)
                server.server_close()


if __name__ == "__main__":
    unittest.main()
