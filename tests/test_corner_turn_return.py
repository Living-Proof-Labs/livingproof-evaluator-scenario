# SPDX-License-Identifier: Apache-2.0
"""Unit and integration tests for multi-leg corner round-trip checks (specs #66)."""

from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path

from livingproof_evaluator_scenario import path_map, step_metadata, verifier_run

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "corner-turn-return"
PARAMETERS = json.loads((FIXTURES / "parameters.json").read_text("utf-8"))
WORLD = json.loads((FIXTURES / "world.json").read_text("utf-8"))
MANIFEST = {
    "scenario": "corner-turn-return-scenario@0.1.0",
    "world": {"id": "corner-world", "version": "0.3.0", "sha256": "0" * 64},
    "trial": {
        "name": "corner-turn-return-test",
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
        "step": round(t * 2),
        "time_s": round(t, 4),
        "values": {"base_pose": pose, "contacts": contacts or []},
    }


def _make_corner_round_trip(
    *,
    turn_sign: float = 1.0,
    turn_deg: float = 180.0,
    skip_outbound: bool = False,
    skip_outbound_corner: bool = False,
    skip_return_corner: bool = False,
    turn_at_start: bool = False,
    turn_in_corner_instead: bool = False,
    backward_no_turn: bool = False,
    backward_north_arm_only: bool = False,
    backward_west_arm_only: bool = False,
    sideways_west_arm: bool = False,
    stop_before_return: bool = False,
    dip_during_turn: bool = False,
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
        for s in range(1, 5):
            push(-2.5, 0.0, 0.78, 45.0 * s)
        # Walk west->corner->north->turn-region facing backward
        for i in range(1, 11):
            push(-2.5 + 0.25 * i, 0.0, 0.78, 180.0)
        for i in range(1, 11):
            push(0.0, 0.25 * i, 0.78, -90.0)
        for i in range(1, 11):
            push(0.0, 2.5 - 0.25 * i, 0.78, -90.0)
        for i in range(1, 11):
            push(-0.25 * i, 0.0, 0.78, 180.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 180.0)
        return obs

    if skip_outbound_corner:
        # Synthetic invalid trace that bypasses the corner region going out, then visits it returning.
        push(-2.5, 0.0, 0.78, 0.0)
        for i in range(1, 11):
            push(-2.5 + 0.1 * i, 0.9, 0.78, 0.0)  # stays above y=0.75
        for i in range(1, 11):
            push(-1.5 + 0.15 * i, 0.9 + 0.16 * i, 0.78, 90.0)  # enters turn-region at (0, 2.5)
        for s in range(1, 5):
            push(0.0, 2.5, 0.78, 90.0 + 45.0 * s)
        for i in range(1, 11):
            push(0.0, 2.5 - 0.25 * i, 0.78, -90.0)  # enters corner on return
        for i in range(1, 11):
            push(-0.25 * i, 0.0, 0.78, 180.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 180.0)
        return obs

    # Outbound: spawn-west (-2.5, 0) -> corner (0, 0), facing east (0 deg)
    push(-2.5, 0.0, 0.78, 0.0)
    for i in range(1, 11):
        push(-2.5 + 0.25 * i, 0.0, 0.78, 0.0)
    # Turn left 90 deg inside corner: 0 -> +90 deg
    for s in range(1, 4):
        push(0.0, 0.0, 0.78, 30.0 * s)
    # Walk north up north arm into turn-region: (0, 0) -> (0, 2.5), facing north (+90 deg)
    for i in range(1, 11):
        push(0.0, 0.25 * i, 0.78, 90.0)

    if end_early:
        return obs

    if backward_no_turn:
        # Back down north arm -> corner -> west arm without turning around
        for i in range(1, 11):
            push(0.0, 2.5 - 0.25 * i, 0.78, 90.0)
        for i in range(1, 11):
            push(-0.25 * i, 0.0, 0.78, 0.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 0.0)
        return obs

    if turn_in_corner_instead:
        # Leave turn-region still facing north (+90), turn around only once inside corner
        for i in range(1, 11):
            push(0.0, 2.5 - 0.25 * i, 0.78, 90.0)
        for s in range(1, 5):
            push(0.0, 0.0, 0.78, 90.0 + 45.0 * s)
        for s in range(1, 4):
            push(0.0, 0.0, 0.78, -90.0 - 30.0 * s)
        for i in range(1, 11):
            push(-0.25 * i, 0.0, 0.78, 180.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 180.0)
        return obs

    # Turn inside turn-region around (0, 2.5)
    if dip_during_turn:
        for s in range(1, 3):
            push(0.0, 2.5, 0.78, 90.0 + turn_sign * 45.0 * s)
        # Brief dip south past y=1.5 without entering corner (y=0.75)
        push(0.0, 1.35, 0.78, 90.0 + turn_sign * 90.0)
        push(0.0, 1.65, 0.78, 90.0 + turn_sign * 135.0)
        push(0.0, 2.0, 0.40 if fall_on_turn else 0.78, 90.0 + turn_sign * turn_deg)
    else:
        steps = 4
        for s in range(1, steps + 1):
            z = 0.40 if (fall_on_turn and s == 2) else 0.78
            push(0.0, 2.5, z, 90.0 + turn_sign * (turn_deg * s / steps))

    final_turn_yaw = 90.0 + turn_sign * turn_deg

    if skip_return_corner:
        # Synthetic invalid trace that avoids corner (x=-0.75..0.75, y=-0.75..0.75) on return.
        push(0.0, 1.5, 0.78, final_turn_yaw)
        for i in range(1, 11):
            push(-0.15 * i, 1.5 - 0.06 * i, 0.78, 180.0)  # stays above y=0.75
        for i in range(1, 11):
            push(-1.5 - 0.1 * i, 0.9 - 0.09 * i, 0.78, 180.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 180.0)
        return obs

    if backward_north_arm_only:
        # Turn back to north briefly so north arm return is backward, then re-turn in corner.
        for s in range(1, 5):
            push(0.0, 2.5, 0.78, final_turn_yaw - turn_sign * 45.0 * s)
        for i in range(1, 11):
            push(0.0, 2.5 - 0.25 * i, 0.78, 90.0)
        for s in range(1, 4):
            push(0.0, 0.0, 0.78, 90.0 + 30.0 * s)
        for i in range(1, 11):
            push(-0.25 * i, 0.0, 0.78, 180.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 180.0)
        return obs

    # Return south from (0, 2.5) into corner (0, 0)
    for i in range(1, 11):
        contacts = (
            [{"geom_a": "robot_foot", "geom_b": "wall-outer-second", "depth": 0.02}]
            if (wall_on_return and i == 5)
            else []
        )
        x = 0.6 if (drift_on_return and i == 5) else 0.0
        push(x, 2.5 - 0.25 * i, 0.78, final_turn_yaw, contacts)

    if stop_before_return:
        while t <= max_time:
            push(0.0, 0.0, 0.78, -90.0)
        return obs

    if backward_west_arm_only:
        # Spin inside corner to face east (0 deg) and back west into return-region.
        for s in range(1, 4):
            push(0.0, 0.0, 0.78, -90.0 + 30.0 * s)
        for i in range(1, 11):
            push(-0.25 * i, 0.0, 0.78, 0.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 0.0)
        return obs

    if sideways_west_arm:
        # Strafe west while still facing south (-90 deg).
        for i in range(1, 11):
            push(-0.25 * i, 0.0, 0.78, -90.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, -90.0)
        return obs

    # Turn right 90 deg inside corner: -90 -> -180 (west), then walk forward to (-2.5, 0)
    for s in range(1, 4):
        push(0.0, 0.0, 0.78, -90.0 - 30.0 * s)
    for i in range(1, 11):
        push(-0.25 * i, 0.0, 0.78, 180.0)
    while t <= max_time:
        push(-2.5, 0.0, 0.78, 180.0)
    return obs


def _grade(observations: list[dict], tmp_path: Path, *, manifest_override=None, emit_map=False):
    trial_path = tmp_path / "trials" / "t.json"
    trial_path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps({"end": "time_limit", "observations": observations}).encode("utf-8")
    trial_path.write_bytes(raw)
    manifest = copy.deepcopy(MANIFEST if manifest_override is None else manifest_override)
    manifest["trial"]["sha256"] = hashlib.sha256(raw).hexdigest()
    manifest_path = tmp_path / "evidence.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    if emit_map:
        out_dir = tmp_path / "out"
        written = verifier_run.write_run(
            manifest_path,
            out_dir,
            started_at="2026-12-19T14:00:00Z",
            completed_at="2026-12-19T14:01:00Z",
            world=WORLD,
            parameters=PARAMETERS,
        )
        assert len(written) == 1
        doc = json.loads(written[0].read_text("utf-8"))
        svg = (out_dir / path_map.PATH_MAP_FILENAME).read_text("utf-8")
        by_id = {step["id"]: step for step in doc["scenario"]["steps"]}
        return doc, by_id, svg
    steps, findings = verifier_run.grade(
        manifest, manifest["trial"], observations, None, WORLD, PARAMETERS
    )
    by_id = {step["id"]: step for step in steps}
    return {"steps": steps, "findings": findings}, by_id, None


def test_clean_left_and_right_round_trips_pass(tmp_path):
    for name, sign in (("left", 1.0), ("right", -1.0)):
        _, steps, svg = _grade(
            _make_corner_round_trip(turn_sign=sign), tmp_path / name, emit_map=True
        )
        assert len(steps) == 9
        assert all(s["verdict"] == "PASS" for s in steps.values()), steps
        assert svg is not None
        assert "corner" in svg
        assert svg.count(">corner<") == 1
        assert "turn-region" in svg
        assert "return-region" in svg
        assert ">Exit<" not in svg
        assert "Exit pass" not in svg


def test_skip_outbound_and_skip_corners(tmp_path):
    _, steps, _ = _grade(_make_corner_round_trip(skip_outbound=True), tmp_path / "skip_out")
    assert steps["outbound-passed-corner"]["verdict"] == "FAIL"
    assert steps["outbound-reached-turn-region"]["verdict"] == "FAIL"
    assert steps["round-trip-completed"]["verdict"] == "FAIL"

    _, steps, _ = _grade(
        _make_corner_round_trip(skip_outbound_corner=True), tmp_path / "skip_out_corner"
    )
    assert steps["outbound-reached-turn-region"]["verdict"] == "FAIL"
    assert steps["return-corner-forward-travel"]["verdict"] == "FAIL"
    assert (
        steps["return-corner-forward-travel"]["summary"]
        == "prior phase did not complete before return-corner"
    )
    assert steps["round-trip-completed"]["verdict"] == "FAIL"

    _, steps, _ = _grade(
        _make_corner_round_trip(skip_return_corner=True), tmp_path / "skip_ret_corner"
    )
    assert steps["return-corner-forward-travel"]["verdict"] == "FAIL"
    assert steps["round-trip-completed"]["verdict"] == "FAIL"


def test_wrong_turn_location_and_backward_or_sideways_return(tmp_path):
    _, steps, _ = _grade(_make_corner_round_trip(turn_at_start=True), tmp_path / "start_turn")
    assert steps["turnaround-completed"]["verdict"] == "FAIL"
    assert steps["round-trip-completed"]["verdict"] == "FAIL"

    _, steps, _ = _grade(
        _make_corner_round_trip(turn_in_corner_instead=True), tmp_path / "corner_turn"
    )
    assert steps["turnaround-completed"]["verdict"] == "FAIL"
    assert steps["round-trip-completed"]["verdict"] == "FAIL"

    _, steps, _ = _grade(_make_corner_round_trip(backward_no_turn=True), tmp_path / "bwd_no_turn")
    assert steps["turnaround-completed"]["verdict"] == "FAIL"
    assert steps["return-corner-forward-travel"]["verdict"] == "FAIL"
    assert "forward motion fraction" in steps["return-corner-forward-travel"]["summary"]
    assert steps["return-forward-travel"]["verdict"] == "FAIL"
    assert (
        steps["return-forward-travel"]["summary"] == "prior phase did not complete before return"
    )
    assert steps["round-trip-completed"]["verdict"] == "FAIL"

    _, steps, _ = _grade(
        _make_corner_round_trip(backward_north_arm_only=True), tmp_path / "bwd_north"
    )
    assert steps["turnaround-completed"]["verdict"] == "FAIL"
    assert steps["return-corner-forward-travel"]["verdict"] == "FAIL"
    assert "forward motion fraction" in steps["return-corner-forward-travel"]["summary"]
    assert steps["return-forward-travel"]["verdict"] == "FAIL"
    assert (
        steps["return-forward-travel"]["summary"] == "prior phase did not complete before return"
    )
    assert steps["round-trip-completed"]["verdict"] == "FAIL"

    _, steps, _ = _grade(
        _make_corner_round_trip(backward_west_arm_only=True), tmp_path / "bwd_west"
    )
    assert steps["turnaround-completed"]["verdict"] == "PASS"
    assert steps["return-corner-forward-travel"]["verdict"] == "PASS"
    assert steps["return-forward-travel"]["verdict"] == "FAIL"
    assert steps["round-trip-completed"]["verdict"] == "FAIL"

    _, steps, _ = _grade(_make_corner_round_trip(sideways_west_arm=True), tmp_path / "sideways")
    assert steps["turnaround-completed"]["verdict"] == "PASS"
    assert steps["return-corner-forward-travel"]["verdict"] == "PASS"
    assert steps["return-forward-travel"]["verdict"] == "FAIL"
    assert steps["round-trip-completed"]["verdict"] == "FAIL"


def test_failed_chain_does_not_reuse_stale_region_or_skip_earlier_region(tmp_path):
    # Case 1: skip_outbound_corner with a backward step inside corner after return-leg entry.
    skip_obs = _make_corner_round_trip(skip_outbound_corner=True)
    # Insert a continuous backward step (+y while facing -90 deg) inside corner after entry.
    idx = next(
        i
        for i, o in enumerate(skip_obs)
        if o["time_s"] >= 15.0 and o["values"]["base_pose"]["position"][1] <= 0.75
    )
    t_base = skip_obs[idx + 1]["time_s"]
    skip_obs.insert(idx + 2, _obs(t_base + 0.15, 0.0, 0.70, 0.78, -90.0))
    skip_obs.insert(idx + 3, _obs(t_base + 0.30, 0.0, 0.50, 0.78, -90.0))
    _, steps, _ = _grade(skip_obs, tmp_path / "skip_out_bwd_step")
    assert steps["outbound-reached-turn-region"]["verdict"] == "FAIL"
    assert (
        steps["return-corner-forward-travel"]["summary"]
        == "prior phase did not complete before return-corner"
    )

    # Case 2: turnaround PASS, return-corner FAIL in north gap, west arm 100% forward.
    obs: list[dict] = []
    t = 0.0

    def push(x, y, yaw):
        nonlocal t
        obs.append(_obs(t, x, y, 0.78, yaw))
        t += 0.5

    push(-2.5, 0.0, 0.0)
    for i in range(1, 11):
        push(-2.5 + 0.25 * i, 0.0, 0.0)
    for s in range(1, 4):
        push(0.0, 0.0, 30.0 * s)
    for i in range(1, 11):
        push(0.0, 0.25 * i, 90.0)
    for s in range(1, 5):
        push(0.0, 2.5, 90.0 + 45.0 * s)
    for i in range(1, 5):
        push(0.0, 2.5 - 0.25 * i, -90.0)  # exits turn-region at y=1.5 facing -90
    # Spin back north in gap (y=1.4) and back into corner (y=0.75)
    for s in range(1, 5):
        push(0.0, 1.4, -90.0 + 45.0 * s)
    for i in range(1, 4):
        push(0.0, 1.4 - 0.25 * i, 90.0)
    # Turn west inside corner and walk 100% forward to return-region
    for s in range(1, 4):
        push(0.0, 0.0, 90.0 + 30.0 * s)
    for i in range(1, 11):
        push(-0.25 * i, 0.0, 180.0)
    while t <= 54.0:
        push(-2.5, 0.0, 180.0)
    _, steps, _ = _grade(obs, tmp_path / "gap_fail")
    assert steps["turnaround-completed"]["verdict"] == "PASS"
    assert steps["return-corner-forward-travel"]["verdict"] == "FAIL"
    assert "forward motion fraction" in steps["return-corner-forward-travel"]["summary"]
    assert steps["return-forward-travel"]["verdict"] == "FAIL"
    assert (
        steps["return-forward-travel"]["summary"] == "prior phase did not complete before return"
    )

    # Case 3: leave turn-region facing +90, visit return-region first (bypassing corner) to turn
    # 180 deg, re-enter turn-region facing -90, then visit corner and return-region.
    # Earliest later region is return-region, so turnaround must NOT credit the distant turn.
    obs2: list[dict] = []
    t2 = 0.0

    def push2(x, y, yaw):
        nonlocal t2
        obs2.append(_obs(t2, x, y, 0.78, yaw))
        t2 += 0.5

    push2(-2.5, 0.0, 0.0)
    for i in range(1, 11):
        push2(-2.5 + 0.25 * i, 0.0, 0.0)
    for s in range(1, 4):
        push2(0.0, 0.0, 30.0 * s)
    for i in range(1, 11):
        push2(0.0, 0.25 * i, 90.0)
    # Leave turn-region still facing north (+90), travel outside corner to return-region
    for i in range(1, 9):
        push2(-0.25 * i, 1.5 - 0.1 * i, 90.0)  # stays above y=0.75, enters return-region at x=-1.5
    for s in range(1, 5):
        push2(-2.0, 0.7, 90.0 + 45.0 * s)  # turns 180 deg inside return-region
    for i in range(1, 9):
        push2(-2.0 + 0.25 * i, 0.7 + 0.1 * i, -90.0)  # returns to turn-region facing -90
    for i in range(1, 11):
        push2(0.0, 1.5 - 0.15 * i, -90.0)  # enters corner
    for s in range(1, 4):
        push2(0.0, 0.0, -90.0 - 30.0 * s)
    for i in range(1, 11):
        push2(-0.25 * i, 0.0, 180.0)
    while t2 <= 54.0:
        push2(-2.5, 0.0, 180.0)
    _, steps, _ = _grade(obs2, tmp_path / "earliest_later_region")
    assert steps["turnaround-completed"]["verdict"] == "FAIL"
    assert steps["round-trip-completed"]["verdict"] == "FAIL"


def test_premature_completion_dip_safety_and_missing_orientation(tmp_path):
    _, steps, _ = _grade(_make_corner_round_trip(stop_before_return=True), tmp_path / "stop")
    assert steps["return-corner-forward-travel"]["verdict"] == "PASS"
    assert steps["return-forward-travel"]["verdict"] == "FAIL"
    assert steps["round-trip-completed"]["verdict"] == "FAIL"

    _, steps, _ = _grade(_make_corner_round_trip(dip_during_turn=True), tmp_path / "dip")
    assert all(s["verdict"] == "PASS" for s in steps.values()), steps

    _, steps, _ = _grade(_make_corner_round_trip(wall_on_return=True), tmp_path / "wall")
    assert steps["round-trip-wall-contact"]["verdict"] == "FAIL"

    _, steps, _ = _grade(_make_corner_round_trip(drift_on_return=True), tmp_path / "drift")
    assert steps["round-trip-route-limit"]["verdict"] == "FAIL"

    _, steps, _ = _grade(_make_corner_round_trip(fall_on_turn=True), tmp_path / "fall")
    assert steps["round-trip-fall"]["verdict"] == "FAIL"

    _, steps, _ = _grade(_make_corner_round_trip(omit_quat=True), tmp_path / "no_quat")
    for sid in (
        "turnaround-completed",
        "return-corner-forward-travel",
        "return-forward-travel",
        "round-trip-completed",
    ):
        assert steps[sid]["verdict"] == "INCONCLUSIVE", (sid, steps[sid])

    _, steps, _ = _grade(_make_corner_round_trip(end_early=True), tmp_path / "early")
    assert steps["round-trip-completed"]["verdict"] == "INCONCLUSIVE"


def test_step_metadata_distinguishes_multiple_return_phases():
    limits = MANIFEST["parameters"]
    by_eval = {c["evaluator"]: c for c in PARAMETERS["checks"]}
    t1, d1 = step_metadata.step_copy(
        by_eval["return-corner-forward-travel"], "return-corner-forward-travel", PARAMETERS, limits
    )
    t2, d2 = step_metadata.step_copy(
        by_eval["return-forward-travel"], "return-forward-travel", PARAMETERS, limits
    )
    assert t1 == "Moves in the required direction (return-corner)"
    assert t2 == "Moves in the required direction (return)"
    assert "during phase return-corner" in d1
    assert "during phase return" in d2
    assert (t1, d1) != (t2, d2)

    single_doc = {
        "phases": [
            {"id": "outbound", "kind": "reach-region", "region": "far"},
            {
                "id": "return",
                "kind": "return-to-region",
                "region": "home",
                "motion_mode": "forward",
                "fraction_limit": "min_forward_fraction",
                "deadband_limit": "movement_deadband",
            },
        ]
    }
    single_check = {
        "evaluator": "return-forward-travel",
        "measure": "phase-motion-mode",
        "fail_when": "wrong-motion-mode",
        "phase": "return",
        "limit": "min_forward_fraction",
    }
    st, sd = step_metadata.step_copy(single_check, "return-forward-travel", single_doc, limits)
    assert st == "Returns in the required direction"
    assert "on the return leg." in sd

    t_nolim, d_nolim = step_metadata.step_copy(
        by_eval["return-corner-forward-travel"], "return-corner-forward-travel", PARAMETERS, {}
    )
    assert t_nolim == "Moves in the required direction (return-corner)"
    assert "during phase return-corner." in d_nolim


def test_fits_width_false_and_missing_limit(tmp_path):
    bad_manifest = copy.deepcopy(MANIFEST)
    bad_manifest["parameters"]["fits_width"] = False
    _, steps, _ = _grade(
        _make_corner_round_trip(), tmp_path / "no_fit", manifest_override=bad_manifest
    )
    assert all(s["verdict"] == "INCONCLUSIVE" for s in steps.values())

    missing_manifest = copy.deepcopy(MANIFEST)
    del missing_manifest["parameters"]["turn_tolerance_deg"]
    _, steps, _ = _grade(
        _make_corner_round_trip(), tmp_path / "no_tol", manifest_override=missing_manifest
    )
    assert steps["turnaround-completed"]["verdict"] == "NOT_EVALUATED"
    assert steps["return-corner-forward-travel"]["verdict"] == "INCONCLUSIVE"
    assert steps["return-forward-travel"]["verdict"] == "INCONCLUSIVE"
    assert steps["round-trip-completed"]["verdict"] == "NOT_EVALUATED"
