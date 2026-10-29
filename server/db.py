"""SQLite connection and idempotent schema initialization."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS developers (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    password_digest TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'developer' CHECK (role IN ('developer', 'admin')),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    developer_id TEXT NOT NULL REFERENCES developers(id) ON DELETE CASCADE,
    token_digest TEXT NOT NULL UNIQUE,
    token_kind TEXT NOT NULL DEFAULT 'access' CHECK (token_kind IN ('access', 'refresh')),
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS oauth_states (
    state TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);


CREATE TABLE IF NOT EXISTS plugins (
    id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    license TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'pending', 'published', 'blocked')),
    owner_id TEXT NOT NULL REFERENCES developers(id),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS plugin_versions (
    id TEXT PRIMARY KEY,
    plugin_id TEXT NOT NULL REFERENCES plugins(id) ON DELETE CASCADE,
    version TEXT NOT NULL,
    channel TEXT NOT NULL DEFAULT 'stable' CHECK (channel IN ('stable', 'beta')),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'pending', 'published', 'blocked')),
    min_ide_version TEXT,
    max_ide_version TEXT,
    platforms_json TEXT NOT NULL DEFAULT '[]',
    changelog TEXT NOT NULL DEFAULT '',
    permissions_json TEXT NOT NULL DEFAULT '[]',
    published_at TEXT,
    storage_key TEXT,
    sha256 TEXT,
    size_bytes INTEGER,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (plugin_id, version, channel)
);

CREATE TABLE IF NOT EXISTS plugin_dependencies (
    id TEXT PRIMARY KEY,
    plugin_version_id TEXT NOT NULL REFERENCES plugin_versions(id) ON DELETE CASCADE,
    dependency_plugin_slug TEXT NOT NULL,
    version_range TEXT NOT NULL,
    optional INTEGER NOT NULL DEFAULT 0 CHECK (optional IN (0, 1)),
    UNIQUE (plugin_version_id, dependency_plugin_slug)
);

CREATE TABLE IF NOT EXISTS ide_releases (
    id TEXT PRIMARY KEY,
    version TEXT NOT NULL UNIQUE,
    channel TEXT NOT NULL DEFAULT 'stable' CHECK (channel IN ('stable', 'beta')),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'published', 'disabled')),
    platform TEXT NOT NULL,
    architecture TEXT NOT NULL,
    storage_key TEXT,
    sha256 TEXT,
    size_bytes INTEGER,
    changelog TEXT NOT NULL DEFAULT '',
    min_supported_version TEXT,
    published_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS ide_release_artifacts (
    id TEXT PRIMARY KEY,
    release_id TEXT NOT NULL REFERENCES ide_releases(id) ON DELETE CASCADE,
    os TEXT NOT NULL,
    arch TEXT NOT NULL,
    storage_key TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
    file_name TEXT NOT NULL DEFAULT '',
    content_type TEXT NOT NULL DEFAULT 'application/octet-stream',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (release_id, os, arch)
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id TEXT PRIMARY KEY,
    actor_id TEXT,
    action TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    resource_id TEXT,
    request_id TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS download_events (
    id TEXT PRIMARY KEY,
    resource_type TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    actor_id TEXT,
    request_id TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS reports (
    id TEXT PRIMARY KEY,
    reporter_id TEXT,
    plugin_version_id TEXT NOT NULL REFERENCES plugin_versions(id),
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'reviewing', 'resolved', 'rejected')),
    resolution TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    return connection


@contextmanager
def database(path: Path) -> Iterator[sqlite3.Connection]:
    connection = connect(path)
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize(path: Path) -> None:
    """Apply the foundation schema repeatedly without duplicating objects."""

    path.parent.mkdir(parents=True, exist_ok=True)
    with database(path) as connection:
        connection.executescript(SCHEMA)
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(developers)").fetchall()}
        if "role" not in columns:
            connection.execute("ALTER TABLE developers ADD COLUMN role TEXT NOT NULL DEFAULT 'developer'")
        session_columns = {row["name"] for row in connection.execute("PRAGMA table_info(sessions)").fetchall()}
        if "token_kind" not in session_columns:
            connection.execute("ALTER TABLE sessions ADD COLUMN token_kind TEXT NOT NULL DEFAULT 'access'")
        plugin_version_columns = {row["name"] for row in connection.execute("PRAGMA table_info(plugin_versions)").fetchall()}
        if "permissions_json" not in plugin_version_columns:
            connection.execute("ALTER TABLE plugin_versions ADD COLUMN permissions_json TEXT NOT NULL DEFAULT '[]'")
        if "published_at" not in plugin_version_columns:
            connection.execute("ALTER TABLE plugin_versions ADD COLUMN published_at TEXT")
        connection.execute("UPDATE plugin_versions SET published_at = created_at WHERE status = 'published' AND published_at IS NULL")
        release_columns = {row["name"] for row in connection.execute("PRAGMA table_info(ide_releases)").fetchall()}
        if "published_at" not in release_columns:
            connection.execute("ALTER TABLE ide_releases ADD COLUMN published_at TEXT")
        if "min_supported_version" not in release_columns:
            connection.execute("ALTER TABLE ide_releases ADD COLUMN min_supported_version TEXT")
        connection.execute("UPDATE ide_releases SET published_at = created_at WHERE status = 'published' AND published_at IS NULL")
        connection.execute(
            """INSERT INTO ide_release_artifacts(id, release_id, os, arch, storage_key, sha256, size_bytes)
               SELECT 'legacy-' || id, id, platform, architecture, storage_key, sha256, size_bytes
               FROM ide_releases WHERE storage_key IS NOT NULL AND sha256 IS NOT NULL AND size_bytes IS NOT NULL
               ON CONFLICT(release_id, os, arch) DO NOTHING"""
        )
        connection.executescript(
            """
            CREATE TRIGGER IF NOT EXISTS developers_role_guard_insert
            BEFORE INSERT ON developers
            WHEN NEW.role NOT IN ('developer', 'admin')
            BEGIN SELECT RAISE(ABORT, 'invalid developer role'); END;
            CREATE TRIGGER IF NOT EXISTS developers_role_guard_update
            BEFORE UPDATE OF role ON developers
            WHEN NEW.role NOT IN ('developer', 'admin')
            BEGIN SELECT RAISE(ABORT, 'invalid developer role'); END;
            CREATE TRIGGER IF NOT EXISTS sessions_token_kind_guard_insert
            BEFORE INSERT ON sessions
            WHEN NEW.token_kind NOT IN ('access', 'refresh')
            BEGIN SELECT RAISE(ABORT, 'invalid session token kind'); END;
            CREATE TRIGGER IF NOT EXISTS sessions_token_kind_guard_update
            BEFORE UPDATE OF token_kind ON sessions
            WHEN NEW.token_kind NOT IN ('access', 'refresh')
            BEGIN SELECT RAISE(ABORT, 'invalid session token kind'); END;
            """
        )
        connection.execute("INSERT OR IGNORE INTO schema_migrations(version) VALUES (1), (2)")
