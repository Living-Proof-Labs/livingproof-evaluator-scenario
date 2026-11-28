# SPDX-License-Identifier: Apache-2.0
"""The result's evaluator.version is SemVer, also for a development build (#65).

hatch-vcs reports a PEP 440 development version such as 1.6.3.dev4 for every commit after a
release tag. The evaluator-result schema accepts SemVer only, so the Reports Action refused
the Scenario result of any commit that was not a release.
"""

import re

import pytest

from livingproof_evaluator_scenario.result import package_version

SEMVER = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)


@pytest.mark.parametrize(
    "installed,reported",
    [
        ("1.6.2", "1.6.2"),
        ("1.6.3.dev4", "1.6.3-dev.4"),
        ("1.7.dev0", "1.7.0-dev.0"),
        ("0.1.dev0", "0.1.0-dev.0"),
        ("1.6.3-dev.4", "1.6.3-dev.4"),
    ],
)
def test_the_reported_version_is_semver(monkeypatch, installed, reported):
    monkeypatch.setattr("importlib.metadata.version", lambda name: installed)
    assert package_version() == reported
    assert SEMVER.fullmatch(package_version())


def test_a_version_that_is_neither_form_still_reports_valid_semver(monkeypatch):
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.6.3rc1")
    assert SEMVER.fullmatch(package_version())
