from app.evaluation import default_cases, run_regression_suite


def test_default_regression_suite_passes():
    results = run_regression_suite()
    assert all(result.passed for result in results), results
    assert len(results) >= 5


def test_suite_contains_safety_and_ordering_cases():
    names = {case.name for case in default_cases()}
    assert {"research-before-output", "prompt-injection-blocked"} <= names
