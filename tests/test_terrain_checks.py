# SPDX-License-Identifier: Apache-2.0
"""Scenario checks for livingproof-world/0.4 features (#258): contacts, crossings, landings, dwell.

World fixtures are the livingproof-worlds v2.3.0 `tests/fixtures/worlds-0.4/valid` documents,
copied byte for byte (Apache-2.0).
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest

from livingproof_evaluator_scenario import terrain, verifier_run

WORLDS = Path(__file__).resolve().parent / "fixtures" / "world-0.4"
BASE = 0.75  # standing base height above the surface under the robot


def world(name: str) -> dict:
    return json.loads((WORLDS / f"{name}.json").read_text(encoding="utf-8"))


def document(checks: list[dict], limits: dict | None = None) -> dict:
    return {
        "format": "livingproof-scenario-parameters/0.1",
        "scenario": {"id": "terrain-scenario", "revision": "0.1.0"},
        "places": {
            "start": "spawn-west",
            "exit": "end-north",
            "route": "route-forward",
            "through": [],
        },
        "limits": {name: {} for name in ("time_limit", "lateral_limit", "fall_height")},
        "checks": checks,
    }


def obs(i: int, x: float, y: float, z: float, contacts=None, t: float | None = None) -> dict:
    return {
        "step": i,
        "time_s": round(i * 0.1 if t is None else t, 4),
        "values": {
            "base_pose": {"position": [x, y, z]},
            "contacts": [{"geom_a": "body", "geom_b": "floor", "depth": 0.0}]
            if contacts is None
            else contacts,
        },
    }


def line(points, dt_unused=None):
    """Observations from ``(x, y, surface)`` points, base standing BASE above the surface."""
    return [obs(i, x, y, s + BASE) for i, (x, y, s) in enumerate(points)]


def grade(observations, checks, w, parameters=None, thresholds=None):
    params = {"time_limit": 60.0, "lateral_limit": 0.49, "fall_height": 0.5, "fits_width": True}
    params.update(parameters or {})
    manifest = {"parameters": params, "world": {}}
    steps, findings = verifier_run.grade(
        manifest, {"name": "t"}, observations, thresholds, w, document(checks)
    )
    return {s["id"]: s for s in steps}, findings


def walk_x(x0, x1, n, y=0.0, surface=0.0, contacts=None):
    out = []
    for i in range(n):
        x = x0 + (x1 - x0) * i / (n - 1)
        out.append(obs(i, x, y, surface + BASE, contacts))
    return out


# --- 1. obstacle / coaming contact and clearance --------------------------------------------------

CONTACT = {"evaluator": "hazard-clearance", "measure": "hazard-contacts", "fail_when": "not-empty"}
LIMITED = {
    "evaluator": "coaming-clearance",
    "measure": "hazard-contacts",
    "fail_when": "greater-than-limit",
    "limit": "contact_depth_limit",
    "target": "coaming",
}


def touch(name, depth):
    return [
        {"geom_a": "body", "geom_b": "floor", "depth": 0.0},
        {"geom_a": "foot", "geom_b": name, "depth": depth},
    ]


def test_contact_pass_when_only_floor_and_walls_are_touched():
    w = world("obstacles")
    steps, _ = grade(walk_x(-2.8, -1.0, 20, contacts=touch("wall-outer-first", 0.01)), [CONTACT], w)
    assert steps["hazard-clearance"]["verdict"] == "PASS"
    assert steps["hazard-clearance"]["summary"].startswith("no contact with")


def test_contact_fail_names_the_obstacle_and_its_role():
    w = world("obstacles")
    observations = walk_x(-2.8, -1.0, 20)
    observations[7]["values"]["contacts"] = touch("crate-1", 0.012)
    steps, findings = grade(observations, [CONTACT], w)
    step = steps["hazard-clearance"]
    assert step["verdict"] == "FAIL"
    assert "crate-1 (obstacle)" in step["summary"]
    assert step["details"]["time"] == pytest.approx(0.7)
    assert any("crate-1" in f["text"] for f in findings)


def test_contact_roles_are_distinguished_by_target():
    w = world("coaming-and-thresholds")
    observations = walk_x(-2.8, -0.2, 30)
    observations[10]["values"]["contacts"] = touch("threshold-1", 0.004)
    coaming_only = dict(CONTACT, evaluator="coaming-contact", target="coaming")
    threshold_only = dict(CONTACT, evaluator="threshold-contact", target="threshold")
    steps, _ = grade(observations, [CONTACT, coaming_only, threshold_only], w)
    assert steps["hazard-clearance"]["verdict"] == "FAIL"
    assert "threshold-1 (threshold)" in steps["hazard-clearance"]["summary"]
    assert steps["coaming-contact"]["verdict"] == "PASS"
    assert "coaming-1 (coaming)" in steps["coaming-contact"]["summary"]
    assert steps["threshold-contact"]["verdict"] == "FAIL"


def test_contact_within_a_configured_depth_limit_passes_and_beyond_it_fails():
    w = world("coaming-and-thresholds")
    light = walk_x(-2.8, -0.2, 30)
    light[12]["values"]["contacts"] = touch("coaming-1", 0.003)
    heavy = walk_x(-2.8, -0.2, 30)
    heavy[12]["values"]["contacts"] = touch("coaming-1", 0.02)
    params = {"contact_depth_limit": 0.005}
    assert grade(light, [LIMITED], w, params)[0]["coaming-clearance"]["verdict"] == "PASS"
    failed = grade(heavy, [LIMITED], w, params)[0]["coaming-clearance"]
    assert failed["verdict"] == "FAIL"
    assert failed["details"]["threshold"] == 0.005


def test_contact_limit_missing_is_not_evaluated():
    w = world("coaming-and-thresholds")
    step = grade(walk_x(-2.8, -0.2, 30), [LIMITED], w)[0]["coaming-clearance"]
    assert step["verdict"] == "NOT_EVALUATED"
    assert step["reason"] == "missing_threshold"


@pytest.mark.parametrize("kind", ["absent", "malformed", "no-observations"])
def test_contact_missing_evidence_is_not_checked(kind):
    w = world("obstacles")
    observations = walk_x(-2.8, -1.0, 20)
    if kind == "absent":
        for o in observations:
            del o["values"]["contacts"]
    elif kind == "malformed":
        observations[3]["values"]["contacts"] = [{"geom_a": "foot", "geom_b": "crate-1"}]
    else:
        observations = []
    step = grade(observations, [CONTACT], w)[0]["hazard-clearance"]
    assert step["verdict"] == "INCONCLUSIVE"
    assert step["verdict"] != "PASS"


def test_contact_without_the_named_geometry_is_not_checked():
    w = world("obstacles")
    step = grade(walk_x(-2.8, -1.0, 20), [dict(CONTACT, target="coaming")], w)[0][
        "hazard-clearance"
    ]
    assert step["verdict"] == "INCONCLUSIVE"
    assert "not checked" in step["summary"]


# --- 2. crossing a threshold / coaming ------------------------------------------------------------

CROSS = {
    "evaluator": "coaming-crossing",
    "measure": "threshold-crossing",
    "fail_when": "absent",
    "target": "coaming-1",
}


def test_crossing_pass_when_base_passes_beyond_the_coaming():
    steps, _ = grade(walk_x(-2.8, -0.3, 40), [CROSS], world("coaming-and-thresholds"))
    assert steps["coaming-crossing"]["verdict"] == "PASS"
    assert "coaming-1 (coaming)" in steps["coaming-crossing"]["summary"]


def test_crossing_fail_when_robot_stops_before_the_coaming():
    steps, _ = grade(walk_x(-2.8, -2.2, 20), [CROSS], world("coaming-and-thresholds"))
    assert steps["coaming-crossing"]["verdict"] == "FAIL"


def test_crossing_fail_when_base_goes_around_beside_the_coaming_span():
    # Passes the coaming's x but outside its lateral span is impossible here (it spans the
    # passage); a base that turns back before the far face fails.
    pts = [(-2.8 + 0.05 * i, 0.0) for i in range(14)] + [(-2.15 - 0.05 * i, 0.0) for i in range(10)]
    observations = [obs(i, x, y, BASE) for i, (x, y) in enumerate(pts)]
    steps, _ = grade(observations, [CROSS], world("coaming-and-thresholds"))
    assert steps["coaming-crossing"]["verdict"] == "FAIL"


def test_crossing_reverse_direction_from_the_check():
    observations = walk_x(-0.3, -2.8, 40)
    steps, _ = grade(observations, [dict(CROSS, direction="-x")], world("coaming-and-thresholds"))
    assert steps["coaming-crossing"]["verdict"] == "PASS"
    steps, _ = grade(
        walk_x(-2.8, -0.3, 40), [dict(CROSS, direction="-x")], world("coaming-and-thresholds")
    )
    assert steps["coaming-crossing"]["verdict"] == "FAIL"


def test_crossing_several_candidates_without_target_is_not_checked():
    check = {k: v for k, v in CROSS.items() if k != "target"}
    step = grade(walk_x(-2.8, -0.3, 40), [check], world("coaming-and-thresholds"))[0][
        "coaming-crossing"
    ]
    assert step["verdict"] == "INCONCLUSIVE"


@pytest.mark.parametrize("kind", ["pose", "time", "empty"])
def test_crossing_missing_evidence_is_not_checked(kind):
    observations = walk_x(-2.8, -0.3, 40)
    if kind == "pose":
        observations[5]["values"]["base_pose"]["position"] = [-2.0, 0.0]
    elif kind == "time":
        observations[5]["time_s"] = None
    else:
        observations = []
    step = grade(observations, [CROSS], world("coaming-and-thresholds"))[0]["coaming-crossing"]
    assert step["verdict"] == "INCONCLUSIVE"


def test_crossing_unknown_target_is_not_checked():
    step = grade(
        walk_x(-2.8, -0.3, 40), [dict(CROSS, target="coaming-9")], world("coaming-and-thresholds")
    )[0]
    assert step["coaming-crossing"]["verdict"] == "INCONCLUSIVE"


# --- 3. reaching a raised landing -----------------------------------------------------------------

LANDING = {
    "evaluator": "landing-reached",
    "measure": "raised-landing",
    "fail_when": "absent",
    "place": "landing",
}


def climb(reach_landing: bool, fall_on_landing: bool = False):
    """Along +y: floor, stair-1 (0.17), stair-2 (0.34), landing-1 (0.51)."""
    pts = []
    for i in range(12):
        pts.append((0.0, 0.0 + 0.1 * i, 0.0))
    for i in range(3):
        pts.append((0.0, 1.25 + 0.08 * i, 0.17))
    for i in range(3):
        pts.append((0.0, 1.5 + 0.08 * i, 0.34))
    if reach_landing:
        for i in range(8):
            pts.append((0.0, 1.85 + 0.1 * i, 0.51))
    out = line(pts)
    if fall_on_landing:
        for o in out:
            if o["values"]["base_pose"]["position"][1] >= 1.8:
                o["values"]["base_pose"]["position"][2] = 0.51 + 0.12
    return out


def test_landing_pass_when_robot_stands_on_the_raised_landing_region():
    step = grade(climb(True), [LANDING], world("stairs-and-landing"))[0]["landing-reached"]
    assert step["verdict"] == "PASS"
    assert "0.51 m" in step["summary"]


def test_landing_fail_when_robot_stops_on_the_stairs():
    step = grade(climb(False), [LANDING], world("stairs-and-landing"))[0]["landing-reached"]
    assert step["verdict"] == "FAIL"


def test_landing_fail_when_robot_has_fallen_on_the_landing():
    step = grade(climb(True, fall_on_landing=True), [LANDING], world("stairs-and-landing"))[0]
    assert step["landing-reached"]["verdict"] == "FAIL"


def test_landing_by_step_geometry_target_and_ramp_top():
    step = grade(
        climb(True), [dict(LANDING, place=None, target="landing-1")], world("stairs-and-landing")
    )[0]
    assert step["landing-reached"]["verdict"] == "PASS"
    ramp = world("pitched-ramp")
    up = [(0.0, 0.0 + 0.1 * i, 0.0) for i in range(8)]
    top = [(0.0, 2.65 + 0.03 * i, 0.229206) for i in range(6)]
    check = {
        "evaluator": "ramp-top-reached",
        "measure": "raised-landing",
        "fail_when": "absent",
        "target": "ramp-1",
    }
    assert grade(line(up + top), [check], ramp)[0]["ramp-top-reached"]["verdict"] == "FAIL"
    on_top = [(0.0, 2.65 + 0.03 * i, 0.229206) for i in range(6)]
    check_landing = dict(check, target="landing-1")
    assert (
        grade(line(up + on_top), [check_landing], ramp)[0]["ramp-top-reached"]["verdict"] == "PASS"
    )


@pytest.mark.parametrize("kind", ["pose", "empty", "place"])
def test_landing_missing_evidence_is_not_checked(kind):
    observations = climb(True)
    check = LANDING
    if kind == "pose":
        observations[4]["values"]["base_pose"] = {}
    elif kind == "empty":
        observations = []
    else:
        check = dict(LANDING, place="no-such-region")
    step = grade(observations, [check], world("stairs-and-landing"))[0]["landing-reached"]
    assert step["verdict"] == "INCONCLUSIVE"


# --- 4. holding position in a region --------------------------------------------------------------

DWELL = {
    "evaluator": "landing-dwell",
    "measure": "region-dwell",
    "fail_when": "less-than-limit",
    "limit": "dwell_time",
    "place": "landing",
}


def hold(seconds_held: float, leave: bool, drift: float = 0.0):
    observations = climb(True)
    t0 = len(observations)
    x, y = 0.0, 2.55
    n = int(round(seconds_held / 0.1))
    for k in range(n):
        observations.append(obs(t0 + k, x + drift * k, y, 0.51 + BASE))
    if leave:
        start = len(observations)
        for k in range(6):
            observations.append(obs(start + k, 0.6 + 0.1 * k, y, 0.51 + BASE))
    return observations


def test_dwell_pass_when_held_for_n_seconds():
    step = grade(hold(4.0, leave=True), [DWELL], world("stairs-and-landing"), {"dwell_time": 3.0})[
        0
    ]
    assert step["landing-dwell"]["verdict"] == "PASS"
    assert step["landing-dwell"]["details"]["threshold"] == 3.0


def test_dwell_fail_when_robot_leaves_before_n_seconds():
    step = grade(hold(1.5, leave=True), [DWELL], world("stairs-and-landing"), {"dwell_time": 3.0})[
        0
    ]
    assert step["landing-dwell"]["verdict"] == "FAIL"


def test_dwell_fail_when_robot_drifts_out_of_the_hold_envelope():
    step = grade(
        hold(4.0, leave=True, drift=0.03), [DWELL], world("stairs-and-landing"), {"dwell_time": 3.0}
    )[0]
    assert step["landing-dwell"]["verdict"] == "FAIL"


def test_dwell_recording_ending_mid_hold_is_not_checked():
    step = grade(hold(1.5, leave=False), [DWELL], world("stairs-and-landing"), {"dwell_time": 3.0})[
        0
    ]
    assert step["landing-dwell"]["verdict"] == "INCONCLUSIVE"


def test_dwell_missing_limit_is_not_evaluated():
    step = grade(hold(4.0, leave=True), [DWELL], world("stairs-and-landing"))[0]["landing-dwell"]
    assert step["verdict"] == "NOT_EVALUATED"
    assert step["reason"] == "missing_threshold"


@pytest.mark.parametrize("kind", ["pose", "empty", "place"])
def test_dwell_missing_evidence_is_not_checked(kind):
    observations = hold(4.0, leave=True)
    check = DWELL
    if kind == "pose":
        observations[2]["values"]["base_pose"]["position"][0] = float("nan")
    elif kind == "empty":
        observations = []
    else:
        check = dict(DWELL, place="missing")
    step = grade(observations, [check], world("stairs-and-landing"), {"dwell_time": 3.0})[0]
    assert step["landing-dwell"]["verdict"] == "INCONCLUSIVE"


# --- 5. holding position on a slope ---------------------------------------------------------------

SLOPE = {
    "evaluator": "ramp-hold",
    "measure": "slope-hold",
    "fail_when": "less-than-limit",
    "limit": "dwell_time",
    "target": "ramp-1",
}


def ramp_surface(y):
    # pitched-ramp fixture: route goes from y 0.799787 z 0.079724 to y 2.600213 z 0.229206
    if y <= 0.799787:
        return 0.0
    if y >= 2.600213:
        return 0.229206
    f = (y - 0.799787) / (2.600213 - 0.799787)
    return 0.079724 + f * (0.229206 - 0.079724)


def on_ramp(held_s: float, slide: bool, leave_after: bool):
    pts = [(0.0, 0.1 * i, 0.0) for i in range(8)]
    pts += [(0.0, 0.9 + 0.1 * i, ramp_surface(0.9 + 0.1 * i)) for i in range(8)]
    out = line(pts)
    y = 1.7
    n = int(round(held_s / 0.1))
    for k in range(n):
        yy = y - (0.02 * k if slide else 0.0)
        out.append(obs(len(out), 0.0, yy, ramp_surface(yy) + BASE))
    if leave_after:
        for k in range(8):
            yy = 0.7 - 0.05 * k
            out.append(obs(len(out), 0.0, yy, BASE))
    return out


def test_slope_hold_pass_when_robot_holds_on_the_ramp():
    step = grade(
        on_ramp(4.0, slide=False, leave_after=True),
        [SLOPE],
        world("pitched-ramp"),
        {"dwell_time": 3.0},
    )[0]
    assert step["ramp-hold"]["verdict"] == "PASS", step


def test_slope_hold_fail_when_robot_slides_down_the_ramp():
    step = grade(
        on_ramp(4.0, slide=True, leave_after=True),
        [SLOPE],
        world("pitched-ramp"),
        {"dwell_time": 3.0},
    )[0]
    assert step["ramp-hold"]["verdict"] == "FAIL", step


def test_slope_hold_fail_when_robot_leaves_the_ramp_early():
    step = grade(
        on_ramp(1.0, slide=False, leave_after=True),
        [SLOPE],
        world("pitched-ramp"),
        {"dwell_time": 3.0},
    )[0]
    assert step["ramp-hold"]["verdict"] == "FAIL", step


def test_slope_hold_never_on_ramp_fails():
    pts = [(0.0, 0.1 * i, 0.0) for i in range(8)]
    step = grade(line(pts), [SLOPE], world("pitched-ramp"), {"dwell_time": 3.0})[0]
    assert step["ramp-hold"]["verdict"] == "FAIL"


@pytest.mark.parametrize("kind", ["pose", "empty", "target"])
def test_slope_hold_missing_evidence_is_not_checked(kind):
    observations = on_ramp(4.0, slide=False, leave_after=True)
    check = SLOPE
    if kind == "pose":
        del observations[3]["values"]["base_pose"]
    elif kind == "empty":
        observations = []
    else:
        check = dict(SLOPE, target="ramp-9")
    step = grade(observations, [check], world("pitched-ramp"), {"dwell_time": 3.0})[0]["ramp-hold"]
    assert step["verdict"] == "INCONCLUSIVE"


def test_slope_hold_on_a_stepped_ramp():
    w = world("stepped-ramp")
    check = dict(SLOPE, target="ramp-steps-1")
    from livingproof_worlds import geometry

    pts = [(0.0, 0.1 * i, 0.0) for i in range(10)]
    out = line(pts)
    for k in range(45):
        y = 1.7
        s = max(h for h, n in geometry.surface_heights(w, 0.0, y) if n == "ramp-steps-1")
        out.append(obs(len(out), 0.0, y, s + BASE))
    for k in range(5):
        out.append(obs(len(out), 0.0, 0.5, BASE))
    step = grade(out, [check], w, {"dwell_time": 3.0})[0]["ramp-hold"]
    assert step["verdict"] == "PASS", step


# --- result document, report view, and backwards compatibility ------------------------------------


def _write_run(tmp_path: Path, observations, checks, w, parameters):
    run = tmp_path / "run"
    (run / "trials" / "t").mkdir(parents=True)
    trial = run / "trials" / "t" / "trial.json"
    trial.write_text(json.dumps({"end": "time_limit", "observations": observations}))
    worlds_root = tmp_path / "worlds"
    (worlds_root / "worlds" / w["id"] / w["content_version"]).mkdir(parents=True)
    world_bytes = json.dumps(w).encode()
    (worlds_root / "worlds" / w["id"] / w["content_version"] / "world.json").write_bytes(
        world_bytes
    )
    specs_root = tmp_path / "specs"
    (specs_root / "specs" / "scenarios" / "terrain-scenario").mkdir(parents=True)
    (specs_root / "specs" / "scenarios" / "terrain-scenario" / "parameters.json").write_text(
        json.dumps(document(checks))
    )
    manifest = {
        "format": "livingproof-run-manifest/0.1",
        "scenario": "terrain-scenario@0.1.0",
        "world": {
            "id": w["id"],
            "version": w["content_version"],
            "sha256": hashlib.sha256(world_bytes).hexdigest(),
        },
        "parameters": parameters,
        "trial": {
            "name": "t",
            "path": "trials/t/trial.json",
            "sha256": hashlib.sha256(trial.read_bytes()).hexdigest(),
            "outcome": "PASS",
        },
    }
    (run / "manifest.json").write_text(json.dumps(manifest))
    # The run records its scenario and world copies, as livingproof-verifier does (#276).
    spec = (
        specs_root / "specs" / "scenarios" / "terrain-scenario" / "parameters.json"
    ).read_bytes()
    (run / "scenario").mkdir()
    (run / "scenario" / "parameters.json").write_bytes(spec)
    (run / "world").mkdir()
    (run / "world" / "world.json").write_bytes(world_bytes)
    (run / "run.json").write_text(
        json.dumps(
            {
                "scenario": {
                    "id": "terrain-scenario",
                    "version": "0.1.0",
                    "sha256": hashlib.sha256(spec).hexdigest(),
                }
            }
        )
    )
    return run / "manifest.json", specs_root, worlds_root


def test_cli_writes_terrain_steps_into_result_json(tmp_path):
    from livingproof_evaluator_scenario import __main__ as cli
    from livingproof_evaluator_scenario.schemas import scenario_schemas

    checks = [CROSS, CONTACT, DWELL]
    manifest, specs, worlds = _write_run(
        tmp_path,
        walk_x(-2.8, -0.3, 40),
        checks,
        world("coaming-and-thresholds"),
        {"time_limit": 60.0, "lateral_limit": 0.49, "fall_height": 0.5, "fits_width": True},
    )
    out = tmp_path / "out"
    code = cli.main(
        [
            str(manifest),
            "--out",
            str(out),
            "--specs-root",
            str(specs),
            "--worlds-root",
            str(worlds),
            "--started-at",
            "2026-12-23T00:00:00Z",
        ]
    )
    assert code == 0
    result = json.loads((out / "t.json").read_text())
    ids = [s["id"] for s in result["scenario"]["steps"]]
    assert ids == ["coaming-crossing", "hazard-clearance", "landing-dwell"]
    for step in result["scenario"]["steps"]:
        assert step["title"] and step["description"]
    from jsonschema import Draft202012Validator

    schema = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "src"
            / "livingproof_evaluator_scenario"
            / "schema"
            / "result.schema.json"
        ).read_text()
    )
    Draft202012Validator(schema).validate(result["scenario"])
    assert scenario_schemas()


def test_report_view_renders_every_step_generically():
    view = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "livingproof_evaluator_scenario"
        / "view"
        / "view.js"
    ).read_text()
    assert "scenario.steps" in view
    assert "stepCopy(step)" in view


def _strip(document):
    d = copy.deepcopy(document)
    d.pop("timestamps", None)
    d.get("evaluator", {}).pop("version", None)
    d.get("descriptor", {}).pop("version", None)
    return d


@pytest.mark.parametrize("name", ["centre", "into-wall"])
def test_existing_verifier_recordings_grade_unchanged(tmp_path, name):
    """Existing recorded trials keep exactly the steps and verdicts they had."""
    from livingproof_evaluator_scenario import __main__ as cli

    fixture = Path(__file__).resolve().parent / "fixtures" / "verifier-run" / name
    out = tmp_path / "out"
    assert (
        cli.main(
            [
                str(fixture / "manifest.json"),
                "--out",
                str(out),
                "--started-at",
                "2026-12-12T07:00:00Z",
            ]
        )
        == 0
    )
    steps = json.loads((out / f"{name}.json").read_text())["scenario"]["steps"]
    suffixes = ("exit-reached", "lateral-limit", "wall-contact", "fall")
    assert len(steps) == len(suffixes)
    assert all(s["id"].endswith(x) for s, x in zip(steps, suffixes, strict=True))
    expected = {
        "centre": ["PASS", "PASS", "PASS", "PASS"],
        "into-wall": ["INCONCLUSIVE", "FAIL", "FAIL", "PASS"],
    }
    assert [s["verdict"] for s in steps] == expected[name]


def test_terrain_measures_are_deterministic():
    observations = walk_x(-2.8, -0.3, 40)
    a = grade(observations, [CROSS, CONTACT], world("coaming-and-thresholds"))[0]
    b = grade(copy.deepcopy(observations), [CROSS, CONTACT], world("coaming-and-thresholds"))[0]
    assert a == b
    assert terrain.TERRAIN_RULES
