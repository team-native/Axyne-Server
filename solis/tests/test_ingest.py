from pathlib import Path

from app import ingest


def test_catalog_has_requested_source_categories():
    catalog = ingest.build_catalog()
    kinds = {entry["kind"] for entry in catalog["entries"]}
    assert {"system_prompt", "design_system", "skill", "tool"} <= kinds


def test_expected_prompts_are_indexed():
    prompts = {entry["name"] for entry in ingest.collect_prompts()}
    assert "chat" in prompts
    assert "design" in prompts
    assert "cli" in prompts


def test_skill_paths_point_to_skill_files():
    for entry in ingest.collect_skills():
        assert entry.path.endswith("/SKILL.md")
        assert Path(ingest.ROOT / entry.path).is_file()
