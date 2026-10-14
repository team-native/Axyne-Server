"""Turn task intent and discovery results into an ordered skill plan."""

from __future__ import annotations

from dataclasses import dataclass

from app.skills.registry import SkillCandidate, SkillRegistry
from app.routing.intent import TaskIntent


PHASE_ORDER = ("research", "prepare", "build", "verify", "handoff")


@dataclass(frozen=True)
class PlannedSkill:
    name: str
    path: str
    phase: str
    reason: str
    score: float


@dataclass(frozen=True)
class SkillPlan:
    skills: tuple[PlannedSkill, ...]
    phases: dict[str, tuple[str, ...]]
    skipped: tuple[str, ...]
    conflicts: tuple[str, ...]


def _phase(name: str, intent: TaskIntent) -> str:
    lowered = name.casefold()
    if intent.requires_research and any(token in lowered for token in ("research", "web")):
        return "research"
    if any(token in lowered for token in ("review", "verify", "audit", "test")):
        return "verify"
    if any(token in lowered for token in ("handoff", "export", "save-as")):
        return "handoff"
    if any(token in lowered for token in ("design", "options", "setup", "init")) and intent.goal != "implement_change":
        return "prepare"
    return "build"


def _query(intent: TaskIntent) -> str:
    return " ".join(
        [
            intent.domain,
            intent.goal.replace("_", " "),
            *intent.requested_outputs,
            *intent.inputs,
        ]
    )


def _is_relevant_candidate(candidate: SkillCandidate, intent: TaskIntent) -> bool:
    """Keep discovery broad, but reject weak matches caused by generic verbs."""

    name = candidate.name.casefold()
    design_group = {"create-design-system", "frontend-design", "hi-fi-design", "artifact-design", "handoff-to-cli"}
    goal_groups = {
        "create_design_system": {"create-design-system", "frontend-design", "hi-fi-design", "artifact-design"},
        "implement_change": {"frontend-design", "hi-fi-design", "artifact-design", "handoff-to-cli"},
        "handoff": {"handoff-to-cli", "frontend-design", "hi-fi-design", "artifact-design"},
        "research_topic": {"deep-research", "web-research", "docs", "make-a-doc"},
    }
    if intent.goal in goal_groups:
        return name in goal_groups[intent.goal]
    if intent.domain == "design":
        return name in design_group
    if intent.domain == "pdf":
        return "pdf" in name or name in {"artifact-design", "artifact-capabilities"}

    if candidate.score >= 1.0:
        return True
    if intent.requested_outputs and any(
        reason.startswith("output:") for reason in candidate.reasons
    ):
        return True
    if intent.inputs and any(reason.startswith("file:") for reason in candidate.reasons):
        return True
    return False


def _add_with_dependencies(
    name: str,
    registry: SkillRegistry,
    selected: dict[str, PlannedSkill],
    skipped: list[str],
    conflicts: list[str],
    *,
    intent: TaskIntent,
    reason: str,
    score: float,
    explicit: bool = False,
    visiting: set[str] | None = None,
) -> None:
    visiting = visiting or set()
    if name in selected or name in visiting:
        return
    skill = registry.get(name)
    if not skill:
        skipped.append(f"{name}: unavailable")
        return
    visiting.add(name)
    for dependency in registry.dependencies(name):
        _add_with_dependencies(
            dependency,
            registry,
            selected,
            skipped,
            conflicts,
            intent=intent,
            reason=f"dependency of {name}",
            score=score + 0.01,
            visiting=visiting,
        )
    visiting.remove(name)
    for existing in selected.values():
        existing_conflicts = set(registry.conflicts(existing.name))
        new_conflicts = set(registry.conflicts(name))
        if name in existing_conflicts or existing.name in new_conflicts:
            if explicit:
                selected.pop(existing.name, None)
                conflicts.append(f"{existing.name} removed in favor of explicit {name}")
                break
            conflicts.append(f"{name} skipped because it conflicts with {existing.name}")
            return
    selected[name] = PlannedSkill(name, str(skill["path"]), _phase(name, intent), reason, score)


def build_skill_plan(
    intent: TaskIntent,
    registry: SkillRegistry | None = None,
    *,
    candidate_limit: int = 8,
) -> SkillPlan:
    """Create an ordered, advisory plan without loading any skill body."""

    registry = registry or SkillRegistry()
    selected: dict[str, PlannedSkill] = {}
    skipped: list[str] = []
    conflicts: list[str] = []

    for name in intent.explicit_skills:
        _add_with_dependencies(
            name,
            registry,
            selected,
            skipped,
            conflicts,
            intent=intent,
            reason="explicit user request",
            score=10.0,
            explicit=True,
        )

    candidates = registry.search(
        _query(intent),
        file_types={item for item in intent.inputs if "." not in item},
        outputs=set(intent.requested_outputs),
        limit=candidate_limit,
    )
    for candidate in candidates:
        if candidate.name in selected or not _is_relevant_candidate(candidate, intent):
            continue
        _add_with_dependencies(
            candidate.name,
            registry,
            selected,
            skipped,
            conflicts,
            intent=intent,
            reason="discovered: " + ", ".join(candidate.reasons[:3]),
            score=candidate.score,
        )

    if intent.requires_research and not any(item.phase == "research" for item in selected.values()):
        research_candidates = registry.search("research web", limit=3)
        if research_candidates:
            candidate = research_candidates[0]
            _add_with_dependencies(
                candidate.name,
                registry,
                selected,
                skipped,
                conflicts,
                intent=intent,
                reason="research required by intent",
                score=candidate.score,
            )

    ordered = sorted(selected.values(), key=lambda item: (PHASE_ORDER.index(item.phase), -item.score, item.name))
    phases = {phase: tuple(item.name for item in ordered if item.phase == phase) for phase in PHASE_ORDER}
    return SkillPlan(tuple(ordered), phases, tuple(dict.fromkeys(skipped)), tuple(dict.fromkeys(conflicts)))
