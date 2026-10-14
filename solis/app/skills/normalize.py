"""Normalize skill source files into runtime-safe metadata."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SOLIS_ROOT = ROOT / "solis"
SKILLS_ROOT = SOLIS_ROOT / "skills"
CATALOG_PATH = SOLIS_ROOT / "catalog" / "skills.json"

FRONT_MATTER_RE = re.compile(r"\A---\s*\n(?P<body>[\s\S]*?)\n---\s*(?:\n|\Z)")
REFERENCE_RE = re.compile(r"(?:^|[ (])((?:[^\s()<>`]+/)*[^\s()<>`]+\.(?:md|mdx|json|yaml|yml|d\.ts|ts|js|mjs))(?:[ )]|$)")


@dataclass(frozen=True)
class NormalizedSkill:
    name: str
    source: str
    path: str
    description: str
    triggers: list[str]
    required_skills: list[str]
    conflicts: list[str]
    runtime: str
    references: list[str]
    tags: list[str]
    file_types: list[str]
    outputs: list[str]
    source_hash: str


def _parse_scalar(value: str) -> str | bool:
    value = value.strip()
    if value in {"true", "True"}:
        return True
    if value in {"false", "False"}:
        return False
    if (value.startswith("'") and value.endswith("'")) or (
        value.startswith('"') and value.endswith('"')
    ):
        return value[1:-1]
    return value


def parse_front_matter(text: str) -> dict[str, object]:
    """Parse the small YAML subset used by imported SKILL.md files."""

    match = FRONT_MATTER_RE.match(text)
    if not match:
        return {}

    result: dict[str, object] = {}
    lines = match.group("body").splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip() or line.lstrip().startswith("#") or ":" not in line:
            index += 1
            continue
        key, raw_value = line.split(":", 1)
        key = key.strip()
        raw_value = raw_value.strip()
        if raw_value in {"|-", "|", ">-", ">"}:
            block: list[str] = []
            index += 1
            while index < len(lines) and (not lines[index].strip() or lines[index].startswith((" ", "\t"))):
                block.append(lines[index].strip())
                index += 1
            result[key] = "\n".join(block).strip()
            continue
        if raw_value == "[]":
            result[key] = []
        elif raw_value.startswith("[") and raw_value.endswith("]"):
            result[key] = [str(_parse_scalar(item)) for item in raw_value[1:-1].split(",") if item.strip()]
        else:
            result[key] = _parse_scalar(raw_value)
        index += 1
    return result


def _list_field(metadata: dict[str, object], key: str) -> list[str]:
    value = metadata.get(key, [])
    if isinstance(value, list):
        return [str(item) for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [item.strip() for item in value.split(",") if item.strip()]
    return []


def _references(skill_path: Path, text: str) -> list[str]:
    root = skill_path.parent
    discovered: set[str] = set()
    for match in REFERENCE_RE.finditer(text):
        candidate = match.group(1).rstrip(".,;:")
        path = (root / candidate).resolve()
        if path.is_file() and path.is_relative_to(SKILLS_ROOT.resolve()):
            discovered.add(path.relative_to(root).as_posix())
    for path in root.rglob("*"):
        if path.is_file() and path.name != "SKILL.md":
            discovered.add(path.relative_to(root).as_posix())
    return sorted(discovered)


def _inferred_tags(name: str, path: Path, text: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9]+", f"{name} {' '.join(path.parts)}".lower())
    ignored = {"solis", "skills", "cli", "design", "work", "SKILL".lower()}
    return sorted({token for token in tokens if len(token) > 2 and token not in ignored})


def _file_types(text: str, path: Path) -> list[str]:
    known = {"md", "mdx", "txt", "json", "yaml", "yml", "csv", "tsv", "html", "css", "js", "ts", "tsx", "jsx", "py", "pdf", "docx", "pptx", "xlsx"}
    found = set(re.findall(r"\.(mdx?|txt|json|ya?ml|csv|tsv|html?|css|m?js|tsx?|jsx?|py|pdf|docx|pptx|xlsx)\b", text.lower()))
    found.update(suffix[1:].lower() for suffix in path.rglob("*") if suffix.is_file() and suffix.suffix.lower()[1:] in known)
    return sorted(found)


def _outputs(name: str, description: str, text: str) -> list[str]:
    haystack = f"{name} {description} {text}".lower()
    terms = {
        "artifact": ("artifact", "published page"),
        "design_system": ("design system", "component library", "ui kit"),
        "diagram": ("diagram", "flowchart", "architecture"),
        "document": ("document", "docx", "report"),
        "spreadsheet": ("spreadsheet", "xlsx", "csv"),
        "presentation": ("presentation", "slides", "pptx", "deck"),
        "pdf": ("pdf",),
        "code": ("code", "implementation", "program"),
        "tool_call": ("tool", "mcp", "connector"),
    }
    return sorted(label for label, needles in terms.items() if any(needle in haystack for needle in needles))


def normalize_skill(path: Path) -> NormalizedSkill:
    path = path.resolve()
    text = path.read_text(encoding="utf-8")
    metadata = parse_front_matter(text)
    raw_name = str(metadata.get("name") or path.parent.name)
    inline_description = ""
    if "description:" in raw_name:
        raw_name, inline_description = raw_name.split("description:", 1)
    name = raw_name.strip() or path.parent.name
    description = str(metadata.get("description") or inline_description or metadata.get("when_to_use") or "").strip()
    trigger_text = str(metadata.get("when_to_use") or "").strip()
    triggers = _list_field(metadata, "triggers")
    if trigger_text and trigger_text not in triggers:
        triggers.append(trigger_text)
    if name not in triggers:
        triggers.insert(0, name)
    runtime = str(metadata.get("runtime") or "prompt_only")
    return NormalizedSkill(
        name=name,
        source="solis",
        path=path.relative_to(ROOT).as_posix(),
        description=description,
        triggers=triggers,
        required_skills=_list_field(metadata, "required_skills"),
        conflicts=_list_field(metadata, "conflicts"),
        runtime=runtime,
        references=_references(path, text),
        tags=_inferred_tags(name, path, text),
        file_types=_file_types(text, path),
        outputs=_outputs(name, description, text),
        source_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
    )


def collect_skills() -> list[NormalizedSkill]:
    return [normalize_skill(path) for path in sorted(SKILLS_ROOT.rglob("SKILL.md"))]


def build_catalog() -> dict[str, object]:
    return {
        "schema_version": 1,
        "source_root": "solis/skills",
        "skills": [asdict(skill) for skill in collect_skills()],
    }


def write_catalog(path: Path = CATALOG_PATH) -> dict[str, object]:
    catalog = build_catalog()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return catalog


if __name__ == "__main__":
    result = write_catalog()
    print(f"Normalized {len(result['skills'])} skills into {CATALOG_PATH}")
