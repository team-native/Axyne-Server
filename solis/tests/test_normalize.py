from pathlib import Path

from app.skills import normalize


def test_normalized_skill_has_runtime_metadata():
    skill = normalize.normalize_skill(Path("solis/skills/cli/concepts/SKILL.md"))
    assert skill.name == "concepts"
    assert skill.source == "solis"
    assert skill.runtime == "prompt_only"
    assert "concepts" in skill.triggers
    assert len(skill.source_hash) == 64


def test_skill_catalog_covers_all_skill_files():
    catalog = normalize.build_catalog()
    expected = list(Path("solis/skills").rglob("SKILL.md"))
    assert len(catalog["skills"]) == len(expected)
