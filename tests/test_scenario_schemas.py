# SPDX-License-Identifier: Apache-2.0
"""This package owns the scenario request and result schemas (#166).

They ship as package data and are read through importlib.resources. Nothing here reads a scenario
shape from livingproof-evaluator: each test below runs against an installed contract package whose
``schema/scenario/`` is gone or refuses everything, as it will once livingproof-evaluator drops
those files (livingproof-evaluator#185). The written results still validate against the generic
evaluator-result envelope from livingproof-evaluator.
"""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest
from evaluator_contract import result_validator, scenario_validator, validator

from livingproof_evaluator_scenario.result import write_run
from livingproof_evaluator_scenario.schemas import SCHEMA_ROOT, scenario_schema, scenario_schemas

FIXTURES = Path(__file__).parent / "fixtures"
MANIFEST = FIXTURES / "run-43159586597" / "playground" / "manifest.json"
WHEN = "2026-11-12T05:11:41Z"
LIMITS = {"time_limit": 27.0, "lateral_limit": 0.49, "half_width": 0.75, "fall_height": 0.5}
REQUEST = {
    "trial_id": "trial-01",
    "scenario": {
        "id": "example-scenario",
        "steps": [
            {
                "id": "exit",
                "text": "the robot exits",
                "known": True,
                "observable": "base_pose",
                "bound": True,
            },
            {"id": "dance", "text": "the robot dances", "known": False},
        ],
    },
    "binding": {"bound_observables": ["base_pose"]},
}


def _contract_without_scenario(monkeypatch, tmp_path, replacement=None):
    """Install a copy of the contract package's schemas whose scenario directory is changed.

    With no replacement the directory is removed. Otherwise each scenario file is replaced.
    """
    import livingproof_evaluator_schema as package

    root = tmp_path / "schema"
    shutil.copytree(str(package.SCHEMA_ROOT), root)
    shutil.rmtree(root / "scenario")
    if replacement is not None:
        (root / "scenario").mkdir()
        for name in ("request", "result"):
            (root / "scenario" / f"{name}.schema.json").write_text(json.dumps(replacement))
    monkeypatch.setattr(package, "SCHEMA_ROOT", root)


def _results(out: Path) -> list[dict]:
    write_run(MANIFEST, LIMITS, out, started_at=WHEN, completed_at=WHEN)
    documents = [json.loads(path.read_text()) for path in sorted(out.glob("*-seed-*.json"))]
    assert documents
    for document in documents:
        # A development build reports a version the envelope refuses; the shape is checked here.
        document["evaluator"]["version"] = "1.2.0"
        document["descriptor"]["version"] = "1.2.0"
    return documents


def test_both_schemas_are_package_data_read_through_importlib_resources():
    assert sorted(p.name for p in SCHEMA_ROOT.iterdir()) == [
        "request.schema.json",
        "result.schema.json",
    ]
    assert scenario_schema("request")["title"] == "Scenario evaluator request payload"
    assert scenario_schema("result")["title"] == "Scenario evaluator result payload"
    # The envelopes name the payloads by these identifiers.
    for document in scenario_schemas().values():
        assert document["$id"].endswith(
            ("/scenario/request.schema.json", "/scenario/result.schema.json")
        )
    with pytest.raises(ValueError, match="no scenario schema"):
        scenario_schema("integrity")


def test_results_validate_with_no_scenario_schema_in_the_contract_package(monkeypatch, tmp_path):
    _contract_without_scenario(monkeypatch, tmp_path)
    for document in _results(tmp_path / "out"):
        assert list(result_validator().iter_errors(document)) == []
        assert list(scenario_validator("result").iter_errors(document["scenario"])) == []


def test_the_envelope_checks_the_payload_against_this_packages_schema(monkeypatch, tmp_path):
    # The contract package's scenario files would accept anything; this package's copy decides.
    _contract_without_scenario(monkeypatch, tmp_path, replacement=True)
    broken = copy.deepcopy(_results(tmp_path / "out")[0])
    broken["scenario"]["steps"][0]["verdict"] = "MAYBE"
    assert list(result_validator().iter_errors(broken))
    assert list(scenario_validator("result").iter_errors(broken["scenario"]))


def test_the_request_payload_validates_against_this_packages_schema(monkeypatch, tmp_path):
    _contract_without_scenario(monkeypatch, tmp_path, replacement=True)
    request = scenario_validator("request")
    assert list(request.iter_errors(REQUEST)) == []
    unknown_but_observed = copy.deepcopy(REQUEST)
    unknown_but_observed["scenario"]["steps"][1]["observable"] = "base_pose"
    assert list(request.iter_errors(unknown_but_observed))
    envelope = validator("evaluator-request")
    assert any(
        "scenario" in list(e.absolute_path)
        for e in envelope.iter_errors({"scenario": unknown_but_observed})
    )
