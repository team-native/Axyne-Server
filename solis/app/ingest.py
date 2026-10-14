"""Index archived prompt, design-system, skill, and tool sources."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SOLIS_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = SOLIS_ROOT
CATALOG_PATH = SOLIS_ROOT / "catalog" / "generated.json"
TOOLS_CATALOG_PATH = SOLIS_ROOT / "tools" / "declared-tools.json"

PROMPT_PATHS = (
    "prompts/chat.md",
    "prompts/design.md",
    "prompts/work.md",
    "prompts/work-dispatch.md",
    "prompts/cli.md",
)

SYSTEM_DIRECTORIES = (
    "design-systems/design",
    "design-systems/design-system",
)

TOOL_HEADING_RE = re.compile(r"^##\s+([a-zA-Z][a-zA-Z0-9_-]*)\s*$", re.MULTILINE)


@dataclass(frozen=True)
class SourceEntry:
    kind: str
    name: str
    path: str
    sha256: str
    description: str = ""

    def __getitem__(self, key: str) -> str:
        """Keep the original mapping-style catalog API for callers."""

        if key not in {"kind", "name", "path", "sha256", "description"}:
            raise KeyError(key)
        return getattr(self, key)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _relative(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def _front_matter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---"):
        return {}, text
    parts = text.split("---", 2)
    if len(parts) != 3:
        return {}, text
    metadata: dict[str, str] = {}
    for line in parts[1].splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            metadata[key.strip()] = value.strip().strip('"')
    return metadata, parts[2].strip()


def collect_prompts() -> list[SourceEntry]:
    entries: list[SourceEntry] = []
    for relative_path in PROMPT_PATHS:
        path = SOURCE_ROOT / relative_path
        if path.is_file():
            entries.append(SourceEntry("system_prompt", path.stem, _relative(path), _digest(path)))
    return entries


def collect_systems() -> list[SourceEntry]:
    entries: list[SourceEntry] = []
    for relative_path in SYSTEM_DIRECTORIES:
        directory = SOURCE_ROOT / relative_path
        if directory.is_dir():
            entries.append(SourceEntry("design_system", directory.name, _relative(directory), ""))
    return entries


def collect_skills() -> list[SourceEntry]:
    entries: list[SourceEntry] = []
    for path in sorted(SOLIS_ROOT.glob("skills/**/SKILL.md")):
        metadata, _ = _front_matter(path.read_text(encoding="utf-8"))
        name = metadata.get("name") or path.parent.name
        description = metadata.get("description", "")
        entries.append(SourceEntry("skill", name, _relative(path), _digest(path), description))
    return entries


def collect_tools() -> list[SourceEntry]:
    entries: dict[str, SourceEntry] = {}
    for relative_path in PROMPT_PATHS:
        path = SOURCE_ROOT / relative_path
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        for name in TOOL_HEADING_RE.findall(text):
            if name in {"Skills", "Tools", "System", "Context"}:
                continue
            entries.setdefault(name, SourceEntry("tool", name, _relative(path), _digest(path)))
    return sorted(entries.values(), key=lambda entry: entry.name)


def build_catalog() -> dict[str, object]:
    return {
        "schema_version": 1,
        "source_root": _relative(SOLIS_ROOT),
        "entries": [
            *map(asdict, collect_prompts()),
            *map(asdict, collect_systems()),
            *map(asdict, collect_skills()),
            *map(asdict, collect_tools()),
        ],
    }


def write_catalog(path: Path = CATALOG_PATH) -> dict[str, object]:
    catalog = build_catalog()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tools = [entry for entry in catalog["entries"] if entry["kind"] == "tool"]
    TOOLS_CATALOG_PATH.write_text(
        json.dumps({"schema_version": 1, "tools": tools}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return catalog


if __name__ == "__main__":
    result = write_catalog()
    print(f"Indexed {len(result['entries'])} source entries into {CATALOG_PATH}")
