"""Environment-backed server configuration."""

from __future__ import annotations

import os
import shlex
from dataclasses import dataclass
from pathlib import Path


def load_dotenv(path: Path | None = None) -> None:
    """Load a simple dotenv file without overriding existing environment values."""

    dotenv_path = path or Path(__file__).resolve().parent.parent / ".env"
    if not dotenv_path.is_file():
        return
    for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        name, raw_value = line.split("=", 1)
        name = name.strip()
        if not name or not name.replace("_", "a").isalnum() or name[0].isdigit():
            continue
        value_text = raw_value.strip()
        if not value_text:
            value = ""
        elif value_text[0] in {'"', "'"}:
            try:
                parsed = shlex.split(value_text, comments=True, posix=True)
            except ValueError:
                continue
            if len(parsed) != 1:
                continue
            value = parsed[0]
        else:
            # Keep unquoted spaces and '#' characters; only a '#' preceded by
            # whitespace starts an inline comment.
            value = value_text.split(" #", 1)[0].rstrip()
        os.environ.setdefault(name, value)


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
    max_artifact_bytes: int = 1024 * 1024 * 1024
    public_base_url: str = "http://127.0.0.1:8080"
    github_oauth_client_id: str = ""
    github_oauth_client_secret: str = ""
    google_oauth_client_id: str = ""
    google_oauth_client_secret: str = ""
    artifact_secret: str = "development-only-change-me"

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        database_path = Path(os.getenv("AXYNE_DATABASE", str(cls.database_path)))
        return cls(
            host=os.getenv("AXYNE_HOST", cls.host),
            port=_integer("AXYNE_PORT", cls.port),
            database_path=database_path,
            request_id_header=os.getenv("AXYNE_REQUEST_ID_HEADER", cls.request_id_header),
            max_body_bytes=_integer("AXYNE_MAX_BODY_BYTES", cls.max_body_bytes),
            max_artifact_bytes=_integer("AXYNE_MAX_ARTIFACT_BYTES", cls.max_artifact_bytes),
            public_base_url=os.getenv("AXYNE_PUBLIC_BASE_URL", cls.public_base_url).rstrip("/"),
            github_oauth_client_id=os.getenv("AXYNE_GITHUB_OAUTH_CLIENT_ID", ""),
            github_oauth_client_secret=os.getenv("AXYNE_GITHUB_OAUTH_CLIENT_SECRET", ""),
            google_oauth_client_id=os.getenv("AXYNE_GOOGLE_OAUTH_CLIENT_ID", ""),
            google_oauth_client_secret=os.getenv("AXYNE_GOOGLE_OAUTH_CLIENT_SECRET", ""),
            artifact_secret=os.getenv("AXYNE_ARTIFACT_SECRET", cls.artifact_secret),
        )

    def ensure_directories(self) -> None:
        """Create the configured database parent without touching user data."""

        self.database_path.parent.mkdir(parents=True, exist_ok=True)
