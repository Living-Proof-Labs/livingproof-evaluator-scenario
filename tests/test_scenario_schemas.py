# SPDX-License-Identifier: Apache-2.0
"""This package owns the scenario request and result schemas (#166).

They ship as package data, are read through importlib.resources, and carry this repository's own
identifiers. Nothing here reads a scenario shape from livingproof-evaluator: the shared schema
checks the envelope, with the scenario payload an open object (the shape livingproof-evaluator#185
gives it), and this package's schema checks the payload. Each test runs against an installed
contract package whose ``schema/scenario/`` is gone or refuses everything, as it will be once
livingproof-evaluator drops those files.
"""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest
from evaluator_contract import (
    OPEN_PAYLOAD,
    SCHEMA_ID_PREFIX,
    _retrieve,
    envelope_validator,
    request_validator,
    result_validator,
    scenario_validator,
)

from livingproof_evaluator_scenario.result import write_run
from livingproof_evaluator_scenario.schemas import SCHEMA_ROOT, scenario_schema, scenario_schemas

FIXTURES = Path(__file__).parent / "fixtures"
MANIFEST = FIXTURES / "run-43159586597" / "playground" / "manifest.json"
WHEN = "2026-11-12T05:11:41Z"
LIMITS = {"time_limit": 27.0, "lateral_limit": 0.49, "half_width": 0.75, "fall_height": 0.5}
OWN_PREFIX = "https://github.com/Living-Proof-Labs/livingproof-evaluator-scenario/schema/"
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


@pytest.fixture(params=["removed", "refuses-everything"])
def contract_without_scenario(request, monkeypatch, tmp_path):
    """A copy of the installed contract schemas whose scenario files are gone or refuse all."""
    import livingproof_evaluator_schema as package

    root = _contract_copy(Path(str(package.SCHEMA_ROOT)), tmp_path / "schema", request.param)
    monkeypatch.setattr(package, "SCHEMA_ROOT", root)


def _contract_copy(source: Path, root: Path, mode: str) -> Path:
    """Copy the contract schemas, then remove ``scenario/`` (it may already be gone) or
    replace it with schemas that refuse everything."""
    shutil.copytree(source, root)
    shutil.rmtree(root / "scenario", ignore_errors=True)
    if mode == "refuses-everything":
        (root / "scenario").mkdir()
        for name in ("request", "result"):
            (root / "scenario" / f"{name}.schema.json").write_text("false")
    return root


@pytest.mark.parametrize("mode", ["removed", "refuses-everything"])
def test_the_contract_copy_works_once_the_contract_has_no_scenario_schemas(tmp_path, mode):
    """livingproof-evaluator#185 drops ``schema/scenario/``; the fixture must not depend on it."""
    source = tmp_path / "generic"
    source.mkdir()
    (source / "evaluator-result.schema.json").write_text("{}")
    root = _contract_copy(source, tmp_path / "schema", mode)
    assert (root / "evaluator-result.schema.json").is_file()
    assert (root / "scenario").is_dir() is (mode == "refuses-everything")


def _results(out: Path) -> list[dict]:
    write_run(MANIFEST, LIMITS, out, started_at=WHEN, completed_at=WHEN)
    documents = [json.loads(path.read_text()) for path in sorted(out.glob("*-seed-*.json"))]
    assert documents
    for document in documents:
        # A development build reports a version the envelope refuses; the shape is checked here.
        document["evaluator"]["version"] = "1.2.0"
        document["descriptor"]["version"] = "1.2.0"
    return documents


def test_both_schemas_are_package_data_under_this_repositorys_identifiers():
    assert sorted(p.name for p in SCHEMA_ROOT.iterdir()) == [
        "request.schema.json",
        "result.schema.json",
    ]
    assert scenario_schema("request")["title"] == "Scenario evaluator request payload"
    assert scenario_schema("result")["title"] == "Scenario evaluator result payload"
    assert sorted(scenario_schemas()) == [
        f"{OWN_PREFIX}request.schema.json",
        f"{OWN_PREFIX}result.schema.json",
    ]
    with pytest.raises(ValueError, match="no scenario schema"):
        scenario_schema("integrity")


def test_the_old_contract_identifiers_never_resolve_to_a_scenario_shape():
    # Neither the contract package's files nor this package's copies stand behind them.
    for name in ("request", "result"):
        resolved = _retrieve(f"{SCHEMA_ID_PREFIX}scenario/{name}.schema.json").contents
        assert resolved == OPEN_PAYLOAD
        assert resolved not in scenario_schemas().values()


def test_results_validate_without_the_contracts_scenario_schema(
    contract_without_scenario, tmp_path
):
    for document in _results(tmp_path / "out"):
        assert list(envelope_validator().iter_errors(document)) == []
        assert list(scenario_validator("result").iter_errors(document["scenario"])) == []
        assert list(result_validator().iter_errors(document)) == []


def test_the_payload_is_checked_by_this_packages_schema_only(contract_without_scenario, tmp_path):
    broken = copy.deepcopy(_results(tmp_path / "out")[0])
    broken["scenario"]["steps"][0]["verdict"] = "MAYBE"
    # The shared envelope leaves the payload open; this package's schema refuses it.
    assert list(envelope_validator().iter_errors(broken)) == []
    errors = list(result_validator().iter_errors(broken))
    assert errors
    assert all(list(error.absolute_path)[:2] == ["scenario", "steps"] for error in errors)
    # The envelope is still the shared schema's: a missing input list is refused there.
    del broken["inputs"]
    assert list(envelope_validator().iter_errors(broken))


def test_the_request_payload_is_checked_by_this_packages_schema(contract_without_scenario):
    payload = scenario_validator("request")
    assert list(payload.iter_errors(REQUEST)) == []
    unknown_but_observed = copy.deepcopy(REQUEST)
    unknown_but_observed["scenario"]["steps"][1]["observable"] = "base_pose"
    assert list(payload.iter_errors(unknown_but_observed))
    errors = list(request_validator().iter_errors({"scenario": unknown_but_observed}))
    assert any(list(error.absolute_path)[:1] == ["scenario"] for error in errors)
