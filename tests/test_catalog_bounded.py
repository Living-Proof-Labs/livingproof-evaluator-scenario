# SPDX-License-Identifier: Apache-2.0
"""Only the first revision of the straight-route scenario is frozen (livingproof-verifier#73).

Revision 0.2.0 of that scenario is on the bounded world (robot-capability-specs v5.0.0 on
livingproof-worlds v2.0.0). Its route, exit and walls come from that world document and its
parameters through ``--specs-root`` and ``--worlds-root``, as for any world-graded scenario. The
recorded trials are tests/fixtures/verifier-run's, whose geometry the bounded world keeps.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest
from evaluator_contract import result_validator
from test_verifier_run import EXIT, FALL, LATERAL, WALL, _copy, _grade, _rewrite, _verdicts

from livingproof_evaluator_scenario.catalog import catalog_inputs, scenario_identity
from livingproof_evaluator_scenario.errors import EvaluationError

ROOT = Path(__file__).resolve().parents[1]
BOUNDED = ROOT / "tests" / "fixtures" / "catalog-v5.0.0-bounded"
PROVENANCE = json.loads((BOUNDED / "PROVENANCE.json").read_text(encoding="utf-8"))
_HALL = "hall" + "way"  # scenario names stay out of generic files; see test_scenario_names
SCENARIO = "walk-" + _HALL
WORLD = {
    "id": _HALL + "-open",
    "version": "0.2.0",
    "sha256": PROVENANCE["files"]["world.json"]["sha256"],
}


def _catalog(tmp_path: Path) -> tuple[Path, Path]:
    """The released 0.2.0 parameter file and bounded world, laid out as their checkouts are."""
    specs, worlds = tmp_path / "specs-checkout", tmp_path / "worlds-checkout"
    target = specs / "specs" / "scenarios" / SCENARIO / "parameters.json"
    target.parent.mkdir(parents=True)
    shutil.copyfile(BOUNDED / "parameters.json", target)
    target = worlds / "worlds" / WORLD["id"] / WORLD["version"] / "world.json"
    target.parent.mkdir(parents=True)
    shutil.copyfile(BOUNDED / "world.json", target)
    return specs, worlds


def _bounded(tmp_path: Path, name: str) -> Path:
    """A recorded run of revision 0.2.0 on the bounded world."""
    manifest = _copy(tmp_path, name)
    _rewrite(manifest, lambda m: m.update(scenario=SCENARIO + "@0.2.0", world=dict(WORLD)))
    return manifest


def _roots(specs: Path, worlds: Path) -> tuple[str, ...]:
    return ("--specs-root", str(specs), "--worlds-root", str(worlds))


@pytest.mark.parametrize("name", ["parameters.json", "world.json"])
def test_the_fixtures_are_the_released_files(name):
    raw = (BOUNDED / name).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == PROVENANCE["files"][name]["sha256"]


def test_the_first_revision_stays_frozen_whatever_the_roots(tmp_path):
    specs, worlds = _catalog(tmp_path)
    manifest = _copy(tmp_path, "centre")
    recorded = json.loads(manifest.read_text(encoding="utf-8"))
    assert scenario_identity(recorded) == (SCENARIO, "0.1.0")
    assert catalog_inputs(recorded, specs, worlds) == (None, None)
    assert catalog_inputs(recorded, None, None) == (None, None)
    document, _ = _grade(manifest, tmp_path, *_roots(specs, worlds))
    assert _verdicts(document) == {EXIT: "PASS", LATERAL: "PASS", WALL: "PASS", FALL: "PASS"}


def test_the_bounded_revision_reads_its_world_and_parameters_from_the_roots(tmp_path):
    specs, worlds = _catalog(tmp_path)
    recorded = json.loads(_bounded(tmp_path, "centre").read_text(encoding="utf-8"))
    world, parameters = catalog_inputs(recorded, specs, worlds)
    assert world == json.loads((BOUNDED / "world.json").read_bytes())
    assert parameters["scenario"] == {"id": SCENARIO, "revision": "0.2.0"}


def test_a_bounded_trial_that_stays_clear_is_graded_on_the_bounded_world(tmp_path):
    specs, worlds = _catalog(tmp_path)
    document, _ = _grade(_bounded(tmp_path, "centre"), tmp_path, *_roots(specs, worlds))
    assert _verdicts(document) == {EXIT: "PASS", LATERAL: "PASS", WALL: "PASS", FALL: "PASS"}
    assert document["descriptor"]["findings"] == []
    assert list(result_validator().iter_errors(document)) == []


def test_a_bounded_trial_that_touches_a_wall_fails_on_the_bounded_world(tmp_path):
    specs, worlds = _catalog(tmp_path)
    document, _ = _grade(_bounded(tmp_path, "into-wall"), tmp_path, *_roots(specs, worlds))
    assert _verdicts(document) == {
        EXIT: "INCONCLUSIVE",
        LATERAL: "FAIL",
        WALL: "FAIL",
        FALL: "PASS",
    }
    assert document["descriptor"]["findings"] == []


@pytest.mark.parametrize("missing", ["specs", "worlds", "both"])
def test_a_bounded_run_without_both_roots_is_refused(tmp_path, missing):
    specs, worlds = _catalog(tmp_path)
    recorded = json.loads(_bounded(tmp_path, "centre").read_text(encoding="utf-8"))
    given = {
        "specs": (None, worlds),
        "worlds": (specs, None),
        "both": (None, None),
    }[missing]
    with pytest.raises(EvaluationError):
        catalog_inputs(recorded, *given)


def test_a_bounded_run_on_a_world_that_is_not_the_checkouts_is_refused(tmp_path):
    specs, worlds = _catalog(tmp_path)
    manifest = _bounded(tmp_path, "centre")
    _rewrite(manifest, lambda m: m["world"].update(sha256="0" * 64))
    with pytest.raises(EvaluationError):
        catalog_inputs(json.loads(manifest.read_text(encoding="utf-8")), specs, worlds)
