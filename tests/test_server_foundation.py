from __future__ import annotations

import json
import base64
import io
import tempfile
import threading
import unittest
import zipfile
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

from server.app import create_app
from server.config import Settings
from server.db import connect


class ServerFoundationTests(unittest.TestCase):
    def test_schema_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "axyne.db"
            settings = Settings(database_path=database_path)
            create_app(settings)
            create_app(settings)
            with connect(database_path) as connection:
                tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertIn("schema_migrations", tables)
            self.assertIn("plugin_versions", tables)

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
