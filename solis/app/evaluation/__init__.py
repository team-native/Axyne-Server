"""Scenario-based regression evaluation for the Solis runtime."""

from .scenarios import EvaluationCase, EvaluationResult, default_cases, run_regression_suite

__all__ = ["EvaluationCase", "EvaluationResult", "default_cases", "run_regression_suite"]
