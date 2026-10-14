"""Execution-context assembly and runtime orchestration."""

from .design_system import (
    DesignSystemCandidate,
    DesignSystemContext,
    discover_design_systems,
    resolve_design_system,
)
from .capabilities import Capability, CapabilityPlan, plan_capabilities

__all__ = [
    "DesignSystemCandidate",
    "DesignSystemContext",
    "discover_design_systems",
    "resolve_design_system",
    "Capability",
    "CapabilityPlan",
    "plan_capabilities",
    "ExecutionContext",
    "ExecutionPreparation",
    "prepare_execution",
]


def __getattr__(name: str):
    if name in {"ExecutionContext", "ExecutionPreparation", "prepare_execution"}:
        from .execution import ExecutionContext, ExecutionPreparation, prepare_execution

        return {
            "ExecutionContext": ExecutionContext,
            "ExecutionPreparation": ExecutionPreparation,
            "prepare_execution": prepare_execution,
        }[name]
    raise AttributeError(name)
