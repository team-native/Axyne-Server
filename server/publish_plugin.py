"""Operator tool: publish a local plugin package to the marketplace.

Usage (from the repository root)::

    python -m server.publish_plugin path/to/plugin.zip \
        --email ops@axyne.dev --password 'change-me-please' [--display-name Native]

The package must follow the plugin contract checked by ``PackageValidator``.
The tool reads ``manifest.json`` and, against the configured database
(``AXYNE_DATABASE`` / ``.env``):

1. registers the publishing developer when the email is new (otherwise the
   password must match);
2. creates the plugin from the manifest (``id`` becomes the slug) or updates
   its name, description, category and license when it already exists;
3. registers the version with its platforms, IDE range and changelog;
4. stores the package and publishes the version immediately.

Publishing through this tool is an operator action, so it skips the review
queue that ``/developer/plugins/{id}/versions/{version}/publish`` uses.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from .config import Settings
from .db import initialize
from .distribution import DistributionService, PackageValidator
from .domain import BackendService, DomainError
from .storage import LocalArtifactStorage


def _text(manifest: Dict[str, Any], key: str) -> str:
    value = manifest.get(key, "")
    return value if isinstance(value, str) else ""


def _optional(manifest: Dict[str, Any], key: str) -> Optional[str]:
    value = manifest.get(key)
    return value if isinstance(value, str) and value else None


def publish_package(settings: Settings, content: bytes, email: str, password: str, display_name: str = "") -> Dict[str, Any]:
    settings.ensure_directories()
    initialize(settings.database_path)
    domain = BackendService(settings.database_path)
    distribution = DistributionService(
        settings.database_path,
        LocalArtifactStorage(settings.database_path.parent / "artifacts"),
        secret=settings.artifact_secret.encode("utf-8"),
    )
    manifest = PackageValidator().validate(content).fields
    slug = manifest["id"]
    version = manifest["version"]

    try:
        developer_id = domain.login(email, password).developer_id
    except DomainError as error:
        if error.code != "invalid_credentials":
            raise
        try:
            developer_id = domain.register_developer(email, display_name or _text(manifest, "author") or email, password)["id"]
        except DomainError as registration_error:
            if registration_error.code == "email_taken":
                raise DomainError("invalid_credentials", "Email is registered with a different password", 401) from registration_error
            raise

    metadata = {
        "name": manifest["name"],
        "description": _text(manifest, "description"),
        "category": _text(manifest, "category"),
        "license": _text(manifest, "license"),
    }
    try:
        domain.create_plugin(developer_id, slug, metadata["name"], metadata["description"], metadata["category"], metadata["license"])
    except DomainError as error:
        if error.code != "slug_taken":
            raise
        domain.update_plugin(developer_id, slug, metadata)

    domain.add_plugin_version(
        developer_id,
        slug,
        version,
        channel=_text(manifest, "channel") or "stable",
        min_ide_version=_optional(manifest, "minIdeVersion"),
        max_ide_version=_optional(manifest, "maxIdeVersion"),
        platforms=list(manifest.get("platforms", [])),
        changelog=_text(manifest, "changelog"),
    )
    uploaded = distribution.upload_plugin_package(developer_id, slug, version, content)
    domain.publish_plugin_version(developer_id, uploaded["version_id"])
    return {"plugin": slug, "version": version, "sha256": uploaded["sha256"], "size_bytes": uploaded["size_bytes"]}


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Publish a plugin package (zip with manifest.json) to the Axyne marketplace.")
    parser.add_argument("package", type=Path, help="plugin package (.zip)")
    parser.add_argument("--email", required=True, help="publishing developer account")
    parser.add_argument("--password", required=True, help="account password (at least 8 characters)")
    parser.add_argument("--display-name", default="", help="display name used when the account is created")
    arguments = parser.parse_args(argv)
    try:
        result = publish_package(Settings.from_env(), arguments.package.read_bytes(), arguments.email, arguments.password, arguments.display_name)
    except (OSError, DomainError) as error:
        message = error.message if isinstance(error, DomainError) else str(error)
        print(f"publish failed: {message}", file=sys.stderr)
        return 1
    print(f"published {result['plugin']} {result['version']} (sha256 {result['sha256']}, {result['size_bytes']} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
