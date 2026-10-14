"""Compose a bounded execution context from selected runtime inputs."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re

from app.routing.planner import PlannedSkill, SkillPlan


ROOT = Path(__file__).resolve().parents[3]
SOLIS_ROOT = ROOT / "solis"
PROMPT_ROOT = SOLIS_ROOT / "prompts"


@dataclass(frozen=True)
class PromptContext:
    """Inputs explicitly admitted to a single composed execution context."""

    user_request: str
    task_context: str = ""
    base_profile: str = "chat"
    project_registered: bool = False
    cli_context: bool = False
    backend_rules: str = ""
    design_system: str = ""
    tool_policy: str = ""
    selected_skills: tuple[PlannedSkill, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class ComposedPrompt:
    """Rendered prompt plus provenance and composition warnings."""

    text: str
    sections: tuple[str, ...]
    loaded_paths: tuple[str, ...]
    warnings: tuple[str, ...]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").strip()


def _profile_path(profile: str) -> Path:
    normalized = profile.casefold().strip()
    if normalized not in {"chat", "design", "work", "cli"}:
        raise ValueError(f"unknown base profile: {profile}")
    return PROMPT_ROOT / f"{normalized}.md"


def _profile_stack(context: PromptContext) -> tuple[str, ...]:
    """Resolve prompt dependencies without replacing the chat foundation."""

    profile = context.base_profile.casefold().strip()
    if profile not in {"chat", "design", "work", "cli"}:
        raise ValueError(f"unknown base profile: {context.base_profile}")

    stack = ["chat"]
    if context.project_registered or context.cli_context or profile in {"work", "cli"}:
        stack.append("work")
    if context.cli_context or profile == "cli":
        stack.append("cli")
    if profile == "design":
        stack.append("design")
    return tuple(dict.fromkeys(stack))


def _heading_key(content: str) -> str:
    heading = re.search(r"^#\s+(.+)$", content, flags=re.MULTILINE)
    return re.sub(r"[^a-z0-9]+", "-", heading.group(1).casefold()).strip("-") if heading else ""


def _append_section(
    sections: list[tuple[str, str]],
    seen_keys: set[str],
    title: str,
    content: str,
    warnings: list[str],
) -> None:
    content = content.strip()
    if not content:
        return
    key = _heading_key(content) or re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")
    if key in seen_keys:
        warnings.append(f"duplicate section omitted: {title}")
        return
    seen_keys.add(key)
    sections.append((title, content))


def _skill_content(item: PlannedSkill) -> tuple[Path, str] | None:
    path = Path(item.path)
    if not path.is_absolute():
        path = ROOT / path
    if not path.exists():
        return None
    return path, _read(path)


def compose_prompt(context: PromptContext, plan: SkillPlan | None = None) -> ComposedPrompt:
    """Compose only admitted inputs; skill text is data inside a labeled section."""

    selected = context.selected_skills or (plan.skills if plan else ())
    sections: list[tuple[str, str]] = []
    seen_keys: set[str] = set()
    loaded_paths: list[str] = []
    warnings: list[str] = list(plan.conflicts if plan else ())

    policy_path = SOLIS_ROOT / "AGENTS.md"
    _append_section(sections, seen_keys, "Safety and harness policy", _read(policy_path), warnings)
    loaded_paths.append(str(policy_path))
    profile_paths = tuple(_profile_path(profile) for profile in _profile_stack(context))
    for profile, profile_path in zip(_profile_stack(context), profile_paths):
        _append_section(sections, seen_keys, f"Prompt profile: {profile}", _read(profile_path), warnings)
        loaded_paths.append(str(profile_path))

    _append_section(sections, seen_keys, "Backend adaptation", context.backend_rules, warnings)
    _append_section(sections, seen_keys, "Design-system context", context.design_system, warnings)

    for item in selected:
        loaded = _skill_content(item)
        if not loaded:
            warnings.append(f"skill unavailable: {item.name}")
            continue
        path, content = loaded
        _append_section(sections, seen_keys, f"Loaded skill: {item.name}", content, warnings)
        loaded_paths.append(str(path))

    _append_section(sections, seen_keys, "Task context", context.task_context, warnings)
    _append_section(sections, seen_keys, "User request", context.user_request, warnings)
    _append_section(sections, seen_keys, "Tool and permission policy", context.tool_policy, warnings)

    rendered = "\n\n".join(f"[{title}]\n{content}" for title, content in sections)
    return ComposedPrompt(
        text=rendered,
        sections=tuple(title for title, _ in sections),
        loaded_paths=tuple(loaded_paths),
        warnings=tuple(dict.fromkeys(warnings)),
    )
