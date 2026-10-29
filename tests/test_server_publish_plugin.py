from __future__ import annotations

import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from server.config import Settings
from server.distribution import PackageValidator
from server.domain import BackendService, DomainError
from server.publish_plugin import publish_package


def package(manifest: dict, extra: dict | None = None) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        for name, body in (extra or {}).items():
            archive.writestr(name, body)
    return output.getvalue()


MANIFEST = {
    "id": "slint-preview",
    "name": "Slint Preview",
    "version": "1.0.0",
    "description": "Live preview for .slint files",
    "category": "Preview",
    "license": "MIT",
    "author": "Native",
    "platforms": ["windows", "macos"],
    "minIdeVersion": "0.1.0",
    "changelog": "First release",
}


class PackageContractTests(unittest.TestCase):
    def test_manifest_rules(self) -> None:
        validator = PackageValidator()
        self.assertEqual(validator.validate(package(MANIFEST)).fields["category"], "Preview")
        for broken in ({"id": "Bad Id"}, {"version": "1.0"}, {"platforms": ["linux"]}):
            with self.assertRaises(DomainError):
                validator.validate(package({**MANIFEST, **broken}))

    def test_entries_must_stay_inside_the_archive(self) -> None:
        validator = PackageValidator()
        for name in ("../evil.txt", "/abs.txt", "dir/../../evil.txt", "C:/evil.txt"):
            with self.assertRaises(DomainError) as raised:
                validator.validate(package(MANIFEST, {name: "x"}))
            self.assertEqual(raised.exception.code, "unsafe_package_path")


class PublishToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.settings = Settings(database_path=Path(self.directory.name) / "data" / "axyne.db")

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_publishes_new_plugin_and_next_version(self) -> None:
        result = publish_package(self.settings, package(MANIFEST), "ops@example.com", "correct horse")
        self.assertEqual((result["plugin"], result["version"]), ("slint-preview", "1.0.0"))
        domain = BackendService(self.settings.database_path)
        detail = domain.get_plugin("slint-preview")
        self.assertEqual(detail["developer"], "Native")
        self.assertEqual(detail["latest_version"]["platforms"], ["windows", "macos"])
        self.assertEqual(detail["latest_version"]["min_ide_version"], "0.1.0")

        publish_package(self.settings, package({**MANIFEST, "version": "1.1.0", "description": "Updated"}), "ops@example.com", "correct horse")
        detail = domain.get_plugin("slint-preview")
        self.assertEqual(detail["latest_version"]["version"], "1.1.0")
        self.assertEqual(detail["description"], "Updated")

    def test_wrong_password_for_existing_account_is_rejected(self) -> None:
        publish_package(self.settings, package(MANIFEST), "ops@example.com", "correct horse")
        with self.assertRaises(DomainError) as raised:
            publish_package(self.settings, package({**MANIFEST, "version": "2.0.0"}), "ops@example.com", "wrong password")
        self.assertEqual(raised.exception.code, "invalid_credentials")


if __name__ == "__main__":
    unittest.main()
