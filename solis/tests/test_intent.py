from app.routing.intent import analyze_request


def test_design_system_request_is_structured():
    intent = analyze_request("브랜드용 디자인 시스템과 컴포넌트 라이브러리 만들어줘")
    assert intent.domain == "design"
    assert intent.goal == "create_design_system"
    assert "design_system" in intent.requested_outputs
    assert intent.confidence > 0.5


def test_files_and_research_signals_are_detected():
    intent = analyze_request("최신 자료를 조사해서 보고서를 docx로 작성해줘", files=["notes.txt"])
    assert intent.domain in {"document", "research"}
    assert intent.goal in {"write_document", "research_topic"}
    assert intent.requires_research is True
    assert "document" in intent.requested_outputs
    assert "txt" in intent.inputs


def test_explicit_skill_has_priority_as_signal():
    intent = analyze_request("/concepts로 MCP tool loop를 검토해줘", available_skills={"concepts"})
    assert intent.explicit_skills == ["concepts"]
    assert intent.domain == "agent"


def test_cli_context_is_detected_separately_from_design_domain():
    intent = analyze_request("CLI에서 디자인 시스템 만들어줘")
    assert intent.domain == "design"
    assert intent.cli_context
