from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

from server.app import create_app
from server.config import Settings
from server.db import database


class AdminApiTests(unittest.TestCase):
    def test_admin_release_lifecycle_and_protection(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            settings = Settings(database_path=Path(directory) / "axyne.db")
            server = ThreadingHTTPServer(("127.0.0.1", 0), create_app(settings))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                connection = HTTPConnection(*server.server_address)
                connection.request("POST", "/api/v1/auth/register", json.dumps({"email": "admin@example.com", "display_name": "Admin", "password": "correct horse"}), {"Content-Type": "application/json"})
                self.assertEqual(connection.getresponse().status, 201)
                with database(settings.database_path) as db:
                    db.execute("UPDATE developers SET role = 'admin' WHERE email = 'admin@example.com'")
                connection.request("POST", "/api/v1/auth/login", json.dumps({"email": "admin@example.com", "password": "correct horse"}), {"Content-Type": "application/json"})
                session = json.loads(connection.getresponse().read())["data"]
                headers = {"Authorization": f"Bearer {session['access_token']}", "Content-Type": "application/json"}

                connection.request("GET", "/api/v1/admin/stats", headers=headers)
                self.assertEqual(connection.getresponse().status, 200)
                connection.request("POST", "/api/v1/admin/releases", json.dumps({"version": "2.0.0", "platform": "linux", "architecture": "x64", "changelog": "release"}), headers)
                self.assertEqual(connection.getresponse().status, 201)
                connection.request("POST", "/api/v1/admin/releases/2.0.0/artifacts/upload-url", headers=headers)
                self.assertEqual(connection.getresponse().status, 200)
                connection.request("POST", "/api/v1/admin/releases/2.0.0/artifacts", json.dumps({"content_base64": "YmluYXJ5"}), headers)
                self.assertEqual(connection.getresponse().status, 201)
                connection.request("POST", "/api/v1/admin/releases/2.0.0/publish", headers=headers)
                self.assertEqual(connection.getresponse().status, 200)
                connection.request("GET", "/api/v1/releases/latest?platform=linux")
                self.assertEqual(connection.getresponse().status, 200)
                connection.request("GET", "/api/v1/releases/2.0.0/download")
                self.assertEqual(connection.getresponse().status, 200)
                connection.request("GET", "/api/v1/update/check?version=1.0.0&platform=linux")
                self.assertTrue(json.loads(connection.getresponse().read())["data"]["update_available"])
                connection.request("GET", "/api/v1/health")
                self.assertEqual(connection.getresponse().status, 200)
            finally:
                server.shutdown()
                thread.join(timeout=2)
                server.server_close()


if __name__ == "__main__":
    unittest.main()
