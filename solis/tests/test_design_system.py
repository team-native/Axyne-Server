from pathlib import Path
import tempfile

from app.runtime.design_system import discover_design_systems, resolve_design_system


def test_bundled_design_systems_are_discoverable():
    names = {item.name for item in discover_design_systems()}
    assert {"design", "design-system"} <= names


def test_project_system_has_precedence_and_loads_tokens():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        system = root / "brand" / "project"
        system.mkdir(parents=True)
        (system / "design-system.json").write_text('{"title":"Brand System"}', encoding="utf-8")
        (system / "README.md").write_text("Use the brand tokens.", encoding="utf-8")
        (system / "tokens.json").write_text('{"color":{"tokens":[]}}', encoding="utf-8")
        result = resolve_design_system(requested="Brand System", project_root=root)
        assert result is not None
        assert result.name == "Brand System"
        assert result.kind == "project"
        assert result.tokens == {"color": {"tokens": []}}
        assert "Brand System" in result.as_prompt_context()


def test_missing_requested_system_is_reported():
    result = resolve_design_system(requested="missing")
    assert result is None
