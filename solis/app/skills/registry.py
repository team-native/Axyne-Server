"""Skill discovery over normalized metadata."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
CATALOG_PATH = ROOT / "solis" / "catalog" / "skills.json"


@dataclass(frozen=True)
class SkillCandidate:
    name: str
    path: str
    score: float
    reasons: tuple[str, ...]


def _tokens(value: str) -> set[str]:
    return {token for token in re.findall(r"[a-z0-9_]+", value.casefold()) if len(token) > 1}


class SkillRegistry:
    """Read-only registry used to select candidates; it never loads a skill body."""

    def __init__(self, catalog_path: Path = CATALOG_PATH):
        data = json.loads(catalog_path.read_text(encoding="utf-8"))
        self._skills = tuple(data.get("skills", []))
        self._by_name = {skill["name"]: skill for skill in self._skills}

    @property
    def skills(self) -> tuple[dict[str, object], ...]:
        return self._skills

    def get(self, name: str) -> dict[str, object] | None:
        return self._by_name.get(name)

    def dependencies(self, name: str) -> list[str]:
        skill = self.get(name)
        return list(skill.get("required_skills", [])) if skill else []

    def conflicts(self, name: str) -> list[str]:
        skill = self.get(name)
        return list(skill.get("conflicts", [])) if skill else []

    def search(
        self,
        query: str = "",
        *,
        tags: set[str] | None = None,
        file_types: set[str] | None = None,
        outputs: set[str] | None = None,
        limit: int | None = 10,
    ) -> list[SkillCandidate]:
        query_tokens = _tokens(query)
        wanted_tags = {item.casefold() for item in (tags or set())}
        wanted_types = {item.casefold().lstrip(".") for item in (file_types or set())}
        wanted_outputs = {item.casefold() for item in (outputs or set())}
        candidates: list[SkillCandidate] = []
        for skill in self._skills:
            name = str(skill["name"])
            fields = {
                "name": _tokens(name),
                "description": _tokens(str(skill.get("description", ""))),
                "triggers": _tokens(" ".join(skill.get("triggers", []))),
                "tags": set(skill.get("tags", [])),
                "file_types": set(skill.get("file_types", [])),
                "outputs": set(skill.get("outputs", [])),
            }
            score = 0.0
            reasons: list[str] = []
            for token in query_tokens:
                if token in fields["name"]:
                    score += 1.0
                    reasons.append(f"name:{token}")
                elif token in fields["triggers"]:
                    score += 0.8
                    reasons.append(f"trigger:{token}")
                elif token in fields["description"] or token in fields["tags"]:
                    score += 0.4
                    reasons.append(f"context:{token}")
            if wanted_tags:
                overlap = wanted_tags & fields["tags"]
                score += 0.5 * len(overlap)
                reasons.extend(f"tag:{item}" for item in sorted(overlap))
            if wanted_types:
                overlap = wanted_types & fields["file_types"]
                score += 0.75 * len(overlap)
                reasons.extend(f"file:{item}" for item in sorted(overlap))
            if wanted_outputs:
                overlap = wanted_outputs & fields["outputs"]
                score += 0.75 * len(overlap)
                reasons.extend(f"output:{item}" for item in sorted(overlap))
            if score > 0 or (not query_tokens and not wanted_tags and not wanted_types and not wanted_outputs):
                candidates.append(SkillCandidate(name, str(skill["path"]), score, tuple(reasons)))
        candidates.sort(key=lambda item: (-item.score, item.name))
        return candidates if limit is None else candidates[:limit]

    def related(self, name: str, *, limit: int = 5) -> list[SkillCandidate]:
        skill = self.get(name)
        if not skill:
            return []
        query = " ".join([name, *skill.get("tags", []), *skill.get("outputs", [])])
        return [candidate for candidate in self.search(query, limit=limit + 1) if candidate.name != name][:limit]
