# SPDX-License-Identifier: Apache-2.0
"""The evaluator contract comes from the installed livingproof-evaluator package (#116).

The descriptor and the results this evaluator writes are validated against the schemas the
installed package ships (``SCHEMA_ROOT``). No contract tree is copied into the repository and no
tag is fetched from GitHub. Each validating test blocks every outbound connection, so a change
that goes back to downloading the schemas fails here.
"""

from __future__ import annotations

import copy
import json
import shutil
import socket
import urllib.request
from pathlib import Path

import github_fetch
import pytest
from evaluator_contract import implementation_validator, result_validator

from livingproof_evaluator_scenario.result import write_run

ROOT = Path(__file__).resolve().parents[1]
DESCRIPTOR = ROOT / "livingproof-evaluator.json"
MANIFEST = Path(__file__).parent / "fixtures" / "run-43159586597" / "playground" / "manifest.json"
WHEN = "2026-11-12T05:11:41Z"
LIMITS = {"time_limit": 27.0, "lateral_limit": 0.49, "half_width": 0.75, "fall_height": 0.5}


@pytest.fixture
def offline(monkeypatch):
    """Refuse every network path, and report what was attempted."""
    attempts: list[str] = []

    def blocked(*args, **kwargs):
        attempts.append(repr(args[:1]))
        raise AssertionError("network access is blocked")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(urllib.request, "urlopen", blocked)
    monkeypatch.setattr(github_fetch, "fetch", blocked)
    return attempts


def _descriptor() -> dict:
    return json.loads(DESCRIPTOR.read_text(encoding="utf-8"))


def _results(out: Path) -> list[dict]:
    write_run(MANIFEST, LIMITS, out, started_at=WHEN, completed_at=WHEN)
    found = sorted(path for path in out.glob("*-seed-*.json"))
    assert found
    documents = [json.loads(path.read_text(encoding="utf-8")) for path in found]
    for document in documents:
        # A development build reports a version the schema does not accept; the shape is what is
        # checked here. The tests of the written result check the version itself.
        document["evaluator"]["version"] = "1.2.0"
        document["descriptor"]["version"] = "1.2.0"
    return documents


def test_the_shipped_descriptor_validates_against_the_installed_schema_offline(offline):
    descriptor = _descriptor()
    assert list(implementation_validator().iter_errors(descriptor)) == []
    assert list(implementation_validator().iter_errors({**descriptor, "note": "not in schema"}))
    other_major = {**descriptor, "result": "livingproof-evaluator-result/2.0.0"}
    assert list(implementation_validator().iter_errors(other_major))
    assert offline == []


def test_the_results_written_validate_against_the_installed_schema_offline(offline, tmp_path):
    documents = _results(tmp_path)
    for document in documents:
        assert list(result_validator().iter_errors(document)) == []
    broken = copy.deepcopy(documents[0])
    del broken["inputs"]
    assert list(result_validator().iter_errors(broken))
    assert offline == []


def test_references_between_schema_files_resolve_offline(offline):
    # The implementation schema refers to defs.schema.json by identifier.
    descriptor = {**_descriptor(), "id": "Not A Slug"}
    assert list(implementation_validator().iter_errors(descriptor))
    assert offline == []


def test_the_installed_package_decides_what_is_accepted(offline, monkeypatch, tmp_path):
    """Changing the installed contract changes what the tests accept."""
    import livingproof_evaluator_schema as package

    root = tmp_path / "schema"
    shutil.copytree(str(package.SCHEMA_ROOT), root)
    path = root / "implementation.schema.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    schema["properties"]["id"] = {"const": "only-this-id"}
    path.write_text(json.dumps(schema), encoding="utf-8")
    monkeypatch.setattr(package, "SCHEMA_ROOT", root)
    assert list(implementation_validator().iter_errors(_descriptor()))
    assert (
        list(implementation_validator().iter_errors({**_descriptor(), "id": "only-this-id"})) == []
    )


def test_no_evaluator_contract_tree_is_copied_into_the_repository():
    copies = sorted(
        path.name for path in (ROOT / "tests" / "fixtures").glob("livingproof-evaluator*")
    )
    assert copies == []
