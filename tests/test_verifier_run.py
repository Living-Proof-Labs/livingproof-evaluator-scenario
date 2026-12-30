# SPDX-License-Identifier: Apache-2.0
"""Grade a trial as livingproof-verifier records it (issue 206).

The fixtures under tests/fixtures/verifier-run are real livingproof-sim-mujoco trials in the shape
the verifier writes to trials/<name>/trial.json, with the manifest fields it records: scenario,
parameters, the world's id, version and sha256, and trial. If the record's shape and what this
evaluator reads drift apart, these steps stop being PASS or FAIL.
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest
from evaluator_contract import result_validator
from test_catalog_roots import CORNER, CORNER_WORLD, THROUGH, WORLD_BYTES, _catalog

from livingproof_evaluator_scenario import __main__ as cli
from livingproof_evaluator_scenario import verifier_run
from livingproof_evaluator_scenario.catalog import catalog_inputs, scenario_identity
from livingproof_evaluator_scenario.compat import parameters_document
from livingproof_evaluator_scenario.errors import EvaluationError

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "verifier-run"
WHEN = "2026-12-12T07:00:00Z"
BY_RULE = {c["fail_when"]: c["evaluator"] for c in parameters_document()["checks"]}
EXIT, LATERAL = BY_RULE["absent-or-greater-than-limit"], BY_RULE["greater-than-limit"]
WALL, FALL = BY_RULE["not-empty"], BY_RULE["less-than-limit"]
UNKNOWN_WORLD = "0" * 64


def _copy(tmp_path: Path, name: str) -> Path:
    """The recorded run (manifest and trials/) copied to a scratch directory; its manifest path."""
    run = tmp_path / "run"
    shutil.copytree(FIX / name, run)
    return run / "manifest.json"


def _rewrite(manifest_path: Path, mutate, trial=None) -> None:
    """Edit the manifest, and the trial file when given, keeping the recorded sha256 true."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    mutate(manifest)
    if trial is not None:
        path = manifest_path.parent / manifest["trial"]["path"]
        path.write_text(json.dumps(trial(json.loads(path.read_text(encoding="utf-8")))))
        manifest["trial"]["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")


def _grade(manifest_path: Path, tmp_path: Path, *extra: str):
    """The result the trial CLI writes for the manifest, and its path's directory."""
    out = tmp_path / "out"
    code = cli.main([str(manifest_path), "--out", str(out), "--started-at", WHEN, *extra])
    assert code == 0
    (path,) = [p for p in out.glob("*.json") if p.name != "thresholds.json"]
    return json.loads(path.read_text(encoding="utf-8")), out


def _steps(document: dict) -> dict[str, dict]:
    return {step["id"]: step for step in document["scenario"]["steps"]}


def _verdicts(document: dict) -> dict[str, str]:
    return {step: item["verdict"] for step, item in _steps(document).items()}


def test_a_recorded_trial_that_stays_clear_is_graded_with_real_values(tmp_path):
    document, out = _grade(_copy(tmp_path, "centre"), tmp_path)
    assert _verdicts(document) == {EXIT: "PASS", LATERAL: "PASS", WALL: "PASS", FALL: "PASS"}
    steps = _steps(document)
    assert steps[EXIT]["summary"] == "exit at 2.24 s <= 27.00 s (24.76 s spare)"
    assert steps[LATERAL]["summary"].startswith("lateral 0.00 m <= 0.49 m")
    # Floor contacts are recorded too. They are not wall contacts.
    assert steps[WALL]["summary"] == "no wall contact"
    assert steps[FALL]["summary"].startswith("base height 0.10 m >= 0.05 m")
    assert document["scenario"]["trial_id"] == "centre"
    assert document["descriptor"]["findings"] == []
    assert list(result_validator().iter_errors(document)) == []
    assert (out / "thresholds.json").is_file()


def test_a_recorded_trial_that_touches_a_wall_fails_where_it_did(tmp_path):
    document, _ = _grade(_copy(tmp_path, "into-wall"), tmp_path)
    steps = _steps(document)
    assert steps[WALL]["verdict"] == "FAIL"
    assert steps[WALL]["summary"].startswith("wall contact with wall-left at 0.68 s")
    assert steps[LATERAL]["verdict"] == "FAIL"
    assert steps[FALL]["verdict"] == "PASS"
    # It stops at 2.6 s, short of the exit and of the 27 s limit: no evidence either way.
    assert steps[EXIT]["verdict"] == "INCONCLUSIVE"
    assert "ends at 2.60 s, before the 27.00 s limit" in steps[EXIT]["summary"]
    findings = document["descriptor"]["findings"]
    assert len(findings) == 2
    assert any(steps[WALL]["title"] in f["text"] and "wall-left" in f["text"] for f in findings)
    assert any(steps[LATERAL]["title"] in f["text"] and "exceeds" in f["text"] for f in findings)
    assert list(result_validator().iter_errors(document)) == []


def test_the_limits_are_the_recorded_parameters_not_re_derived(tmp_path):
    manifest = _copy(tmp_path, "centre")
    _rewrite(
        manifest,
        lambda m: m["parameters"].update(time_limit=2.0, lateral_limit=-1.0, fall_height=0.5),
    )
    document, out = _grade(manifest, tmp_path)
    steps = _steps(document)
    assert steps[EXIT]["summary"] == "exit at 2.24 s > 2.00 s"
    assert steps[LATERAL]["summary"].startswith("lateral 0.00 m > -1.00 m")
    assert steps[FALL]["verdict"] == "FAIL"
    findings = document["descriptor"]["findings"]
    assert len(findings) == 3
    assert any(
        steps[EXIT]["title"] in f["text"] and "exit at 2.24 s exceeds 2.00 s" in f["text"]
        for f in findings
    )
    assert any(steps[FALL]["title"] in f["text"] and "below" in f["text"] for f in findings)
    assert list(result_validator().iter_errors(document)) == []
    written = json.loads((out / "thresholds.json").read_text(encoding="utf-8"))["limits"]
    assert written == {
        "exit_segment": 0.75,
        "fall_height": 0.5,
        "lateral_limit": -1.0,
        "time_limit": 2.0,
    }


def test_a_robot_that_does_not_fit_is_not_graded_against_a_negative_lateral_limit(tmp_path):
    manifest = _copy(tmp_path, "centre")
    _rewrite(
        manifest,
        lambda m: m["parameters"].update(
            fits_width=False, robot_width=1.45, lateral_limit=-0.005, exit_segment=0.75
        ),
    )
    document, _ = _grade(manifest, tmp_path)
    assert set(_verdicts(document).values()) == {"INCONCLUSIVE"}
    for step in document["scenario"]["steps"]:
        assert "does not fit" in step["summary"]
        assert "-0.0" not in step["summary"]
    (finding,) = document["descriptor"]["findings"]
    assert finding["tier"] == "verdict"
    assert finding["trial"] == "centre"
    assert "1.45 m plus 0.05 m of clearance" in finding["text"]
    assert "1.550 m, more than the 1.5 m clear width" in finding["text"]
    assert list(result_validator().iter_errors(document)) == []


def test_a_fits_width_that_is_not_a_boolean_is_refused(tmp_path):
    manifest = _copy(tmp_path, "centre")
    _rewrite(manifest, lambda m: m["parameters"].update(fits_width="false"))
    with pytest.raises(EvaluationError, match="fits_width must be true or false"):
        verifier_run.write_run(manifest, tmp_path / "out", started_at=WHEN, completed_at=WHEN)
    assert not (tmp_path / "out").exists()


def test_a_limit_the_record_does_not_give_leaves_its_step_not_evaluated(tmp_path):
    manifest = _copy(tmp_path, "centre")
    _rewrite(manifest, lambda m: m["parameters"].pop("lateral_limit"))
    document, out = _grade(manifest, tmp_path)
    steps = _steps(document)
    assert steps[LATERAL]["verdict"] == "NOT_EVALUATED"
    assert steps[LATERAL]["reason"] == "missing_threshold"
    assert steps[EXIT]["verdict"] == "PASS"
    written = json.loads((out / "thresholds.json").read_text(encoding="utf-8"))
    assert "lateral_limit" in written["missing"]
    assert list(result_validator().iter_errors(document)) == []


def test_a_thresholds_file_replaces_the_recorded_limits(tmp_path):
    manifest = _copy(tmp_path, "centre")
    thresholds = tmp_path / "thresholds.json"
    thresholds.write_text(
        json.dumps(
            {"time_limit": 1.0, "lateral_limit": 0.49, "half_width": 0.75, "fall_height": 0.05}
        )
    )
    document, _ = _grade(manifest, tmp_path, "--thresholds", str(thresholds))
    assert _steps(document)[EXIT]["summary"] == "exit at 2.24 s > 1.00 s"


def test_a_trial_file_that_is_not_the_recorded_one_is_refused(tmp_path):
    manifest = _copy(tmp_path, "centre")
    trial = manifest.parent / "trials" / "centre" / "trial.json"
    trial.write_text(trial.read_text(encoding="utf-8") + " ")
    with pytest.raises(EvaluationError, match="sha256 is not the one the manifest records"):
        verifier_run.write_run(manifest, tmp_path / "out", started_at=WHEN, completed_at=WHEN)
    assert not (tmp_path / "out").exists()


def test_a_trial_path_outside_the_run_is_refused(tmp_path):
    manifest = _copy(tmp_path, "centre")
    _rewrite(manifest, lambda m: m["trial"].update(path="../manifest.json"))
    with pytest.raises(EvaluationError, match="is not a file beside the manifest"):
        verifier_run.write_run(manifest, tmp_path / "out", started_at=WHEN, completed_at=WHEN)


def test_an_open_loop_trial_file_is_the_bare_list_of_observations(tmp_path):
    manifest = _copy(tmp_path, "centre")
    _rewrite(manifest, lambda m: None, trial=lambda document: document["observations"])
    document, _ = _grade(manifest, tmp_path)
    assert _verdicts(document) == {EXIT: "PASS", LATERAL: "PASS", WALL: "PASS", FALL: "PASS"}


def test_a_trial_the_verifier_recorded_as_error_is_not_graded(tmp_path):
    manifest = _copy(tmp_path, "centre")
    _rewrite(manifest, lambda m: m["trial"].update(outcome="ERROR"))
    document, _ = _grade(manifest, tmp_path)
    assert set(_verdicts(document).values()) == {"INCONCLUSIVE"}
    assert all(
        "recorded this trial as ERROR" in s["summary"] for s in document["scenario"]["steps"]
    )
    assert document["descriptor"]["findings"] == []


def test_a_trial_with_no_observations_is_not_graded_as_a_clean_pass(tmp_path):
    manifest = _copy(tmp_path, "centre")
    _rewrite(manifest, lambda m: None, trial=lambda d: {**d, "observations": []})
    document, _ = _grade(manifest, tmp_path)
    assert set(_verdicts(document).values()) == {"INCONCLUSIVE"}
    assert document["descriptor"]["findings"] == []


def test_an_observation_without_a_base_pose_leaves_the_base_steps_inconclusive(tmp_path):
    def drop(trial):
        del trial["observations"][5]["values"]["base_pose"]
        return trial

    manifest = _copy(tmp_path, "centre")
    _rewrite(manifest, lambda m: None, trial=drop)
    document, _ = _grade(manifest, tmp_path)
    assert _verdicts(document) == {
        EXIT: "INCONCLUSIVE",
        LATERAL: "INCONCLUSIVE",
        WALL: "PASS",
        FALL: "INCONCLUSIVE",
    }


def test_unreadable_contacts_leave_the_wall_step_inconclusive(tmp_path):
    def spoil(trial):
        trial["observations"][3]["values"]["contacts"] = [{"geom_a": "body"}]
        return trial

    manifest = _copy(tmp_path, "centre")
    _rewrite(manifest, lambda m: None, trial=spoil)
    document, _ = _grade(manifest, tmp_path)
    assert _steps(document)[WALL]["verdict"] == "INCONCLUSIVE"
    assert _steps(document)[EXIT]["verdict"] == "PASS"


def _drop_world_sha256(manifest):
    del manifest["world"]["sha256"]


@pytest.mark.parametrize(
    "change",
    [lambda m: m["world"].update(sha256=UNKNOWN_WORLD), _drop_world_sha256],
    ids=["another-sha256", "no-sha256"],
)
def test_an_untrusted_frozen_world_leaves_every_step_inconclusive_with_one_finding(
    tmp_path, change
):
    manifest = _copy(tmp_path, "into-wall")
    _rewrite(manifest, change)
    document, _ = _grade(manifest, tmp_path)
    assert _verdicts(document) == {
        EXIT: "INCONCLUSIVE",
        LATERAL: "INCONCLUSIVE",
        WALL: "INCONCLUSIVE",
        FALL: "INCONCLUSIVE",
    }
    assert all("not the scenario's world" in s["summary"] for s in document["scenario"]["steps"])
    (finding,) = document["descriptor"]["findings"]
    assert finding["tier"] == "verdict"
    assert finding["trial"] == "into-wall"
    assert "cannot be trusted" in finding["text"]
    assert list(result_validator().iter_errors(document)) == []


# into-wall ends at 2.60 s, one 0.02 s control period after the observation before it, and never
# crosses the exit. A limit its next observation (2.62 s) would come after is covered: FAIL. A limit
# at or past that next observation is not shown by the recording: INCONCLUSIVE.
@pytest.mark.parametrize(
    ("time_limit", "verdict"),
    [
        (2.59, "FAIL"),
        (2.60, "FAIL"),
        (2.605, "FAIL"),
        (2.61, "FAIL"),
        (2.619, "FAIL"),
        (2.62, "INCONCLUSIVE"),
        (2.63, "INCONCLUSIVE"),
        (27.0, "INCONCLUSIVE"),
    ],
)
def test_a_limit_between_observations_is_covered_by_the_sample_interval(
    tmp_path, time_limit, verdict
):
    manifest = _copy(tmp_path, "into-wall")
    _rewrite(manifest, lambda m: m["parameters"].update(time_limit=time_limit))
    document, _ = _grade(manifest, tmp_path)
    assert _steps(document)[EXIT]["verdict"] == verdict


def test_an_observation_whose_time_is_not_a_number_leaves_the_base_steps_inconclusive(tmp_path):
    def spoil(trial):
        trial["observations"][5]["time_s"] = "0.1"
        return trial

    manifest = _copy(tmp_path, "centre")
    _rewrite(manifest, lambda m: None, trial=spoil)
    document, _ = _grade(manifest, tmp_path)
    steps = _steps(document)
    for step in (EXIT, LATERAL, FALL):
        assert steps[step]["verdict"] == "INCONCLUSIVE"
        assert "no finite time_s" in steps[step]["summary"]
    assert list(result_validator().iter_errors(document)) == []


def _observation(time, contacts):
    position = [0.0, 0.0, 0.8]
    return {
        "step": round(time / 0.02),
        "time_s": time,
        "values": {"base_pose": {"position": position}, "contacts": contacts},
    }


def _contact(wall, depth=0.01):
    return {"geom_a": "body", "geom_b": wall, "depth": depth}


def test_wall_contacts_are_events_of_consecutive_observations_with_a_wall():
    walls = ("wall-left", "wall-right")
    observations = [
        _observation(0.0, [_contact("floor")]),
        _observation(0.1, [_contact("wall-left", 0.01), _contact("floor")]),
        _observation(0.2, [_contact("wall-left", 0.03)]),
        _observation(0.3, [_contact("wall-left", -0.001)]),  # inside the margin, not touching
        _observation(0.4, [_contact("wall-left", 0.02), _contact("wall-right", 0.0)]),
    ]
    rows = verifier_run.read_signals(observations, walls)["body_contact"].rows
    assert [(r["wall"], r["start"], r["end"], r["depth"]) for r in rows] == [
        ("wall-left", 0.1, 0.2, 0.03),
        ("wall-left", 0.4, 0.4, 0.02),
        ("wall-right", 0.4, 0.4, 0.0),
    ]


def test_the_walls_are_the_geometry_the_world_gives_the_wall_role():
    world = json.loads((CORNER / "world.json").read_text(encoding="utf-8"))
    assert verifier_run.wall_names(world, None) == (
        "wall-outer-first",
        "wall-outer-second",
        "wall-inner-first",
        "wall-inner-second",
    )
    assert verifier_run.wall_names({"id": "no-geometry"}, None) is None


def _corner_run(tmp_path: Path, contact_wall: str | None) -> Path:
    """A recorded walk-corner trial along the route, with its world's id, version and sha256."""
    observations = []
    time = 0.0
    for (x0, y0), (x1, y1) in zip(THROUGH, THROUGH[1:], strict=False):
        steps = max(1, round(max(abs(x1 - x0), abs(y1 - y0)) / 0.05))
        for i in range(steps):
            f = i / steps
            observation = _observation(time, [_contact(contact_wall)] if contact_wall else [])
            observation["values"]["base_pose"]["position"] = [
                x0 + (x1 - x0) * f,
                y0 + (y1 - y0) * f,
                0.8,
            ]
            observations.append(observation)
            time += 0.1
    run = tmp_path / "corner-run"
    (run / "trials" / "corner").mkdir(parents=True)
    trial = run / "trials" / "corner" / "trial.json"
    trial.write_text(json.dumps({"end": "time_limit", "observations": observations}))
    manifest = {
        "format": "livingproof-run-manifest/0.1",
        "scenario": "walk-corner@0.1.0",
        "world": {
            "id": CORNER_WORLD,
            "version": "0.1.0",
            "sha256": hashlib.sha256(WORLD_BYTES).hexdigest(),
        },
        "parameters": {
            "time_limit": 27.0,
            "lateral_limit": 0.49,
            "exit_segment": 0.75,
            "fall_height": 0.5,
            "fits_width": True,
        },
        "trial": {
            "name": "corner",
            "path": "trials/corner/trial.json",
            "sha256": hashlib.sha256(trial.read_bytes()).hexdigest(),
            "outcome": "PASS",
        },
    }
    path = run / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


def test_a_recorded_scenario_with_a_world_is_graded_on_that_world(tmp_path):
    specs, worlds = _catalog(tmp_path)
    clear = _corner_run(tmp_path, None)
    document, _ = _grade(clear, tmp_path, "--specs-root", str(specs), "--worlds-root", str(worlds))
    assert set(_verdicts(document).values()) == {"PASS"}
    assert "corner-turned" in _verdicts(document)
    (tmp_path / "out" / "corner.json").unlink()
    touching = tmp_path / "touching"
    touching.mkdir()
    walled = _corner_run(touching, "wall-inner-first")
    document, _ = _grade(walled, tmp_path, "--specs-root", str(specs), "--worlds-root", str(worlds))
    assert _steps(document)["corner-wall-contact"]["verdict"] == "FAIL"
    assert "wall-inner-first" in _steps(document)["corner-wall-contact"]["summary"]


def test_a_recorded_scenario_is_never_graded_on_the_straight_route_by_default(
    tmp_path, monkeypatch
):
    manifest = json.loads(_corner_run(tmp_path, None).read_text(encoding="utf-8"))
    assert scenario_identity(manifest) == ("walk-corner", "0.1.0")
    monkeypatch.setitem(sys.modules, "livingproof_worlds", None)
    with pytest.raises(EvaluationError, match="livingproof-worlds package is available"):
        catalog_inputs(manifest, None, None)
    _, worlds = _catalog(tmp_path)
    with pytest.raises(EvaluationError, match="livingproof-worlds package is available"):
        catalog_inputs(manifest, None, worlds)
    monkeypatch.undo()
    world, parameters = catalog_inputs(manifest, None, None)
    assert world is not None
    assert parameters is not None
    assert parameters["scenario"] == {"id": "walk-corner", "revision": "0.1.0"}


def test_a_recorded_world_digest_must_be_the_checkouts(tmp_path):
    specs, worlds = _catalog(tmp_path)
    manifest = copy.deepcopy(json.loads(_corner_run(tmp_path, None).read_text(encoding="utf-8")))
    manifest["world"]["sha256"] = UNKNOWN_WORLD
    with pytest.raises(EvaluationError, match="has sha256"):
        catalog_inputs(manifest, specs, worlds)


@pytest.mark.parametrize(
    ("time_limit", "printed"),
    [(2.605, "2.605"), (2.619, "2.619"), (2.61, "2.61"), (27.0, "27.00")],
)
def test_a_summary_prints_the_limit_that_was_graded(tmp_path, time_limit, printed):
    manifest = _copy(tmp_path, "into-wall")
    _rewrite(
        manifest,
        lambda m: m["parameters"].update(
            time_limit=time_limit, lateral_limit=0.4875, fall_height=0.0505
        ),
    )
    document, _ = _grade(manifest, tmp_path)
    steps = _steps(document)
    assert (
        steps[EXIT]["summary"].endswith(f" {printed} s")
        or f" {printed} s limit" in (steps[EXIT]["summary"])
    )
    assert " > 0.4875 m at " in steps[LATERAL]["summary"]
    assert " >= 0.0505 m, lowest at " in steps[FALL]["summary"]
