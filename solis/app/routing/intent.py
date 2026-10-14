"""Deterministic request-to-intent analysis for skill discovery."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class TaskIntent:
    domain: str
    goal: str
    inputs: list[str] = field(default_factory=list)
    requested_outputs: list[str] = field(default_factory=list)
    constraints: list[str] = field(default_factory=list)
    explicit_skills: list[str] = field(default_factory=list)
    requires_research: bool = False
    multiple_skills: bool = False
    cli_context: bool = False
    confidence: float = 0.0


_DOMAIN_PATTERNS: dict[str, tuple[str, ...]] = {
    "design": ("design", "ui", "ux", "wireframe", "prototype", "landing", "page", "디자인", "화면", "컴포넌트", "랜딩", "페이지"),
    "document": ("document", "docx", "report", "proposal", "문서", "보고서", "제안서"),
    "presentation": ("presentation", "slides", "slide deck", "pptx", "deck", "발표", "슬라이드"),
    "spreadsheet": ("spreadsheet", "xlsx", "csv", "table", "formula", "스프레드시트", "엑셀"),
    "pdf": ("pdf", "fillable", "acrobat", "페이지", "pdf 파일"),
    "code": ("code", "implement", "refactor", "debug", "test", "구현", "리팩터", "코드", "버그"),
    "research": ("research", "investigate", "look up", "search", "verify", "조사", "검색", "확인"),
    "agent": ("agent", "workflow", "skill", "tool", "mcp", "에이전트", "워크플로", "스킬"),
}

_GOAL_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("create_design_system", ("design system", "component library", "ui kit", "디자인 시스템", "컴포넌트 라이브러리")),
    ("create_artifact", ("artifact", "prototype", "프로토타입", "아티팩트")),
    ("handoff", ("handoff", "hand off", "넘겨", "전달", "코드로")),
    ("write_document", ("write a document", "draft", "report", "문서 작성", "보고서 작성")),
    ("create_presentation", ("presentation", "slide deck", "pptx", "발표 자료", "슬라이드")),
    ("analyze_data", ("analyze", "analysis", "spreadsheet", "csv", "분석", "데이터")),
    ("research_topic", ("research", "investigate", "look up", "verify", "조사", "찾아", "검증")),
    ("implement_change", ("implement", "build", "create", "fix", "refactor", "구현", "만들", "수정")),
    ("review", ("review", "audit", "inspect", "검토", "리뷰", "감사")),
)

_OUTPUT_PATTERNS: dict[str, tuple[str, ...]] = {
    "design_system": ("design system", "component library", "ui kit", "디자인 시스템"),
    "artifact": ("artifact", "prototype", "아티팩트", "프로토타입"),
    "document": ("document", "docx", "report", "문서", "보고서"),
    "presentation": ("presentation", "slides", "pptx", "deck", "발표 자료"),
    "spreadsheet": ("spreadsheet", "xlsx", "csv", "table", "스프레드시트"),
    "pdf": ("pdf", "내보내", "export"),
    "code": ("code", "implementation", "patch", "코드", "구현", "수정"),
    "plan": ("plan", "roadmap", "계획", "플랜"),
}

_CLI_CONTEXT_TERMS = (
    "cli", "command line", "terminal", "repository", "repo",
    "코드 저장소", "터미널", "명령줄",
)


def _contains(text: str, phrases: tuple[str, ...]) -> bool:
    return any(phrase in text for phrase in phrases)


def _file_inputs(files: list[str] | tuple[str, ...]) -> list[str]:
    return [Path(item).suffix.lower().lstrip(".") for item in files if Path(item).suffix]


def _explicit_skills(text: str, names: set[str], explicit: list[str] | tuple[str, ...]) -> list[str]:
    found = list(dict.fromkeys(explicit))
    for candidate in names:
        if re.search(rf"(?:/{re.escape(candidate)}|(?<![A-Za-z0-9_-]){re.escape(candidate)})(?![A-Za-z0-9_-])", text.casefold()):
            if candidate not in found:
                found.append(candidate)
    return found


def analyze_request(
    text: str,
    *,
    files: list[str] | tuple[str, ...] = (),
    project_files: list[str] | tuple[str, ...] = (),
    available_skills: set[str] | None = None,
    explicit_skills: list[str] | tuple[str, ...] = (),
) -> TaskIntent:
    """Extract task intent without loading or executing any skill."""

    normalized = text.casefold().strip()
    all_files = list(files) + list(project_files)
    extensions = _file_inputs(all_files)
    domain_scores = {domain: sum(normalized.count(term) for term in terms) for domain, terms in _DOMAIN_PATTERNS.items()}
    for extension in extensions:
        for domain in ("document", "presentation", "spreadsheet", "pdf", "code"):
            if extension in {"docx", "md", "txt"} and domain == "document":
                domain_scores[domain] += 1
            if extension in {"pptx"} and domain == "presentation":
                domain_scores[domain] += 1
            if extension in {"xlsx", "csv", "tsv"} and domain == "spreadsheet":
                domain_scores[domain] += 1
            if extension == "pdf" and domain == "pdf":
                domain_scores[domain] += 1
            if extension in {"py", "js", "ts", "tsx", "jsx", "java", "go", "rb", "cs", "php"} and domain == "code":
                domain_scores[domain] += 1
    domain = max(domain_scores, key=domain_scores.get) if any(domain_scores.values()) else "general"

    goal = "answer"
    for candidate, phrases in _GOAL_PATTERNS:
        if _contains(normalized, phrases):
            goal = candidate
            break

    outputs = [name for name, phrases in _OUTPUT_PATTERNS.items() if _contains(normalized, phrases)]
    if not outputs and extensions:
        extension_outputs = {"docx": "document", "pptx": "presentation", "xlsx": "spreadsheet", "csv": "spreadsheet", "pdf": "pdf"}
        outputs = list(dict.fromkeys(extension_outputs[item] for item in extensions if item in extension_outputs))
    inputs = list(dict.fromkeys(extensions + [Path(item).name for item in files]))

    constraint_lines = []
    for sentence in re.split(r"(?<=[.!?。！？])\s+|\n+", text):
        lowered = sentence.casefold()
        if any(marker in lowered for marker in ("must", "only", "without", "do not", "don't", "필수", "오직", "없이", "하지 마")):
            constraint_lines.append(sentence.strip())

    skills = _explicit_skills(normalized, {name.casefold() for name in (available_skills or set())}, list(explicit_skills))
    needs_research = _contains(normalized, _DOMAIN_PATTERNS["research"]) or any(
        item in normalized for item in ("latest", "current", "source", "citation", "최신", "출처")
    )
    cli_context = any(term in normalized for term in _CLI_CONTEXT_TERMS)
    signal_count = sum(1 for value in domain_scores.values() if value > 0) + bool(goal != "answer") + bool(outputs)
    confidence = min(0.99, 0.45 + signal_count * 0.08)
    return TaskIntent(
        domain=domain,
        goal=goal,
        inputs=inputs,
        requested_outputs=list(dict.fromkeys(outputs)),
        constraints=constraint_lines,
        explicit_skills=skills,
        requires_research=needs_research,
        multiple_skills=len(skills) > 1 or len(outputs) > 1,
        cli_context=cli_context,
        confidence=round(confidence, 2),
    )
