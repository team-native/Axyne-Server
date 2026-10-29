from __future__ import annotations

import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from server.db import initialize
from server.distribution import DistributionService
from server.domain import BackendService, DomainError
from server.storage import LocalArtifactStorage


def package(slug: str, version: str) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"id": slug, "version": version, "name": slug.title()}))
    return output.getvalue()


class MarketplaceApiTests(unittest.TestCase):
    """IDE-facing marketplace queries: listing, public versions and download resolution."""

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        root = Path(self.directory.name)
        self.database_path = root / "axyne.db"
        initialize(self.database_path)
        self.domain = BackendService(self.database_path)
        self.distribution = DistributionService(self.database_path, LocalArtifactStorage(root / "artifacts"), b"test-secret")
        self.developer = self.domain.register_developer("dev@example.com", "Native", "correct horse")
        self.domain.create_plugin(self.developer["id"], "preview", "Preview", "UI preview", "Preview", "MIT")
        self.publish("preview", "1.0.0", platforms=["windows", "macos"])
        self.publish("preview", "1.2.0", platforms=["macos"], min_ide="0.2.0")

    def tearDown(self) -> None:
        self.directory.cleanup()

    def publish(self, slug: str, version: str, platforms=None, min_ide=None) -> None:
        self.domain.add_plugin_version(self.developer["id"], slug, version, platforms=platforms or [], min_ide_version=min_ide)
        uploaded = self.distribution.upload_plugin_package(self.developer["id"], slug, version, package(slug, version))
        self.domain.publish_plugin_version(self.developer["id"], uploaded["version_id"])

    def test_listing_reports_latest_compatible_version_and_developer(self) -> None:
        listing = self.domain.list_plugins()
        self.assertEqual(listing["total"], 1)
        item = listing["items"][0]
        self.assertEqual(item["developer"], "Native")
        self.assertEqual(item["latest_version"]["version"], "1.2.0")
        windows = self.domain.list_plugins(platform="windows", ide_version="0.1.0")
        self.assertEqual(windows["items"][0]["latest_version"]["version"], "1.0.0")
        self.assertEqual(self.domain.list_plugins(platform="linux", ide_version="0.1.0")["total"], 0)
        self.assertEqual(self.domain.list_plugins(platform="macos", ide_version="0.1.0")["items"][0]["latest_version"]["version"], "1.0.0")

    def test_public_versions_are_newest_first_and_published_only(self) -> None:
        self.domain.add_plugin_version(self.developer["id"], "preview", "2.0.0")
        versions = self.domain.list_public_plugin_versions("preview")
        self.assertEqual([item["version"] for item in versions["items"]], ["1.2.0", "1.0.0"])
        self.assertEqual(self.domain.list_public_plugin_versions("preview", page=2, page_size=1)["items"][0]["version"], "1.0.0")

    def test_download_without_version_picks_newest_compatible(self) -> None:
        self.assertEqual(self.domain.resolve_download_version("preview", ide_version="0.3.0", platform="macos")["version"], "1.2.0")
        self.assertEqual(self.domain.resolve_download_version("preview", ide_version="0.1.0", platform="windows")["version"], "1.0.0")
        self.assertEqual(self.domain.resolve_download_version("preview", "1.0.0")["version"], "1.0.0")
        with self.assertRaises(DomainError) as raised:
            self.domain.resolve_download_version("preview", ide_version="0.1.0", platform="linux")
        self.assertEqual(raised.exception.code, "no_compatible_version")

    def test_detail_includes_latest_version(self) -> None:
        detail = self.domain.get_plugin("preview")
        self.assertEqual(detail["latest_version"]["version"], "1.2.0")
        self.assertEqual(detail["developer"], "Native")


if __name__ == "__main__":
    unittest.main()
