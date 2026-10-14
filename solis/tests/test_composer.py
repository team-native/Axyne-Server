from app.prompts.composer import PromptContext, compose_prompt
from app.routing.planner import PlannedSkill, SkillPlan


def _plan(*items: PlannedSkill) -> SkillPlan:
    return SkillPlan(tuple(items), {}, (), ())


def test_composer_preserves_priority_order_and_provenance():
    item = PlannedSkill(
        "create-design-system",
        "solis/skills/design/create-design-system/SKILL.md",
        "prepare",
        "explicit user request",
        10.0,
    )
    result = compose_prompt(
        PromptContext(
            user_request="Create a design system.",
            base_profile="design",
            backend_rules="Use the runtime tool schema.",
        ),
        _plan(item),
    )
    assert result.sections[:3] == (
        "Safety and harness policy",
        "Prompt profile: chat",
        "Prompt profile: design",
    )
    assert "Backend adaptation" in result.sections
    assert "Loaded skill: create-design-system" in result.sections
    assert result.text.index("[Prompt profile: design]") < result.text.index("[Backend adaptation]")
    assert any(path.endswith("AGENTS.md") for path in result.loaded_paths)


def test_composer_rejects_unknown_profile():
    try:
        compose_prompt(PromptContext(user_request="Hi", base_profile="unknown"))
    except ValueError as error:
        assert "unknown base profile" in str(error)
    else:
        raise AssertionError("unknown profiles must be rejected")


def test_composer_marks_missing_skills_without_executing_them():
    missing = PlannedSkill("missing", "solis/skills/cli/missing/SKILL.md", "build", "test", 1.0)
    result = compose_prompt(PromptContext(user_request="Run task"), _plan(missing))
    assert "skill unavailable: missing" in result.warnings


def test_composer_adds_project_and_cli_dependencies_in_order():
    result = compose_prompt(
        PromptContext(user_request="Run a project task", base_profile="cli", project_registered=True)
    )
    assert result.sections[1:4] == (
        "Prompt profile: chat",
        "Prompt profile: work",
        "Prompt profile: cli",
    )


def test_design_adds_to_cli_dependency_stack():
    result = compose_prompt(
        PromptContext(user_request="Design in CLI", base_profile="design", cli_context=True)
    )
    assert result.sections[1:5] == (
        "Prompt profile: chat",
        "Prompt profile: work",
        "Prompt profile: cli",
        "Prompt profile: design",
    )
