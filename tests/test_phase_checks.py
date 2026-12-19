# SPDX-License-Identifier: Apache-2.0
"""Unit and integration tests for generic multi-phase checks (specs #64)."""

from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path

from livingproof_evaluator_scenario import path_map, phases, verifier_run

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "turn-return"
PARAMETERS = json.loads((FIXTURES / "parameters.json").read_text("utf-8"))
WORLD = json.loads((FIXTURES / "world.json").read_text("utf-8"))
MANIFEST = {
    "scenario": "round-trip-scenario@0.1.0",
    "world": {"id": "straight-world", "version": "0.2.0", "sha256": "0" * 64},
    "trial": {
        "name": "turn-return-test",
        "path": "trials/t.json",
        "sha256": "0" * 64,
        "outcome": "OK",
    },
    "parameters": {
        "fits_width": True,
        "time_limit": 54.0,
        "lateral_limit": 0.49,
        "fall_height": 0.5,
        "turn_tolerance_deg": 30.0,
        "min_forward_fraction": 0.8,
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


def _make_round_trip(
    *,
    turn_sign: float = 1.0,
    turn_deg: float = 180.0,
    turn_at_start: bool = False,
    skip_outbound: bool = False,
    stop_before_return: bool = False,
    backward_return: bool = False,
    mixed_return: bool = False,
    sideways_return: bool = False,
    omit_quat: bool = False,
    wall_on_return: bool = False,
    drift_on_return: bool = False,
    fall_on_turn: bool = False,
    end_early: bool = False,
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

    if turn_at_start:
        for step in range(1, 5):
            push(-2.5, 0.0, 0.78, 45.0 * step)
        for i in range(1, 21):
            push(-2.5 + 0.25 * i, 0.0, 0.78, 180.0)
        for i in range(1, 21):
            push(2.5 - 0.25 * i, 0.0, 0.78, 180.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 180.0)
        return obs

    for i in range(21):
        push(-2.5 + 0.25 * i, 0.0, 0.78, 0.0)

    if backward_return:
        for i in range(1, 21):
            push(2.5 - 0.25 * i, 0.0, 0.78, 0.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 0.0)
        return obs

    if sideways_return:
        for step in range(1, 3):
            push(2.5, 0.0, 0.78, 45.0 * step)
        for i in range(1, 21):
            push(2.5 - 0.25 * i, 0.0, 0.78, 90.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 90.0)
        return obs

    turn_steps = max(2, round(abs(turn_deg) / 45.0))
    for step in range(1, turn_steps + 1):
        z = 0.30 if (fall_on_turn and step == turn_steps) else 0.78
        push(2.5, 0.0, z, turn_sign * (turn_deg * step / turn_steps))

    if stop_before_return:
        target = 25.0 if end_early else max_time
        while t <= target:
            push(2.0, 0.0, 0.78, 180.0)
        return obs

    for i in range(1, 21):
        x = 2.5 - 0.25 * i
        y = 0.60 if (drift_on_return and i == 10) else 0.0
        contacts = (
            [{"geom_a": "wall-left", "geom_b": "foot", "depth": 0.02}]
            if (wall_on_return and i == 10)
            else []
        )
        yaw = 0.0 if (mixed_return and i > 10) else 180.0
        if mixed_return and i == 10:
            for k in range(1, 5):
                push(x, y, 0.78, 180.0 - 45.0 * k)
            continue
        push(x, y, 0.78, yaw, contacts)

    while t <= max_time:
        push(-2.5, 0.0, 0.78, 0.0 if mixed_return else 180.0)
    return obs


def _by_id(steps: list[dict]) -> dict[str, dict]:
    return {s["id"]: s for s in steps}


def _grade(obs, *, manifest=None, parameters=None):
    m = manifest if manifest is not None else MANIFEST
    p = parameters if parameters is not None else PARAMETERS
    steps, _ = verifier_run.grade(m, m["trial"], obs, None, WORLD, p)
    return _by_id(steps)


def test_valid_left_and_right_turn_round_trips_pass():
    for sign in (1.0, -1.0):
        res = _grade(_make_round_trip(turn_sign=sign))
        assert all(s["verdict"] == "PASS" for s in res.values()), res
        assert "time" in res["outbound-reached-turn-region"]["details"]


def test_slow_walking_50hz_passes_with_anchor_deadband():
    obs: list[dict] = []
    dt = 0.02
    v = 0.20  # 0.004 m/step < 0.005 m deadband
    t = 0.0
    x = -2.5
    while x < 2.5:
        obs.append(_obs(t, x, 0.0, 0.78, 0.0))
        x = min(2.5, x + v * dt)
        t += dt
    for step in range(1, 181):
        obs.append(_obs(t, 2.5, 0.0, 0.78, float(step)))
        t += dt
    while x > -2.5:
        obs.append(_obs(t, x, 0.0, 0.78, 180.0))
        x = max(-2.5, x - v * dt)
        t += dt
    obs.append(_obs(t, -2.5, 0.0, 0.78, 180.0))
    res = _grade(obs)
    assert res["return-forward-travel"]["verdict"] == "PASS", res["return-forward-travel"]
    assert res["round-trip-completed"]["verdict"] == "PASS", res["round-trip-completed"]


def test_skip_outbound_fails():
    res = _grade(_make_round_trip(skip_outbound=True))
    assert res["outbound-reached-turn-region"]["verdict"] == "FAIL"
    assert res["turnaround-completed"]["verdict"] == "FAIL"
    assert res["return-forward-travel"]["verdict"] == "FAIL"
    assert res["round-trip-completed"]["verdict"] == "FAIL"


def test_turn_at_start_fails():
    res = _grade(_make_round_trip(turn_at_start=True))
    assert res["outbound-reached-turn-region"]["verdict"] == "PASS"
    assert res["turnaround-completed"]["verdict"] == "FAIL"
    assert res["round-trip-completed"]["verdict"] == "FAIL"


def test_backward_return_fails_turn_and_forward_mode():
    res = _grade(_make_round_trip(backward_return=True))
    assert res["outbound-reached-turn-region"]["verdict"] == "PASS"
    assert res["turnaround-completed"]["verdict"] == "FAIL"
    assert res["return-forward-travel"]["verdict"] == "FAIL"
    assert res["round-trip-completed"]["verdict"] == "FAIL"


def test_brief_region_dip_and_reentry_still_passes():
    obs: list[dict] = []
    t = 0.0
    for i in range(17):
        obs.append(_obs(t, -2.5 + 0.25 * i, 0.0, 0.78, 0.0))
        t += 0.5
    # Brief dip back outside turn-region (1.50 -> 1.45 -> 2.00)
    obs.append(_obs(t, 1.45, 0.0, 0.78, 0.0))
    t += 0.5
    obs.append(_obs(t, 2.0, 0.0, 0.78, 0.0))
    t += 0.5
    for step in range(1, 5):
        obs.append(_obs(t, 2.0, 0.0, 0.78, 45.0 * step))
        t += 0.5
    for i in range(1, 19):
        obs.append(_obs(t, 2.0 - 0.25 * i, 0.0, 0.78, 180.0))
        t += 0.5
    res = _grade(obs)
    assert res["turnaround-completed"]["verdict"] == "PASS", res["turnaround-completed"]
    assert res["return-forward-travel"]["verdict"] == "PASS", res["return-forward-travel"]
    assert res["round-trip-completed"]["verdict"] == "PASS", res["round-trip-completed"]


def test_extra_spin_540_and_spin_reverse_fail_turnaround():
    res = _grade(_make_round_trip(turn_deg=540.0))
    assert res["turnaround-completed"]["verdict"] == "FAIL"
    assert res["round-trip-completed"]["verdict"] == "FAIL"

    # Spin +360 then -180 inside turn-region (net +180, total path 540).
    obs: list[dict] = []
    t = 0.0
    for i in range(21):
        obs.append(_obs(t, -2.5 + 0.25 * i, 0.0, 0.78, 0.0))
        t += 0.5
    for step in range(1, 9):
        obs.append(_obs(t, 2.5, 0.0, 0.78, 45.0 * step))
        t += 0.5
    for step in range(1, 5):
        obs.append(_obs(t, 2.5, 0.0, 0.78, 360.0 - 45.0 * step))
        t += 0.5
    for i in range(1, 21):
        obs.append(_obs(t, 2.5 - 0.25 * i, 0.0, 0.78, 180.0))
        t += 0.5
    res_rev = _grade(obs)
    assert res_rev["turnaround-completed"]["verdict"] == "FAIL"
    assert "cumulative" in res_rev["turnaround-completed"]["summary"]


def test_wrong_turn_direction_fails_without_positive_margin():
    p = copy.deepcopy(PARAMETERS)
    p["phases"][1]["turn_direction"] = "left"
    res = _grade(_make_round_trip(turn_sign=-1.0), parameters=p)
    assert res["turnaround-completed"]["verdict"] == "FAIL"
    assert "direction" in res["turnaround-completed"]["summary"]
    assert "margin" not in res["turnaround-completed"].get("details", {})


def test_sideways_return_fails():
    res = _grade(_make_round_trip(sideways_return=True))
    assert res["turnaround-completed"]["verdict"] == "FAIL"
    assert res["return-forward-travel"]["verdict"] == "FAIL"


def test_mixed_forward_then_backward_return_fails():
    res = _grade(_make_round_trip(mixed_return=True))
    assert res["return-forward-travel"]["verdict"] == "FAIL"
    assert res["round-trip-completed"]["verdict"] == "FAIL"


def test_premature_completion_fails_or_inconclusive_when_truncated():
    full = _grade(_make_round_trip(stop_before_return=True, end_early=False))
    assert full["outbound-reached-turn-region"]["verdict"] == "PASS"
    assert full["turnaround-completed"]["verdict"] == "PASS"
    assert full["return-forward-travel"]["verdict"] == "FAIL"
    assert full["round-trip-completed"]["verdict"] == "FAIL"

    early = _grade(_make_round_trip(stop_before_return=True, end_early=True))
    assert early["round-trip-completed"]["verdict"] == "INCONCLUSIVE"


def test_missing_zero_or_overflowing_quaternion_is_inconclusive_not_fail():
    assert phases.normalize_quaternion([1e200, 0.0, 0.0, 0.0]) is None
    assert phases.body_forward_xy((0.0, 0.0, 0.0, 0.0)) is None

    missing = _grade(_make_round_trip(omit_quat=True))
    assert missing["turnaround-completed"]["verdict"] == "INCONCLUSIVE"
    assert missing["return-forward-travel"]["verdict"] == "INCONCLUSIVE"
    assert missing["round-trip-completed"]["verdict"] == "INCONCLUSIVE"

    zero_obs = _make_round_trip()
    zero_obs[5]["values"]["base_pose"]["quaternion"] = [0.0, 0.0, 0.0, 0.0]
    zero = _grade(zero_obs)
    assert zero["turnaround-completed"]["verdict"] == "INCONCLUSIVE"
    assert zero["return-forward-travel"]["verdict"] == "INCONCLUSIVE"
    assert zero["round-trip-completed"]["verdict"] == "INCONCLUSIVE"

    ovf_obs = _make_round_trip()
    ovf_obs[5]["values"]["base_pose"]["quaternion"] = [1e200, 0.0, 0.0, 0.0]
    ovf = _grade(ovf_obs)
    assert ovf["turnaround-completed"]["verdict"] == "INCONCLUSIVE"
    assert ovf["return-forward-travel"]["verdict"] == "INCONCLUSIVE"
    assert ovf["round-trip-completed"]["verdict"] == "INCONCLUSIVE"


def test_discontinuous_position_and_yaw_jumps_are_inconclusive():
    pos_jump = _make_round_trip()
    pos_jump[2]["values"]["base_pose"]["position"] = [2.5, 0.0, 0.78]
    pos_jump[2]["time_s"] = 0.6
    res_pos = _grade(pos_jump)
    assert res_pos["round-trip-completed"]["verdict"] == "INCONCLUSIVE"

    yaw_jump = _make_round_trip()
    yaw_jump[22]["values"]["base_pose"]["quaternion"] = _quat_yaw(180.0)
    res_yaw = _grade(yaw_jump)
    assert res_yaw["outbound-reached-turn-region"]["verdict"] == "PASS"
    assert res_yaw["turnaround-completed"]["verdict"] == "INCONCLUSIVE"
    assert res_yaw["round-trip-completed"]["verdict"] == "INCONCLUSIVE"


def test_safety_checks_cover_whole_round_trip():
    assert (
        _grade(_make_round_trip(wall_on_return=True))["round-trip-wall-contact"]["verdict"]
        == "FAIL"
    )
    assert (
        _grade(_make_round_trip(drift_on_return=True))["round-trip-route-limit"]["verdict"]
        == "FAIL"
    )
    assert _grade(_make_round_trip(fall_on_turn=True))["round-trip-fall"]["verdict"] == "FAIL"


def test_missing_phase_thresholds_never_cause_false_fail():
    m_tol = copy.deepcopy(MANIFEST)
    del m_tol["parameters"]["turn_tolerance_deg"]
    res = _grade(_make_round_trip(), manifest=m_tol)
    assert res["outbound-reached-turn-region"]["verdict"] == "PASS"
    assert res["turnaround-completed"]["verdict"] == "NOT_EVALUATED"
    assert res["turnaround-completed"]["reason"] == "missing_threshold"
    assert res["return-forward-travel"]["verdict"] == "INCONCLUSIVE"
    assert res["round-trip-completed"]["verdict"] == "NOT_EVALUATED"
    assert res["round-trip-completed"]["reason"] == "missing_threshold"

    m_db = copy.deepcopy(MANIFEST)
    del m_db["parameters"]["movement_deadband"]
    res_db = _grade(_make_round_trip(), manifest=m_db)
    assert res_db["return-forward-travel"]["verdict"] == "NOT_EVALUATED"
    assert res_db["return-forward-travel"]["reason"] == "missing_threshold"
    assert res_db["round-trip-completed"]["verdict"] == "NOT_EVALUATED"
    assert res_db["round-trip-completed"]["reason"] == "missing_threshold"


def test_backward_mode_reusable_for_sibling_scenario():
    p = copy.deepcopy(PARAMETERS)
    p["phases"] = [
        {"id": "outbound", "kind": "reach-region", "region": "turn-region"},
        {
            "id": "return",
            "kind": "return-to-region",
            "region": "return-region",
            "motion_mode": "backward",
            "fraction_limit": "min_forward_fraction",
            "deadband_limit": "movement_deadband",
        },
    ]
    p["checks"] = [c for c in p["checks"] if c["evaluator"] != "turnaround-completed"]
    res_back = _grade(_make_round_trip(backward_return=True), parameters=p)
    assert res_back["return-forward-travel"]["verdict"] == "PASS"
    assert res_back["round-trip-completed"]["verdict"] == "PASS"

    res_fwd = _grade(_make_round_trip(turn_sign=1.0), parameters=p)
    assert res_fwd["return-forward-travel"]["verdict"] == "FAIL"


def test_write_run_and_path_map_emit_valid_outputs(tmp_path: Path):
    obs = _make_round_trip()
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
        started_at="2026-12-19T12:00:00Z",
        completed_at="2026-12-19T12:01:00Z",
        world=WORLD,
        parameters=PARAMETERS,
    )
    assert len(written) == 1
    doc = json.loads(written[0].read_text("utf-8"))
    assert all(s["verdict"] == "PASS" for s in doc["scenario"]["steps"])

    svg = (out_dir / path_map.PATH_MAP_FILENAME).read_text("utf-8")
    assert "turn-region" in svg
    assert "return-region" in svg
    assert ">Exit<" not in svg
    assert "Exit pass" not in svg
