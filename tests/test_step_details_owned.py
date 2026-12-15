# SPDX-License-Identifier: Apache-2.0
"""This package owns ``step_details``, the shape of a step's optional ``details`` (#173).

The packaged result schema used to reference livingproof-evaluator's ``defs.schema.json``
for it. It now carries a local definition with the same shape, so the result schema needs no
schema from the generic contract at all.
"""

from __future__ import annotations

import copy
import json

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry
from referencing.exceptions import Unretrievable

from livingproof_evaluator_scenario.schemas import scenario_schema, scenario_schemas

DETAILS = {"observed": 0.62, "threshold": 0.5, "margin": 0.12, "unit": "m"}
PAYLOAD = {
    "trial_id": "trial-01",
    "steps": [{"id": "stay-upright", "verdict": "PASS", "summary": "upright", "details": DETAILS}],
}


def _refuse(uri: str):
    raise Unretrievable(f"the result schema must not need {uri}")


def _self_contained() -> Draft202012Validator:
    """The packaged result schema with no other schema retrievable."""
    return Draft202012Validator(scenario_schema("result"), registry=Registry(retrieve=_refuse))


def _refs(value: object) -> list[str]:
    if isinstance(value, dict):
        own = [value["$ref"]] if isinstance(value.get("$ref"), str) else []
        return own + [ref for child in value.values() for ref in _refs(child)]
    if isinstance(value, list):
        return [ref for child in value for ref in _refs(child)]
    return []


def test_the_packaged_schemas_reference_nothing_outside_themselves():
    for document in scenario_schemas().values():
        for ref in _refs(document):
            assert ref.startswith("#/$defs/"), ref
    assert "step_details" in scenario_schema("result")["$defs"]
    assert "livingproof-evaluator/schema/defs.schema.json" not in json.dumps(scenario_schemas())


def test_step_details_validate_with_no_contract_schema_available():
    assert list(_self_contained().iter_errors(PAYLOAD)) == []
    without = copy.deepcopy(PAYLOAD)
    del without["steps"][0]["details"]
    assert list(_self_contained().iter_errors(without)) == []


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.pop("unit"),
        lambda d: d.pop("observed"),
        lambda d: d.update(unit=""),
        lambda d: d.update(margin="0.12"),
        lambda d: d.update(observed=None),
        lambda d: d.update(time="1.0"),
        lambda d: d.update(unknown=1.0),
    ],
)
def test_bad_step_details_are_refused_by_the_local_definition(mutate):
    bad = copy.deepcopy(PAYLOAD)
    mutate(bad["steps"][0]["details"])
    errors = list(_self_contained().iter_errors(bad))
    assert errors
    assert all(list(error.absolute_path)[:3] == ["steps", 0, "details"] for error in errors)


def test_step_details_with_time_alone_or_alongside_scalar_are_valid():
    with_time = copy.deepcopy(PAYLOAD)
    with_time["steps"][0]["details"]["time"] = 1.0
    assert list(_self_contained().iter_errors(with_time)) == []
    time_only = copy.deepcopy(PAYLOAD)
    time_only["steps"][0]["details"] = {"time": 1.0}
    assert list(_self_contained().iter_errors(time_only)) == []
