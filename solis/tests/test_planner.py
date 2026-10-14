from app.routing.intent import TaskIntent
from app.routing.planner import build_skill_plan
from app.skills.registry import SkillRegistry


def test_planner_prioritizes_explicit_skill():
    intent = TaskIntent(
        domain="design",
        goal="create_design_system",
        requested_outputs=["design_system"],
        explicit_skills=["create-design-system"],
    )
    plan = build_skill_plan(intent, SkillRegistry())
    assert plan.skills[0].name == "create-design-system"
    assert plan.skills[0].reason == "explicit user request"


def test_planner_adds_research_phase_when_required():
    intent = TaskIntent(domain="research", goal="research_topic", requires_research=True)
    plan = build_skill_plan(intent, SkillRegistry())
    assert plan.phases["research"]


def test_planner_does_not_execute_skill_bodies():
    intent = TaskIntent(domain="agent", goal="review")
    plan = build_skill_plan(intent, SkillRegistry())
    assert all(item.path.endswith("SKILL.md") for item in plan.skills)


def test_planner_filters_weak_generic_matches():
    intent = TaskIntent(domain="design", goal="create_design_system", requested_outputs=["design_system"])
    plan = build_skill_plan(intent, SkillRegistry())
    assert "schedule" not in {item.name for item in plan.skills}
