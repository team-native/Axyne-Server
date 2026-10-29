from __future__ import annotations

import base64
import hashlib
import json
import threading
from datetime import datetime, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from urllib.parse import urlsplit

import test_server_marketplace as marketplace_tests
from server.app import create_app
from server.config import Settings
from server.db import database


class ContractAdapterTests(marketplace_tests.MarketplaceApiTests):
    def setUp(self) -> None:
        super().setUp()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), create_app(Settings(database_path=self.database_path, artifact_secret="test-secret")))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.connection = HTTPConnection(*self.server.server_address)

    def tearDown(self) -> None:
        self.connection.close()
        self.server.shutdown()
        self.thread.join(timeout=2)
        self.server.server_close()
        super().tearDown()

    def get(self, path, token=None):
        self.connection.request("GET", path, headers={"Authorization": f"Bearer {token}"} if token else {})
        response = self.connection.getresponse()
        return response.status, json.loads(response.read())

    def test_plugin_list_adds_spec_projection(self):
        status, body = self.get("/api/v1/plugins?q=preview&category=Preview&os=windows&ideVersion=0.1.0&page=1&limit=1")
        self.assertEqual(status, 200)
        self.assertEqual((body["page"], body["total"]), (1, 1))
        legacy = body["data"]["items"][0]
        self.assertEqual(body["items"], [{"id": legacy["id"], "name": "Preview", "summary": "UI preview", "latestVersion": "1.0.0", "publisher": {"id": legacy["publisher_id"], "name": "Native"}}])
        self.assertEqual(legacy["latest_version"]["version"], "1.0.0")
        self.assertEqual(self.get("/v1/plugins?platform=windows&ide_version=0.1.0&page_size=1")[1]["items"], body["items"])
        empty = self.get("/api/v1/plugins?os=linux")[1]
        self.assertEqual((empty["items"], empty["total"]), ([], 0))
        self.assertEqual(self.get("/api/v1/plugins?page=2&limit=1")[1]["items"], [])

    def test_plugin_and_public_version_details_match_contract(self):
        status, detail = self.get("/api/v1/plugins/preview")
        self.assertEqual(status, 200)
        self.assertEqual({key for key in detail if key != "data"},
                         {"id", "name", "description", "publisher", "latestVersion", "permissions", "supportedOs", "status"})
        self.assertEqual(detail["publisher"]["name"], "Native")
        self.assertEqual(detail["latestVersion"], "1.2.0")
        self.assertEqual(detail["supportedOs"], ["macos"])

        status, version = self.get("/api/v1/plugins/preview/versions/1.0.0")
        self.assertEqual(status, 200)
        self.assertEqual({key for key in version if key != "data"},
                         {"version", "releaseNotes", "minIdeVersion", "maxIdeVersion", "supportedOs", "dependencies", "sha256"})
        self.assertEqual(version["version"], "1.0.0")
        self.assertEqual(version["supportedOs"], ["windows", "macos"])
        self.assertTrue(version["sha256"])

    def test_me_adds_spec_fields_for_existing_roles(self):
        token = self.domain.login("dev@example.com", "correct horse").token
        for role in ["developer", "admin"]:
            with database(self.database_path) as db:
                db.execute("UPDATE developers SET role = ? WHERE id = ?", (role, self.developer["id"]))
            status, body = self.get("/api/v1/auth/me", token)
            self.assertEqual(status, 200)
            self.assertEqual({key: body[key] for key in ["id", "name", "avatarUrl", "role", "developerStatus"]},
                             {"id": self.developer["id"], "name": "Native", "avatarUrl": None, "role": role,
                              "developerStatus": "active" if role in {"developer", "admin"} else None})
            self.assertEqual(body["data"]["email"], "dev@example.com")
        self.assertEqual(self.get("/api/v1/auth/me")[0], 401)

    def test_download_adds_usable_signed_url_and_preserves_inline_bytes(self):
        status, body = self.get("/api/v1/plugins/preview/download?version=1.0.0&ideVersion=0.1.0&os=windows&arch=x64")
        self.assertEqual(status, 200)
        content = base64.b64decode(body["data"]["content_base64"])
        self.assertEqual((body["size"], body["sha256"]), (len(content), hashlib.sha256(content).hexdigest()))
        self.assertEqual(body["sha256"], body["data"]["sha256"])
        self.assertGreater(datetime.fromisoformat(body["expiresAt"].replace("Z", "+00:00")), datetime.now(timezone.utc))
        url = urlsplit(body["downloadUrl"])
        self.connection.request("GET", url.path + "?" + url.query)
        response = self.connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Content-Type"), "application/octet-stream")
        self.assertEqual(response.read(), content)
        # Existing token consumers still receive the legacy JSON representation.
        status, legacy = self.get((url.path + "?" + url.query).replace("&raw=1", ""))
        self.assertEqual(status, 200)
        self.assertEqual(base64.b64decode(legacy["data"]["content_base64"]), content)
        self.assertEqual(self.get(url.path + "?" + url.query.replace("token=", "token=bad"))[0], 401)

    def test_download_rejects_explicit_incompatible_version(self):
        for query in ["version=1.2.0&os=windows&ideVersion=0.3.0", "version=1.2.0&os=macos&ideVersion=0.1.0",
                      "os=linux&ideVersion=0.1.0"]:
            self.assertEqual(self.get("/api/v1/plugins/preview/download?" + query)[0], 409)
        self.assertEqual(self.get("/v1/plugins/preview/download?version=1.0.0")[0], 200)
