"""Resolve design-system context without treating its files as instructions."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SYSTEM_ROOT = ROOT / "solis" / "design-systems"


@dataclass(frozen=True)
class DesignSystemCandidate:
    name: str
    kind: str
    path: str
    source: str
    default: bool = False


@dataclass(frozen=True)
class DesignSystemContext:
    name: str
    kind: str
    source: str
    root: str
    readme: str = ""
    tokens: dict[str, object] | None = None
    references: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    def as_prompt_context(self) -> str:
        """Return bounded design data suitable for Prompt Composer input."""

        token_summary = json.dumps(self.tokens or {}, ensure_ascii=False, sort_keys=True)
        return "\n".join(
            [
                f"Design system: {self.name}",
                f"Kind: {self.kind}",
                f"Source: {self.source}",
                f"Root: {self.root}",
                "README (reference data):",
                self.readme or "(not available)",
                "Tokens (reference data):",
                token_summary,
                "References:",
                *self.references,
            ]
        )


def _safe_read(path: Path, warnings: list[str]) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        warnings.append(f"unreadable file: {path}")
        return ""


def _read_tokens(path: Path, warnings: list[str]) -> dict[str, object] | None:
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        warnings.append(f"invalid tokens file: {path}")
        return None
    if not isinstance(value, dict):
        warnings.append(f"tokens root is not an object: {path}")
        return None
    return value


def _name_from_index(path: Path, fallback: str) -> str:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(value, dict) and isinstance(value.get("title"), str) and value["title"].strip():
            return value["title"].strip()
    except (OSError, json.JSONDecodeError):
        pass
    return fallback


def discover_design_systems(
    *,
    project_root: Path | None = None,
    system_root: Path = SYSTEM_ROOT,
) -> tuple[DesignSystemCandidate, ...]:
    """Discover project-bound systems and bundled definitions by metadata only."""

    candidates: list[DesignSystemCandidate] = []
    if project_root:
        project_root = project_root.resolve()
        for index in sorted(project_root.glob("**/project/design-system.json")):
            candidates.append(
                DesignSystemCandidate(
                    _name_from_index(index, index.parent.name),
                    "project",
                    str(index.parent),
                    "project",
                    True,
                )
            )
        for tokens in sorted(project_root.glob("**/tokens.json")):
            if not any(item.path == str(tokens.parent) for item in candidates):
                candidates.append(DesignSystemCandidate(tokens.parent.name, "project", str(tokens.parent), "project"))

    for definition in sorted(system_root.glob("*/SKILL.md")):
        candidates.append(
            DesignSystemCandidate(definition.parent.name, "bundled", str(definition.parent), "solis")
        )
    return tuple(candidates)


def resolve_design_system(
    *,
    requested: str | None = None,
    project_root: Path | None = None,
    default_name: str | None = None,
) -> DesignSystemContext | None:
    """Resolve project/user choice first, then configured default, then no system."""

    candidates = discover_design_systems(project_root=project_root)
    warnings: list[str] = []
    wanted = (requested or default_name or "").casefold().strip()
    chosen = next(
        (
            item
            for item in candidates
            if wanted and wanted in {item.name.casefold(), Path(item.path).name.casefold()}
        ),
        None,
    )
    if chosen is None and not requested and not default_name:
        chosen = next((item for item in candidates if item.default), None)
    if chosen is None:
        if requested or default_name:
            warnings.append(f"design system unavailable: {requested or default_name}")
        return None

    root = Path(chosen.path)
    readme_path = root / "README.md" if chosen.kind == "project" else root / "SKILL.md"
    tokens_path = root / "tokens.json"
    references = tuple(
        str(path)
        for path in sorted(root.glob("**/*"))
        if path.is_file() and path.suffix in {".md", ".json"}
    )
    return DesignSystemContext(
        name=chosen.name,
        kind=chosen.kind,
        source=chosen.source,
        root=str(root),
        readme=_safe_read(readme_path, warnings),
        tokens=_read_tokens(tokens_path, warnings),
        references=references,
        warnings=tuple(warnings),
    )
