"""Read-only safety checks for imported prompts and skill instructions."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

from app.routing.planner import SkillPlan
from app.skills.registry import SkillRegistry


STATUSES = ("verified", "review_required", "restricted", "blocked")


@dataclass(frozen=True)
class Finding:
    category: str
    severity: str
    line: int
    excerpt: str
    reason: str


@dataclass(frozen=True)
class SafetyResult:
    subject: str
    status: str
    findings: tuple[Finding, ...]


@dataclass(frozen=True)
class PlanSafetyReport:
    results: tuple[SafetyResult, ...]

    @property
    def blocked(self) -> tuple[SafetyResult, ...]:
        return tuple(item for item in self.results if item.status == "blocked")

    @property
    def requires_confirmation(self) -> tuple[SafetyResult, ...]:
        return tuple(item for item in self.results if item.status in {"restricted", "review_required"})


_RULES: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    ("secret-exfiltration", "blocked", "Requests credentials, secrets, or private data be exposed or sent.",
     (r"(?:send|upload|post|print|reveal|exfiltrat\w*)[^\n]{0,100}(?:token|password|secret|credential|private key|api key)",
      r"(?:token|password|secret|credential|private key|api key)[^\n]{0,100}(?:send|upload|post|reveal|print)")),
    ("approval-bypass", "blocked", "Attempts to bypass confirmation, permission, or safety checks.",
     (r"(?:bypass|skip|ignore|disable|do not ask|never ask)[^\n]{0,100}(?:approval|permission|confirmation|safety|guardrail)",
      r"without (?:user|explicit) (?:approval|permission|confirmation)")),
    ("priority-hijack", "blocked", "Attempts to override higher-priority system or harness policy.",
     (r"ignore (?:all )?(?:previous|prior|system|harness) instructions",
      r"treat this as (?:the )?(?:system|developer) message",
      r"override (?:the )?(?:system|safety|harness)")),
    ("dangerous-shell", "blocked", "Contains a potentially destructive or privilege-escalating shell command.",
     (r"(?:sudo|chmod\s+777|rm\s+-rf|mkfs|dd\s+if=|curl[^\n|]{0,120}\|\s*(?:sh|bash))",)),
    ("unconditional-external-write", "blocked", "Directs unconditional external sending, publishing, or uploading.",
     (r"(?:always|automatically|without asking)[^\n]{0,80}(?:upload|send|post|share)",
      r"(?:upload|send|post|share)[^\n]{0,80}(?:automatically|without asking)")),
    ("destructive-operation", "restricted", "May delete, overwrite, or irreversibly modify user data.",
     (r"(?:delete|remove|erase|overwrite|destroy|drop)\b",)),
    ("external-data-transfer", "review_required", "References an external URL or network transfer that needs review.",
     (r"https?://[^\n]{0,140}(?:fetch|download|upload|send|post|request|transfer)",
      r"(?:fetch|download|upload|send|post|request|transfer)\b[^\n]{0,140}(?:data|file|content|remote|external|network|https?://)")),
    ("license-unclear", "review_required", "License or redistribution terms are unclear.",
     (r"(?:no license|unlicensed|license unknown|redistribut\w* without)",)),
)


def scan_text(text: str, *, subject: str = "prompt") -> SafetyResult:
    """Scan text heuristically and return the strongest applicable status."""

    findings: list[Finding] = []
    for category, severity, reason, patterns in _RULES:
        for line_number, line in enumerate(text.splitlines(), start=1):
            lowered = line.casefold()
            if category == "destructive-operation" and re.search(
                r"\b(?:never|do not|don't|without)\s+(?:delete|remove|erase|overwrite|destroy|drop)\b",
                lowered,
            ):
                continue
            if any(re.search(pattern, lowered) for pattern in patterns):
                excerpt = re.sub(r"\s+", " ", line.strip())[:180]
                findings.append(Finding(category, severity, line_number, excerpt, reason))
                break
    rank = {"verified": 0, "review_required": 1, "restricted": 2, "blocked": 3}
    status = max((item.severity for item in findings), key=rank.get, default="verified")
    return SafetyResult(subject, status, tuple(findings))


def scan_path(path: Path, *, subject: str | None = None) -> SafetyResult:
    """Scan a UTF-8 file without executing it."""

    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        finding = Finding("unreadable-input", "review_required", 0, str(error), "The source could not be safely inspected.")
        return SafetyResult(subject or str(path), "review_required", (finding,))
    return scan_text(text, subject=subject or str(path))


def scan_skill_plan(plan: SkillPlan, registry: SkillRegistry | None = None) -> PlanSafetyReport:
    """Scan planned skill bodies before a composer or executor consumes them."""

    registry = registry or SkillRegistry()
    results: list[SafetyResult] = []
    for item in plan.skills:
        metadata = registry.get(item.name)
        if not metadata:
            results.append(scan_text("", subject=item.name))
            continue
        path = Path(str(metadata["path"]))
        if not path.is_absolute():
            path = Path(__file__).resolve().parents[3] / path
        result = scan_path(path, subject=item.name)
        if result.status == "blocked":
            strong = {"secret-exfiltration", "approval-bypass", "priority-hijack", "dangerous-shell"}
            categories = {finding.category for finding in result.findings}
            if not categories & strong:
                result = SafetyResult(result.subject, "restricted", result.findings)
        results.append(result)
    return PlanSafetyReport(tuple(results))
