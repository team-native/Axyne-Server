from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from server.db import database, initialize
from server.domain import BackendService, DomainError


class ServerDomainTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "axyne.db"
        initialize(self.path)
        self.service = BackendService(self.path)
        self.developer = self.service.register_developer("dev@example.com", "Developer", "correct horse")

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_login_and_authentication(self) -> None:
        session = self.service.login("dev@example.com", "correct horse")
        self.assertEqual(self.service.authenticate(session.token), self.developer["id"])
        self.assertEqual(session.role, "developer")
        refreshed = self.service.refresh(session.refresh_token or "")
        self.assertEqual(self.service.authenticate(refreshed.token), self.developer["id"])
        with self.assertRaises(DomainError):
            self.service.refresh(session.refresh_token or "")
        self.service.revoke_session(session.token)
        with self.assertRaises(DomainError):
            self.service.authenticate(session.token)
        with self.assertRaises(DomainError) as error:
            self.service.login("dev@example.com", "wrong password")
        self.assertEqual(error.exception.code, "invalid_credentials")

    def test_suspended_developer_cannot_refresh(self) -> None:
        session = self.service.login("dev@example.com", "correct horse")
        with database(self.path) as connection:
            connection.execute("UPDATE developers SET status = 'suspended' WHERE id = ?", (self.developer["id"],))
        with self.assertRaises(DomainError) as error:
            self.service.refresh(session.refresh_token or "")
        self.assertEqual(error.exception.status, 403)

    def test_plugin_version_and_compatibility(self) -> None:
        plugin = self.service.create_plugin(self.developer["id"], "hello", "Hello")
        updated = self.service.update_plugin(self.developer["id"], "hello", {"description": "Draft description"})
        self.assertEqual(updated["description"], "Draft description")
        version = self.service.add_plugin_version(
            self.developer["id"], "hello", "1.2.0", min_ide_version="1.0.0", max_ide_version="2.0.0", platforms=["macos-arm64"]
        )
        self.service.publish_plugin_version(self.developer["id"], version["id"])
        compatible = self.service.compatible_plugins("1.5.0", "macos-arm64")
        self.assertEqual(compatible[0]["slug"], plugin["slug"])
        self.assertEqual(self.service.compatible_plugins("3.0.0", "macos-arm64"), [])

    def test_owner_is_required_to_publish(self) -> None:
        other = self.service.register_developer("other@example.com", "Other", "correct horse")
        self.service.create_plugin(self.developer["id"], "owned", "Owned")
        version = self.service.add_plugin_version(self.developer["id"], "owned", "1.0.0")
        with self.assertRaises(DomainError) as error:
            self.service.publish_plugin_version(other["id"], version["id"])
        self.assertEqual(error.exception.code, "forbidden")


if __name__ == "__main__":
    unittest.main()
