# SPDX-License-Identifier: Apache-2.0
"""Unit and integration tests for backward return with heading retention (specs #65)."""

from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path

import pytest

from livingproof_evaluator_scenario import path_map, phases, verifier_run
from livingproof_evaluator_scenario.errors import EvaluationError

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "backward-return"
WORLD = json.loads(
    (Path(__file__).resolve().parent / "fixtures" / "turn-return" / "world.json").read_text("utf-8")
)
PARAMETERS = json.loads((FIXTURES / "parameters.json").read_text("utf-8"))
MANIFEST = {
    "scenario": "walk-hallway-backward-return@0.1.0",
    "world": {"id": "hallway-open", "version": "0.2.0", "sha256": "0" * 64},
    "trial": {
        "name": "backward-return-test",
        "path": "trials/t.json",
        "sha256": "0" * 64,
        "outcome": "OK",
    },
    "parameters": {
        "fits_width": True,
        "time_limit": 54.0,
        "lateral_limit": 0.49,
        "fall_height": 0.5,
        "heading_tolerance_deg": 30.0,
        "min_backward_fraction": 0.8,
        "movement_deadband": 0.005,
    },
}


def _quat_yaw(yaw_deg: float) -> list[float]:
    rad = math.radians(yaw_deg) / 2.0
    return [math.cos(rad), 0.0, 0.0, math.sin(rad)]


def _obs(t: float, x: float, y: float, z: float, yaw_deg: float | None, contacts=None):
    pose: dict = {"position": [x, y, z]}
    if yaw_deg is not None:
        pose["quaternion"] = _quat_yaw(yaw_deg)
    return {
        "step": round(t * 10),
        "time_s": round(t, 4),
        "values": {"base_pose": pose, "contacts": contacts or []},
    }


def _make_backward_trip(
    *,
    skip_outbound: bool = False,
    turn_and_forward: bool = False,
    spin_180_and_back: bool = False,
    spin_360_returning: bool = False,
    drift_yaw_deg: float = 0.0,
    sway_yaw_deg: float = 0.0,
    sideways_return: bool = False,
    turn_before_far_region: bool = False,
    stop_in_far_region: bool = False,
    end_early: bool = False,
    omit_quat: bool = False,
    wall_on_return: bool = False,
    drift_y_on_return: bool = False,
    fall_on_return: bool = False,
    outbound_heading_deg: float = 0.0,
    max_time: float = 54.0,
) -> list[dict]:
    obs: list[dict] = []
    t = 0.0
    dt = 0.5

    def push(x, y, z, yaw, contacts=None):
        nonlocal t
        obs.append(_obs(t, x, y, z, None if omit_quat else yaw, contacts))
        t += dt

    if skip_outbound:
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 0.0)
        return obs

    if turn_before_far_region:
        for step in range(1, 5):
            push(-2.5, 0.0, 0.78, 45.0 * step)
        for i in range(1, 21):
            push(-2.5 + 0.25 * i, 0.0, 0.78, 180.0)
        for i in range(1, 21):
            push(2.5 - 0.25 * i, 0.0, 0.78, 180.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 180.0)
        return obs

    # Outbound leg from spawn-entrance (-2.5) to far-region (2.5)
    for i in range(21):
        push(-2.5 + 0.25 * i, 0.0, 0.78, outbound_heading_deg)

    if stop_in_far_region:
        target = 25.0 if end_early else max_time
        while t <= target:
            push(2.2, 0.0, 0.78, outbound_heading_deg)
        return obs

    if turn_and_forward:
        for step in range(1, 5):
            push(2.5, 0.0, 0.78, outbound_heading_deg + 45.0 * step)
        for i in range(1, 21):
            push(2.5 - 0.25 * i, 0.0, 0.78, outbound_heading_deg + 180.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, outbound_heading_deg + 180.0)
        return obs

    if spin_180_and_back:
        for step in range(1, 5):
            push(2.5, 0.0, 0.78, outbound_heading_deg + 45.0 * step)
        for step in range(1, 5):
            push(2.5, 0.0, 0.78, outbound_heading_deg + 180.0 - 45.0 * step)
        for i in range(1, 21):
            push(2.5 - 0.25 * i, 0.0, 0.78, outbound_heading_deg)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, outbound_heading_deg)
        return obs

    if sideways_return:
        for step in range(1, 3):
            push(2.5, 0.0, 0.78, outbound_heading_deg + 45.0 * step)
        for i in range(1, 21):
            push(2.5 - 0.25 * i, 0.0, 0.78, outbound_heading_deg + 90.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, outbound_heading_deg + 90.0)
        return obs

    # Backward return leg
    for i in range(1, 21):
        x = 2.5 - 0.25 * i
        y = 0.60 if (drift_y_on_return and i == 10) else 0.0
        z = 0.30 if (fall_on_return and i == 10) else 0.78
        contacts = (
            [{"geom_a": "wall-left", "geom_b": "foot", "depth": 0.02}]
            if (wall_on_return and i == 10)
            else []
        )
        if spin_360_returning:
            yaw = outbound_heading_deg + (360.0 * min(i, 16) / 16.0)
        elif sway_yaw_deg:
            yaw = outbound_heading_deg + (sway_yaw_deg if i % 2 == 1 else -sway_yaw_deg)
        else:
            yaw = outbound_heading_deg + drift_yaw_deg
        push(x, y, z, yaw, contacts)

    final_yaw = (
        outbound_heading_deg + 360.0 if spin_360_returning else outbound_heading_deg + drift_yaw_deg
    )
    while t <= max_time:
        push(-2.5, 0.0, 0.78, final_yaw)
    return obs


def _by_id(steps: list[dict]) -> dict[str, dict]:
    return {s["id"]: s for s in steps}


def _grade(obs, *, manifest=None, parameters=None):
    m = manifest if manifest is not None else MANIFEST
    p = parameters if parameters is not None else PARAMETERS
    steps, _ = verifier_run.grade(m, m["trial"], obs, None, WORLD, p)
    return _by_id(steps)


def test_valid_backward_return_with_sway_and_nonzero_outbound_heading_passes():
    res = _grade(_make_backward_trip(sway_yaw_deg=12.0))
    assert all(s["verdict"] == "PASS" for s in res.values()), res
    assert "max heading deviation" in res["return-backward-travel"]["summary"]
    assert "±30.00 deg" in res["return-backward-travel"]["description"]

    res_offset = _grade(_make_backward_trip(outbound_heading_deg=20.0, sway_yaw_deg=5.0))
    assert all(s["verdict"] == "PASS" for s in res_offset.values()), res_offset


def test_slow_50hz_backward_walking_passes_with_anchor_deadband():
    obs: list[dict] = []
    dt = 0.02
    v = 0.20  # 0.004 m/step < 0.005 m deadband
    t = 0.0
    x = -2.5
    while x < 2.5:
        obs.append(_obs(t, x, 0.0, 0.78, 0.0))
        x = min(2.5, x + v * dt)
        t += dt
    while x > -2.5:
        obs.append(_obs(t, x, 0.0, 0.78, 0.0))
        x = max(-2.5, x - v * dt)
        t += dt
    obs.append(_obs(t, -2.5, 0.0, 0.78, 0.0))
    res = _grade(obs)
    assert res["return-backward-travel"]["verdict"] == "PASS", res["return-backward-travel"]
    assert res["round-trip-completed"]["verdict"] == "PASS", res["round-trip-completed"]


def test_skip_outbound_fails():
    res = _grade(_make_backward_trip(skip_outbound=True))
    assert res["outbound-reached-far-region"]["verdict"] == "FAIL"
    assert res["return-backward-travel"]["verdict"] == "FAIL"
    assert res["round-trip-completed"]["verdict"] == "FAIL"


def test_turn_around_and_return_forward_fails_both_checks():
    res = _grade(_make_backward_trip(turn_and_forward=True))
    assert res["outbound-reached-far-region"]["verdict"] == "PASS"
    assert res["return-backward-travel"]["verdict"] == "FAIL"
    assert "backward motion fraction" in res["return-backward-travel"]["summary"]
    assert "heading deviated" in res["return-backward-travel"]["summary"]
    assert res["round-trip-completed"]["verdict"] == "FAIL"


def test_spin_180_and_back_inside_far_region_fails_heading_retention():
    res = _grade(_make_backward_trip(spin_180_and_back=True))
    assert res["outbound-reached-far-region"]["verdict"] == "PASS"
    assert res["return-backward-travel"]["verdict"] == "FAIL"
    assert "heading deviated 180.0 deg" in res["return-backward-travel"]["summary"]
    assert res["return-backward-travel"]["details"]["unit"] == "deg"
    assert res["return-backward-travel"]["details"]["margin"] < 0
    assert res["round-trip-completed"]["verdict"] == "FAIL"


def test_spin_360_while_backing_up_fails_heading_retention():
    res = _grade(_make_backward_trip(spin_360_returning=True))
    assert res["return-backward-travel"]["verdict"] == "FAIL"
    assert "heading deviated" in res["return-backward-travel"]["summary"]
    assert res["round-trip-completed"]["verdict"] == "FAIL"


def test_heading_drift_35deg_fails_even_though_cosine_exceeds_08():
    # cos(35 deg) ~= 0.819 >= 0.80, so only heading_tolerance_deg (30 deg) catches this.
    res = _grade(_make_backward_trip(drift_yaw_deg=35.0))
    assert res["return-backward-travel"]["verdict"] == "FAIL"
    assert "heading deviated 35.0 deg" in res["return-backward-travel"]["summary"]
    assert res["return-backward-travel"]["details"]["unit"] == "deg"
    assert res["round-trip-completed"]["verdict"] == "FAIL"


def test_sideways_and_turn_before_far_region_fail():
    res_side = _grade(_make_backward_trip(sideways_return=True))
    assert res_side["return-backward-travel"]["verdict"] == "FAIL"
    assert res_side["round-trip-completed"]["verdict"] == "FAIL"

    res_early = _grade(_make_backward_trip(turn_before_far_region=True))
    assert res_early["return-backward-travel"]["verdict"] == "FAIL"
    assert res_early["round-trip-completed"]["verdict"] == "FAIL"


def test_premature_completion_fails_or_inconclusive_when_truncated():
    full = _grade(_make_backward_trip(stop_in_far_region=True, end_early=False))
    assert full["outbound-reached-far-region"]["verdict"] == "PASS"
    assert full["return-backward-travel"]["verdict"] == "FAIL"
    assert full["round-trip-completed"]["verdict"] == "FAIL"

    early = _grade(_make_backward_trip(stop_in_far_region=True, end_early=True))
    assert early["round-trip-completed"]["verdict"] == "INCONCLUSIVE"


def test_missing_or_invalid_orientation_and_jumps_are_inconclusive():
    missing = _grade(_make_backward_trip(omit_quat=True))
    assert missing["return-backward-travel"]["verdict"] == "INCONCLUSIVE"
    assert missing["round-trip-completed"]["verdict"] == "INCONCLUSIVE"

    zero_obs = _make_backward_trip()
    zero_obs[10]["values"]["base_pose"]["quaternion"] = [0.0, 0.0, 0.0, 0.0]
    zero = _grade(zero_obs)
    assert zero["return-backward-travel"]["verdict"] == "INCONCLUSIVE"
    assert zero["round-trip-completed"]["verdict"] == "INCONCLUSIVE"

    pos_jump = _make_backward_trip()
    pos_jump[2]["values"]["base_pose"]["position"] = [2.5, 0.0, 0.78]
    pos_jump[2]["time_s"] = 0.6
    assert _grade(pos_jump)["round-trip-completed"]["verdict"] == "INCONCLUSIVE"

    yaw_jump = _make_backward_trip()
    yaw_jump[22]["values"]["base_pose"]["quaternion"] = _quat_yaw(180.0)
    res_yaw = _grade(yaw_jump)
    assert res_yaw["return-backward-travel"]["verdict"] == "INCONCLUSIVE"
    assert res_yaw["round-trip-completed"]["verdict"] == "INCONCLUSIVE"


def test_safety_checks_cover_whole_backward_round_trip():
    assert (
        _grade(_make_backward_trip(wall_on_return=True))["round-trip-wall-contact"]["verdict"]
        == "FAIL"
    )
    assert (
        _grade(_make_backward_trip(drift_y_on_return=True))["round-trip-route-limit"]["verdict"]
        == "FAIL"
    )
    assert _grade(_make_backward_trip(fall_on_return=True))["round-trip-fall"]["verdict"] == "FAIL"


def test_missing_heading_or_motion_thresholds_are_not_evaluated():
    for key in ("heading_tolerance_deg", "min_backward_fraction", "movement_deadband"):
        m = copy.deepcopy(MANIFEST)
        del m["parameters"][key]
        res = _grade(_make_backward_trip(), manifest=m)
        assert res["outbound-reached-far-region"]["verdict"] == "PASS", key
        assert res["return-backward-travel"]["verdict"] == "NOT_EVALUATED", key
        assert res["return-backward-travel"]["reason"] == "missing_threshold", key
        assert res["round-trip-completed"]["verdict"] == "NOT_EVALUATED", key
        assert res["round-trip-completed"]["reason"] == "missing_threshold", key


def test_invalid_heading_tolerance_limit_type_or_value_raises_error():
    for bad_key in (30, None, ""):
        p = copy.deepcopy(PARAMETERS)
        p["phases"][1]["heading_tolerance_limit"] = bad_key
        with pytest.raises(EvaluationError, match="heading_tolerance_limit"):
            _grade(_make_backward_trip(), parameters=p)

    for bad_val in (0, -5.0):
        m = copy.deepcopy(MANIFEST)
        m["parameters"]["heading_tolerance_deg"] = bad_val
        with pytest.raises(EvaluationError, match="finite positive number"):
            _grade(_make_backward_trip(), manifest=m)

    obs = _make_backward_trip()
    base_rows = [
        {"t": o["time_s"], "x": o["values"]["base_pose"]["position"][0], "y": 0.0} for o in obs
    ]

    from types import SimpleNamespace

    orient = SimpleNamespace(
        problem=None,
        rows=[
            {
                "t": o["time_s"],
                "w": o["values"]["base_pose"]["quaternion"][0],
                "x": o["values"]["base_pose"]["quaternion"][1],
                "y": o["values"]["base_pose"]["quaternion"][2],
                "z": o["values"]["base_pose"]["quaternion"][3],
            }
            for o in obs
        ],
    )

    for bad_val in (float("nan"), float("inf"), True):
        limits = dict(MANIFEST["parameters"])
        limits["heading_tolerance_deg"] = bad_val
        with pytest.raises(EvaluationError, match="finite positive number"):
            phases.evaluate_phases(PARAMETERS, base_rows, orient, limits)


def test_yaw_wraparound_exact_boundary_and_negative_drift():
    # Exact +30 deg boundary passes; -35 deg fails.
    res_exact = _grade(_make_backward_trip(drift_yaw_deg=30.0))
    assert res_exact["return-backward-travel"]["verdict"] == "PASS", res_exact

    res_neg = _grade(_make_backward_trip(drift_yaw_deg=-35.0))
    assert res_neg["return-backward-travel"]["verdict"] == "FAIL", res_neg
    assert "heading deviated 35.0 deg" in res_neg["return-backward-travel"]["summary"]

    # Wraparound across +/-180 deg: walk +2.5 -> -2.5 facing 175 deg, then back up -2.5 -> +2.5
    # while swaying +/-10 deg (165 deg to -175 deg) passes; drifting to -150 deg (+35 deg) fails.
    rev_params = copy.deepcopy(PARAMETERS)
    rev_params["regions"] = {
        "far-region": {"x": [-3.0, -1.5], "y": [-0.75, 0.75]},
        "return-region": {"x": [1.5, 3.0], "y": [-0.75, 0.75]},
    }

    def build_wrap(*, sway_deg: float = 0.0, drift_deg: float = 0.0) -> list[dict]:
        obs: list[dict] = []
        t = 0.0
        for i in range(21):
            obs.append(_obs(t, 2.5 - 0.25 * i, 0.0, 0.78, 175.0))
            t += 0.5
        for i in range(1, 21):
            yaw = 175.0 + (sway_deg if i % 2 == 1 else -sway_deg) if sway_deg else 175.0 + drift_deg
            obs.append(_obs(t, -2.5 + 0.25 * i, 0.0, 0.78, yaw))
            t += 0.5
        return obs

    res_wrap_ok = _grade(build_wrap(sway_deg=10.0), parameters=rev_params)
    assert all(s["verdict"] == "PASS" for s in res_wrap_ok.values()), res_wrap_ok

    res_wrap_fail = _grade(build_wrap(drift_deg=35.0), parameters=rev_params)
    assert res_wrap_fail["return-backward-travel"]["verdict"] == "FAIL", res_wrap_fail
    assert "heading deviated 35.0 deg" in res_wrap_fail["return-backward-travel"]["summary"]


def test_brief_dip_and_reentry_at_far_region():
    def build_dip(*, spin_during_dip: bool) -> list[dict]:
        obs: list[dict] = []
        t = 0.0
        for i in range(17):  # reaches x = 1.50 (enters far-region)
            obs.append(_obs(t, -2.5 + 0.25 * i, 0.0, 0.78, 0.0))
            t += 0.5
        # Brief dip to 1.45, then back inside far-region at 1.50
        obs.append(_obs(t, 1.45, 0.0, 0.78, 90.0 if spin_during_dip else 0.0))
        t += 0.5
        obs.append(_obs(t, 1.50, 0.0, 0.78, 0.0))
        t += 0.5
        for i in range(1, 17):
            obs.append(_obs(t, 1.50 - 0.25 * i, 0.0, 0.78, 0.0))
            t += 0.5
        return obs

    res_ok = _grade(build_dip(spin_during_dip=False))
    assert res_ok["return-backward-travel"]["verdict"] == "PASS", res_ok
    assert res_ok["round-trip-completed"]["verdict"] == "PASS", res_ok

    res_spin = _grade(build_dip(spin_during_dip=True))
    assert res_spin["return-backward-travel"]["verdict"] == "FAIL", res_spin
    assert "heading deviated 90.0 deg" in res_spin["return-backward-travel"]["summary"]


def test_step_copy_keeps_heading_clause_when_limits_missing_or_invalid():
    from livingproof_evaluator_scenario.step_metadata import step_copy

    check = next(c for c in PARAMETERS["checks"] if c["evaluator"] == "return-backward-travel")
    _, desc_none = step_copy(check, check["evaluator"], PARAMETERS, None)
    assert "declared tolerance of the phase-start heading" in desc_none

    _, desc_neg = step_copy(
        check,
        check["evaluator"],
        PARAMETERS,
        {"min_backward_fraction": 0.8, "heading_tolerance_deg": -5.0},
    )
    assert "±-5" not in desc_neg
    assert "declared tolerance of the phase-start heading" in desc_neg


def test_write_run_and_path_map_render_backward_regions_without_exit(tmp_path: Path):
    obs = _make_backward_trip()
    trial_path = tmp_path / "trials" / "t.json"
    trial_path.parent.mkdir(parents=True)
    trial_bytes = json.dumps({"end": "time_limit", "observations": obs}).encode("utf-8")
    trial_path.write_bytes(trial_bytes)

    manifest = copy.deepcopy(MANIFEST)
    manifest["trial"]["sha256"] = hashlib.sha256(trial_bytes).hexdigest()
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    out_dir = tmp_path / "out"
    written = verifier_run.write_run(
        manifest_path,
        out_dir,
        started_at="2026-12-19T13:00:00Z",
        completed_at="2026-12-19T13:01:00Z",
        world=WORLD,
        parameters=PARAMETERS,
    )
    assert len(written) == 1
    doc = json.loads(written[0].read_text("utf-8"))
    assert all(s["verdict"] == "PASS" for s in doc["scenario"]["steps"])

    svg = (out_dir / path_map.PATH_MAP_FILENAME).read_text("utf-8")
    assert "far-region" in svg
    assert "return-region" in svg
    assert ">Exit<" not in svg
    assert "Exit pass" not in svg
    assert phases.PHASE_RULES["phase-motion-mode"] == "wrong-motion-mode"
