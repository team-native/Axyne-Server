"""Prepare an execution lifecycle without invoking a model or external tool."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.prompts.composer import ComposedPrompt, PromptContext, compose_prompt
from app.routing.intent import TaskIntent, analyze_request
from app.routing.planner import SkillPlan, build_skill_plan
from app.runtime.capabilities import CapabilityPlan, plan_capabilities
from app.runtime.design_system import DesignSystemContext, resolve_design_system
from app.safety.scan import PlanSafetyReport, scan_skill_plan, scan_text
from app.safety.autoload import AutoLoadDecision, evaluate_auto_loading
from app.skills.registry import SkillRegistry


@dataclass(frozen=True)
class ExecutionContext:
    intent: TaskIntent
    skill_plan: SkillPlan
    design_system: DesignSystemContext | None
    capabilities: CapabilityPlan
    safety: PlanSafetyReport
    autoload: AutoLoadDecision
    composed_prompt: ComposedPrompt
    phase: str = "ready"


@dataclass(frozen=True)
class ExecutionPreparation:
    status: str
    context: ExecutionContext | None
    warnings: tuple[str, ...]


def _base_profile(intent: TaskIntent) -> str:
    if intent.domain == "design":
        return "design"
    if intent.domain == "code":
        return "cli"
    if intent.domain in {"document", "presentation", "spreadsheet", "pdf", "research"}:
        return "work"
    return "chat"


def _task_context(files: list[str] | tuple[str, ...], project_files: list[str] | tuple[str, ...]) -> str:
    all_files = tuple(dict.fromkeys((*files, *project_files)))
    return "Project and input files:\n" + "\n".join(all_files) if all_files else ""


def prepare_execution(
    request: str,
    *,
    files: list[str] | tuple[str, ...] = (),
    project_files: list[str] | tuple[str, ...] = (),
    project_root: Path | None = None,
    design_system: str | None = None,
    default_design_system: str | None = None,
    registry: SkillRegistry | None = None,
) -> ExecutionPreparation:
    """Run the preparation lifecycle and stop before model/tool execution."""

    registry = registry or SkillRegistry()
    intent = analyze_request(
        request,
        files=files,
        project_files=project_files,
        available_skills={str(item["name"]) for item in registry.skills},
    )
    plan = build_skill_plan(intent, registry)
    safety = scan_skill_plan(plan, registry)
    request_safety = scan_text(request, subject="user-request")
    capabilities = plan_capabilities(intent, plan, registry)
    autoload = evaluate_auto_loading(intent, plan, safety, capabilities)
    warnings = list(capabilities.warnings)
    warnings.extend(f"{result.subject}: {finding.category}" for result in safety.results for finding in result.findings)
    warnings.extend(f"{finding.category}: {finding.reason}" for finding in request_safety.findings)
    warnings.extend(f"{result.subject}: {result.status}" for result in safety.requires_confirmation)

    if safety.blocked or request_safety.status == "blocked" or autoload.status == "blocked":
        return ExecutionPreparation("blocked", None, tuple(dict.fromkeys(warnings)))

    selected_system = resolve_design_system(
        requested=design_system,
        default_name=default_design_system,
        project_root=project_root,
    ) if intent.domain == "design" else None
    warnings.extend(selected_system.warnings if selected_system else ())
    composed = compose_prompt(
        PromptContext(
            user_request=request,
            task_context=_task_context(files, project_files),
            base_profile=_base_profile(intent),
            project_registered=bool(project_root or project_files),
            cli_context=intent.cli_context,
            design_system=selected_system.as_prompt_context() if selected_system else "",
            tool_policy=capabilities.as_prompt_context(),
        ),
        plan,
    )
    warnings.extend(composed.warnings)
    status = "review_required" if autoload.status == "confirm" or capabilities.unmet_outputs else "ready"
    context = ExecutionContext(intent, plan, selected_system, capabilities, safety, autoload, composed, status)
    return ExecutionPreparation(status, context, tuple(dict.fromkeys(warnings)))
