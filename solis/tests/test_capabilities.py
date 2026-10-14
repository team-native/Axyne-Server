from app.routing.intent import TaskIntent
from app.routing.planner import SkillPlan
from app.runtime.capabilities import plan_capabilities
from app.skills.registry import SkillRegistry


def test_output_capability_is_selected_without_execution():
    intent = TaskIntent(domain="document", goal="write_document", requested_outputs=["document"])
    plan = plan_capabilities(intent, SkillPlan((), {}, (), ()), SkillRegistry())
    assert {item.name for item in plan.capabilities} >= {"local-files", "document"}
    assert not plan.unmet_outputs
    assert not plan.approval_required


def test_tool_capability_requires_approval_metadata():
    intent = TaskIntent(domain="agent", goal="answer", requested_outputs=["tool_call"])
    plan = plan_capabilities(intent, SkillPlan((), {}, (), ()), SkillRegistry())
    assert {item.name for item in plan.capabilities} >= {"browser", "mcp"}
    assert plan.approval_required
    assert "permission" in plan.as_prompt_context().lower()


def test_unknown_output_is_reported():
    intent = TaskIntent(domain="general", goal="answer", requested_outputs=["unknown"])
    plan = plan_capabilities(intent, SkillPlan((), {}, (), ()), SkillRegistry())
    assert plan.unmet_outputs == ("unknown",)
    assert plan.warnings
