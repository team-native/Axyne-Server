"""Policy for deciding whether selected skills may load automatically."""

from __future__ import annotations

from dataclasses import dataclass

from app.routing.intent import TaskIntent
from app.routing.planner import SkillPlan
from app.runtime.capabilities import CapabilityPlan
from app.safety.scan import PlanSafetyReport


@dataclass(frozen=True)
class AutoLoadDecision:
    status: str
    loadable: tuple[str, ...]
    confirmation_required: tuple[str, ...]
    blocked: tuple[str, ...]
    reasons: tuple[str, ...]

    @property
    def can_auto_load(self) -> bool:
        return self.status == "auto_load"


def evaluate_auto_loading(
    intent: TaskIntent,
    skill_plan: SkillPlan,
    safety: PlanSafetyReport,
    capabilities: CapabilityPlan,
) -> AutoLoadDecision:
    """Classify a plan before any skill body is promoted to execution input."""

    skill_status = {item.subject: item.status for item in safety.results}
    loadable: list[str] = []
    confirmation: list[str] = []
    blocked: list[str] = []
    reasons: list[str] = []

    for item in skill_plan.skills:
        status = skill_status.get(item.name, "review_required")
        if status == "blocked":
            blocked.append(item.name)
            reasons.append(f"{item.name}: safety policy blocks automatic loading")
        elif status in {"restricted", "review_required"}:
            confirmation.append(item.name)
            reasons.append(f"{item.name}: confirmation required by safety review")
        else:
            loadable.append(item.name)

    if capabilities.approval_required:
        confirmation.extend(item.name for item in capabilities.capabilities if item.requires_approval)
        reasons.append("selected capability requires user approval")
    if skill_plan.conflicts:
        reasons.append("skill conflicts require an explicit resolution")
        confirmation.extend(item.name for item in skill_plan.skills)
    if skill_plan.skipped:
        reasons.append("one or more planned skills were unavailable")
        confirmation.extend(item.name for item in skill_plan.skills)
    if intent.explicit_skills:
        reasons.append("explicit skill requests were preserved with priority")

    loadable = list(dict.fromkeys(loadable))
    confirmation = [item for item in dict.fromkeys(confirmation) if item not in blocked]
    blocked = list(dict.fromkeys(blocked))
    if blocked:
        status = "blocked"
    elif confirmation:
        status = "confirm"
    else:
        status = "auto_load"
    return AutoLoadDecision(status, tuple(loadable), tuple(confirmation), tuple(blocked), tuple(dict.fromkeys(reasons)))
