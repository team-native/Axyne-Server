"""Connect planned skills and requested outputs to runtime capabilities."""

from __future__ import annotations

from dataclasses import dataclass
import json

from app.routing.intent import TaskIntent
from app.routing.planner import SkillPlan
from app.skills.registry import SkillRegistry


@dataclass(frozen=True)
class Capability:
    name: str
    kind: str
    outputs: tuple[str, ...] = ()
    file_types: tuple[str, ...] = ()
    requires_approval: bool = False
    available: bool = True
    provider: str = "local"


@dataclass(frozen=True)
class CapabilityPlan:
    capabilities: tuple[Capability, ...]
    unmet_outputs: tuple[str, ...]
    warnings: tuple[str, ...]

    @property
    def approval_required(self) -> bool:
        return any(item.requires_approval for item in self.capabilities)

    def as_prompt_context(self) -> str:
        rows = [
            {
                "name": item.name,
                "kind": item.kind,
                "outputs": item.outputs,
                "file_types": item.file_types,
                "requires_approval": item.requires_approval,
                "available": item.available,
                "provider": item.provider,
            }
            for item in self.capabilities
        ]
        return "\n".join(
            [
                "Capabilities are availability metadata, not permission to call a tool.",
                json.dumps(rows, ensure_ascii=False, sort_keys=True),
                f"Unmet outputs: {', '.join(self.unmet_outputs) or '(none)'}",
                f"Approval required: {'yes' if self.approval_required else 'no'}",
            ]
        )


DEFAULT_CAPABILITIES: tuple[Capability, ...] = (
    Capability("local-files", "output", ("code", "document", "pdf", "presentation", "spreadsheet"),
               ("css", "csv", "docx", "html", "js", "json", "md", "pdf", "pptx", "py", "ts", "xlsx")),
    Capability("artifact", "tool", ("artifact", "design_system", "diagram"), ("html", "js", "md"), True, provider="artifact"),
    Capability("browser", "tool", ("tool_call",), (), True, provider="browser"),
    Capability("mcp", "tool", ("tool_call",), (), True, provider="mcp"),
    Capability("document", "output", ("document",), ("docx", "md", "pdf")),
    Capability("presentation", "output", ("presentation",), ("pptx",)),
    Capability("spreadsheet", "output", ("spreadsheet",), ("csv", "tsv", "xlsx")),
    Capability("pdf", "output", ("pdf",), ("pdf",)),
)


def _skill_capability_names(plan: SkillPlan, registry: SkillRegistry) -> set[str]:
    names: set[str] = set()
    for item in plan.skills:
        metadata = registry.get(item.name) or {}
        tags = {str(value).casefold() for value in metadata.get("tags", [])}
        skill_outputs = {str(value).casefold() for value in metadata.get("outputs", [])}
        if "browser" in tags:
            names.add("browser")
        if "mcp" in tags or "tool_call" in skill_outputs:
            names.add("mcp")
        if "artifact" in tags or "artifact" in skill_outputs:
            names.add("artifact")
    return names


def plan_capabilities(
    intent: TaskIntent,
    skill_plan: SkillPlan,
    registry: SkillRegistry | None = None,
    *,
    capabilities: tuple[Capability, ...] = DEFAULT_CAPABILITIES,
) -> CapabilityPlan:
    """Select capability metadata without invoking tools or granting approval."""

    registry = registry or SkillRegistry()
    requested_outputs = {item.casefold() for item in intent.requested_outputs}
    requested_types = {item.casefold().lstrip(".") for item in intent.inputs if "." not in item}
    selected_names = _skill_capability_names(skill_plan, registry)
    selected: list[Capability] = []
    warnings: list[str] = []

    for capability in capabilities:
        output_match = requested_outputs & set(capability.outputs)
        type_match = requested_types & set(capability.file_types)
        if output_match or type_match or capability.name in selected_names:
            selected.append(capability)

    provided_outputs = {output for item in selected for output in item.outputs}
    unmet = tuple(sorted(requested_outputs - provided_outputs))
    if unmet:
        warnings.append("no available capability for: " + ", ".join(unmet))
    if any(not item.available for item in selected):
        warnings.append("selected capability is unavailable")
    return CapabilityPlan(tuple(dict.fromkeys(selected)), unmet, tuple(dict.fromkeys(warnings)))
