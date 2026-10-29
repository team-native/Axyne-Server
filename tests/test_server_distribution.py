from __future__ import annotations

import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from server.db import initialize
from server.distribution import DistributionService, FixedWindowRateLimiter, PackageValidator
from server.domain import BackendService, DomainError
from server.storage import LocalArtifactStorage


def package(version: str = "1.0.0") -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"id": "demo", "version": version, "name": "Demo"}))
        archive.writestr("README.md", "demo")
    return output.getvalue()


class DistributionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        root = Path(self.directory.name)
        self.database_path = root / "axyne.db"
        initialize(self.database_path)
        self.domain = BackendService(self.database_path)
        self.developer = self.domain.register_developer("dev@example.com", "Developer", "correct horse")
        self.domain.create_plugin(self.developer["id"], "demo", "Demo")
        self.domain.add_plugin_version(self.developer["id"], "demo", "1.0.0")
        self.service = DistributionService(self.database_path, LocalArtifactStorage(root / "artifacts"), b"test-secret")

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_upload_and_signed_download(self) -> None:
        payload = package()
        uploaded = self.service.upload_plugin_package(self.developer["id"], "demo", "1.0.0", payload)
        self.domain.publish_plugin_version(self.developer["id"], uploaded["version_id"])
        token = self.service.issue_download_token(uploaded["version_id"])
        content, digest = self.service.download(token)
        self.assertEqual(content, payload)
        self.assertEqual(digest, uploaded["sha256"])

    def test_package_validator_limits_entry_count_and_expansion(self) -> None:
        count_limited = PackageValidator()
        count_limited.max_entries = 1
        with self.assertRaises(DomainError) as too_many:
            count_limited.validate(package())
        self.assertEqual(too_many.exception.code, "package_entry_limit")

        expansion_limited = PackageValidator()
        expansion_limited.max_entry_uncompressed_bytes = 1
        with self.assertRaises(DomainError) as too_large:
            expansion_limited.validate(package())
        self.assertEqual(too_large.exception.code, "package_entry_too_large")

    def test_package_validator_limits_total_expansion(self) -> None:
        validator = PackageValidator()
        validator.max_entry_uncompressed_bytes = 100
        validator.max_total_uncompressed_bytes = 2
        with self.assertRaises(DomainError) as too_large:
            validator.validate(package())
        self.assertEqual(too_large.exception.code, "package_expanded_too_large")

    def test_invalid_package_and_tampered_token_are_rejected(self) -> None:
        with self.assertRaises(DomainError) as invalid:
            PackageValidator().validate(b"not zip")
        self.assertEqual(invalid.exception.code, "invalid_package")
        with self.assertRaises(DomainError) as token:
            self.service.download("bad.token")
        self.assertEqual(token.exception.code, "invalid_download_token")

    def test_rate_limiter(self) -> None:
        limiter = FixedWindowRateLimiter(limit=2, window_seconds=60)
        self.assertTrue(limiter.allow("client"))
        self.assertTrue(limiter.allow("client"))
        self.assertFalse(limiter.allow("client"))


if __name__ == "__main__":
    unittest.main()
