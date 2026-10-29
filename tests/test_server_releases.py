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
from server.domain import BackendService, DomainError


class ReleaseContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "axyne.db"
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), create_app(Settings(database_path=self.path)))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.connection = HTTPConnection(*self.server.server_address)
        self.domain = BackendService(self.path)
        for version, platform, arch, channel, status, notes in [
            ("1.9.0", "windows", "x64", "stable", "published", "Older"),
            ("1.10.0", "windows", "x64", "stable", "published", "Release notes"),
            ("2.0.0", "windows", "arm64", "stable", "published", ""),
            ("3.0.0", "macos", "x64", "stable", "published", ""),
            ("4.0.0", "windows", "x64", "beta", "published", "Beta"),
            ("5.0.0", "windows", "x64", "stable", "draft", ""),
            ("6.0.0", "windows", "x64", "stable", "disabled", ""),
        ]:
            self.domain.publish_ide_release(version, platform, arch, channel=channel, changelog=notes)
            with database(self.path) as db:
                db.execute("UPDATE ide_releases SET status = ?, storage_key = ?, sha256 = ? WHERE version = ?",
                           (status, f"releases/{version}.artifact", f"digest-{version}", version))

    def tearDown(self) -> None:
        self.connection.close()
        self.server.shutdown()
        self.thread.join(timeout=2)
        self.server.server_close()
        self.directory.cleanup()

    def get(self, path: str) -> tuple[int, dict]:
        self.connection.request("GET", path)
        response = self.connection.getresponse()
        return response.status, json.loads(response.read())

    def test_domain_filters_before_version_selection(self) -> None:
        release = self.domain.latest_release("stable", "windows", "x64")
        self.assertEqual(release["version"], "1.10.0")
        self.assertEqual(release["storage_key"], "releases/1.10.0.artifact")
        self.assertEqual(release["sha256"], "digest-1.10.0")
        self.assertEqual(self.domain.latest_release("stable", "windows")["version"], "2.0.0")
        self.assertEqual(self.domain.latest_release()["version"], "3.0.0")
        self.assertFalse(self.domain.update_check("1.10.0", "stable", "windows", "x64")["update_available"])
        for call in [lambda: self.domain.latest_release("stable", "macos", "arm64"),
                     lambda: self.domain.update_check("0.1.0", "stable", "macos", "arm64")]:
            with self.assertRaises(DomainError) as raised:
                call()
            self.assertEqual((raised.exception.code, raised.exception.status), ("release_not_found", 404))

    def test_platform_and_architecture_match_one_artifact(self) -> None:
        with database(self.path) as db:
            release_id = db.execute("SELECT id FROM ide_releases WHERE version = ?", ("1.10.0",)).fetchone()["id"]
            db.execute(
                "INSERT INTO ide_release_artifacts(id, release_id, os, arch, storage_key, sha256, size_bytes) VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("macos-arm64", release_id, "macos", "arm64", "releases/1.10.0/macos/arm64.zip", "digest", 1),
            )
        versions = {row["version"] for row in self.domain.list_ide_releases("stable", "windows", "arm64")}
        self.assertNotIn("1.10.0", versions)
        self.assertIn("2.0.0", versions)

    def test_latest_spec_and_legacy_query_contract(self) -> None:
        for prefix in ["/api/v1", "/v1"]:
            for query in ["os=windows&arch=x64", "platform=windows&arch=x64",
                          "os=windows&platform=macos&arch=x64"]:
                with self.subTest(prefix=prefix, query=query):
                    status, body = self.get(f"{prefix}/releases/latest?{query}")
                    self.assertEqual(status, 200)
                    self.assertEqual({key: body[key] for key in ["version", "channel", "releaseNotes", "minSupportedVersion"]},
                                     {"version": "1.10.0", "channel": "stable",
                                      "releaseNotes": "Release notes", "minSupportedVersion": None})
                    self.assertIsInstance(body["publishedAt"], str)
                    self.assertTrue(body["publishedAt"])
                    self.assertEqual(body["data"]["architecture"], "x64")
                    self.assertEqual(body["data"]["platform"], "windows")
        self.assertEqual(self.get("/api/v1/releases/latest?platform=windows")[1]["data"]["version"], "2.0.0")
        self.assertEqual(self.get("/api/v1/releases/latest?os=windows&arch=x64&channel=beta")[1]["version"], "4.0.0")

    def test_update_spec_is_additive_and_uses_compatible_release(self) -> None:
        for current, available in [("1.0.0", True), ("1.10.0", False), ("9.0.0", False)]:
            status, body = self.get(f"/api/v1/update/check?version={current}&os=windows&arch=x64")
            self.assertEqual(status, 200)
            self.assertEqual({key: body[key] for key in ["updateAvailable", "latestVersion", "required", "releaseNotes"]},
                             {"updateAvailable": available, "latestVersion": "1.10.0", "required": False, "releaseNotes": "Release notes"})
            self.assertEqual(body["data"]["update_available"], available)
            self.assertEqual(body["data"]["current_version"], current)
            self.assertEqual(body["data"]["latest"]["architecture"], "x64")
        status, body = self.get("/v1/update/check?current_version=1.0.0&platform=windows&arch=arm64")
        self.assertEqual(status, 200)
        self.assertIsNone(body["releaseNotes"])
        self.assertEqual(body["latestVersion"], "2.0.0")
        self.assertEqual(self.get("/api/v1/update/check?os=windows&arch=x64")[0], 400)

    def test_no_compatible_release_returns_404(self) -> None:
        for query in ["os=macos&arch=arm64", "os=linux&arch=x64", "platform=windows&arch=s390x",
                      "os=macos&arch=x64&channel=beta"]:
            for endpoint in ["releases/latest?", "update/check?version=1.0.0&"]:
                with self.subTest(query=query, endpoint=endpoint):
                    status, body = self.get(f"/api/v1/{endpoint}{query}")
                    self.assertEqual(status, 404)
                    self.assertEqual(body["error"]["code"], "release_not_found")

    def test_release_list_paginates_spec_items_and_preserves_legacy_data(self) -> None:
        status, body = self.get("/api/v1/releases?channel=stable&platform=windows&page=2&limit=1")
        self.assertEqual(status, 200)
        self.assertEqual(body["page"], 2)
        self.assertEqual(body["total"], 3)
        self.assertEqual(len(body["items"]), 1)
        item = body["items"][0]
        source = next(row for row in body["data"] if row["version"] == item["version"])
        self.assertEqual(item, {"version": source["version"], "channel": "stable", "publishedAt": source["published_at"]})
        self.assertIsInstance(item["publishedAt"], str)
        self.assertEqual({row["version"] for row in body["data"]}, {"1.9.0", "1.10.0", "2.0.0"})
        self.assertEqual(self.get("/api/v1/releases?page=99&limit=1")[1]["items"], [])
        empty = self.get("/api/v1/releases?platform=linux")[1]
        self.assertEqual((empty["items"], empty["data"], empty["total"]), ([], [], 0))
        self.assertEqual(self.get("/api/v1/releases?page=bad")[0], 400)
        self.assertEqual(self.get("/api/v1/releases?limit=0")[0], 400)


if __name__ == "__main__":
    unittest.main()
