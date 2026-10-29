from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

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
                connection.request("POST", "/api/v1/admin/releases", json.dumps({"version": "2.0.0", "platform": "linux", "architecture": "x64", "changelog": "release", "minSupportedVersion": "1.0.0"}), headers)
                self.assertEqual(connection.getresponse().status, 201)
                connection.request("POST", "/api/v1/admin/releases/2.0.0/artifacts/upload-url", headers=headers)
                self.assertEqual(connection.getresponse().status, 200)
                connection.request("POST", "/api/v1/admin/releases/2.0.0/artifacts", json.dumps({"content_base64": "YmluYXJ5"}), headers)
                self.assertEqual(connection.getresponse().status, 201)
                for os_name, arch, payload in [("windows", "x64", b"windows artifact"), ("macos", "arm64", b"macos artifact")]:
                    request_body = json.dumps({"os": os_name, "arch": arch, "fileName": "axyne.zip", "size": len(payload), "contentType": "application/zip"})
                    connection.request("POST", "/api/v1/admin/releases/2.0.0/artifacts/upload-url", request_body, headers)
                    upload_response = connection.getresponse()
                    upload_contract = json.loads(upload_response.read())
                    self.assertEqual(upload_response.status, 200)
                    self.assertEqual(set(upload_contract) - {"data"}, {"uploadUrl", "objectKey", "expiresAt"})
                    upload_url = urlsplit(upload_contract["uploadUrl"])
                    connection.request("PUT", upload_url.path + "?" + upload_url.query, payload, {"Content-Type": "application/zip"})
                    self.assertEqual(connection.getresponse().status, 201)
                connection.request("POST", "/api/v1/admin/releases/2.0.0/publish", headers=headers)
                publish_response = json.loads(connection.getresponse().read())
                self.assertEqual(publish_response["status"], "published")
                self.assertIsInstance(publish_response["publishedAt"], str)
                connection.request("GET", "/api/v1/releases/latest?platform=linux")
                self.assertEqual(connection.getresponse().status, 200)
                connection.request("GET", "/api/v1/releases/2.0.0/download")
                legacy_download = json.loads(connection.getresponse().read())
                self.assertEqual(legacy_download["data"]["content_base64"], "YmluYXJ5")
                for os_name, arch, payload in [("windows", "x64", b"windows artifact"), ("macos", "arm64", b"macos artifact")]:
                    connection.request("GET", f"/api/v1/releases/2.0.0/download?os={os_name}&arch={arch}")
                    download_response = json.loads(connection.getresponse().read())
                    self.assertEqual({key for key in download_response if key != "data"}, {"downloadUrl", "expiresAt", "sha256", "size"})
                    self.assertEqual(download_response["size"], len(payload))
                    download_url = urlsplit(download_response["downloadUrl"])
                    connection.request("GET", download_url.path + "?" + download_url.query)
                    raw_download = connection.getresponse()
                    self.assertEqual(raw_download.status, 200)
                    self.assertEqual(raw_download.read(), payload)
                connection.request("GET", "/api/v1/releases/2.0.0")
                detail = json.loads(connection.getresponse().read())
                self.assertEqual({(item["os"], item["arch"]) for item in detail["artifacts"]}, {("linux", "x64"), ("windows", "x64"), ("macos", "arm64")})
                self.assertEqual(detail["minSupportedVersion"] if "minSupportedVersion" in detail else detail["data"]["min_supported_version"], "1.0.0")

                release_request = {"version": "3.0.0", "channel": "beta", "releaseNotes": "Documented release notes", "minSupportedVersion": None}
                connection.request("POST", "/api/v1/admin/releases", json.dumps(release_request), headers)
                create_response = connection.getresponse()
                created = json.loads(create_response.read())
                self.assertEqual(create_response.status, 201)
                self.assertEqual({key for key in created if key != "data"}, {"releaseId", "status"})
                self.assertEqual(created["status"], "draft")

                connection.request("POST", "/api/v1/admin/releases", json.dumps(release_request), headers)
                duplicate_response = connection.getresponse()
                self.assertEqual(duplicate_response.status, 409)
                self.assertEqual(json.loads(duplicate_response.read()), {"message": "이미 등록된 IDE 버전이에요."})

                payload = b"documented release artifact"
                upload_body = json.dumps({"os": "windows", "arch": "x64", "fileName": "axyne.zip", "size": len(payload), "contentType": "application/zip"})
                connection.request("POST", "/api/v1/admin/releases/3.0.0/artifacts/upload-url", upload_body, headers)
                upload_contract = json.loads(connection.getresponse().read())
                upload_url = urlsplit(upload_contract["uploadUrl"])
                connection.request("PUT", upload_url.path + "?" + upload_url.query, payload, {"Content-Type": "application/zip"})
                self.assertEqual(connection.getresponse().status, 201)
                connection.request("POST", "/api/v1/admin/releases/3.0.0/publish", headers=headers)
                publish_contract = json.loads(connection.getresponse().read())
                self.assertEqual(publish_contract["status"], "published")
                self.assertTrue(publish_contract["publishedAt"])
                connection.request("GET", "/api/v1/releases/3.0.0")
                release_detail = json.loads(connection.getresponse().read())
                self.assertEqual(release_detail["releaseNotes"], "Documented release notes")
                self.assertEqual(release_detail["data"]["min_supported_version"], None)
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
