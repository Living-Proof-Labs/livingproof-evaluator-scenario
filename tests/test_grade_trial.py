# SPDX-License-Identifier: Apache-2.0
"""A trial's outcome from its step verdicts: FAIL outranks INCONCLUSIVE, which outranks PASS.

A failure that was observed is a fail even beside a step that could not be graded. The order is
livingproof-verifier's run verdict order (``_aggregate_verdict``).
"""

import pytest

from livingproof_evaluator_scenario.result import grade_trial


def _steps(*verdicts):
    return [{"id": f"step-{i}", "verdict": v, "summary": "s"} for i, v in enumerate(verdicts)]


@pytest.mark.parametrize(
    ("verdicts", "grade"),
    [
        (("PASS", "PASS"), "PASS"),
        (("PASS", "FAIL"), "FAIL"),
        (("PASS", "INCONCLUSIVE"), "INCONCLUSIVE"),
        (("FAIL", "INCONCLUSIVE"), "FAIL"),
        (("INCONCLUSIVE", "FAIL", "PASS"), "FAIL"),
        (("PASS", "NOT_EVALUATED"), "INCONCLUSIVE"),
        (("FAIL", "NOT_EVALUATED"), "FAIL"),
        ((), "INCONCLUSIVE"),
    ],
)
def test_an_observed_failure_outranks_an_inconclusive_step(verdicts, grade):
    assert grade_trial(_steps(*verdicts)) == grade
