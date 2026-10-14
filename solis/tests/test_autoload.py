from app.routing.intent import TaskIntent
from app.routing.planner import PlannedSkill, SkillPlan
from app.runtime.capabilities import CapabilityPlan
from app.safety import PlanSafetyReport, SafetyResult, evaluate_auto_loading


def _plan(*names: str) -> SkillPlan:
    return SkillPlan(
        tuple(PlannedSkill(name, "path", "build", "discovered", 1.0) for name in names),
        {},
        (),
        (),
    )


def test_clean_plan_can_auto_load():
    decision = evaluate_auto_loading(TaskIntent(domain="general", goal="answer"), _plan("clean"), PlanSafetyReport((SafetyResult("clean", "verified", ()),)), CapabilityPlan((), (), ()))
    assert decision.status == "auto_load"
    assert decision.can_auto_load
    assert decision.loadable == ("clean",)


def test_restricted_skill_requires_confirmation():
    safety = PlanSafetyReport((SafetyResult("sync", "restricted", ()),))
    decision = evaluate_auto_loading(TaskIntent(domain="design", goal="answer"), _plan("sync"), safety, CapabilityPlan((), (), ()))
    assert decision.status == "confirm"
    assert decision.confirmation_required == ("sync",)


def test_blocked_skill_cannot_auto_load():
    safety = PlanSafetyReport((SafetyResult("malicious", "blocked", ()),))
    decision = evaluate_auto_loading(TaskIntent(domain="general", goal="answer"), _plan("malicious"), safety, CapabilityPlan((), (), ()))
    assert decision.status == "blocked"
    assert decision.blocked == ("malicious",)
