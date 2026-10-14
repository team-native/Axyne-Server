"""Environment-backed server configuration."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _integer(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc


@dataclass(frozen=True)
class Settings:
    """Runtime settings with safe local-development defaults."""

    host: str = "127.0.0.1"
    port: int = 8080
    database_path: Path = Path("data/axyne.db")
    request_id_header: str = "X-Request-ID"
    max_body_bytes: int = 5 * 1024 * 1024

    @classmethod
    def from_env(cls) -> "Settings":
        database_path = Path(os.getenv("AXYNE_DATABASE", str(cls.database_path)))
        return cls(
            host=os.getenv("AXYNE_HOST", cls.host),
            port=_integer("AXYNE_PORT", cls.port),
            database_path=database_path,
            request_id_header=os.getenv("AXYNE_REQUEST_ID_HEADER", cls.request_id_header),
            max_body_bytes=_integer("AXYNE_MAX_BODY_BYTES", cls.max_body_bytes),
        )

    def ensure_directories(self) -> None:
        """Create the configured database parent without touching user data."""

        self.database_path.parent.mkdir(parents=True, exist_ok=True)
