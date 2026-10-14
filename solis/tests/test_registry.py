from app.skills.registry import SkillRegistry


def test_registry_indexes_normalized_skills():
    registry = SkillRegistry()
    assert registry.get("concepts") is not None
    assert len(registry.skills) == 62


def test_registry_search_ranks_matching_skill():
    registry = SkillRegistry()
    candidates = registry.search("create design system", outputs={"design_system"})
    assert candidates
    assert candidates[0].name == "create-design-system"


def test_registry_exposes_dependencies_and_conflicts():
    registry = SkillRegistry()
    assert registry.dependencies("concepts") == []
    assert registry.conflicts("concepts") == []
