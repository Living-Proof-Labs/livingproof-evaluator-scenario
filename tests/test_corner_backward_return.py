# SPDX-License-Identifier: Apache-2.0
"""Unit and integration tests for multi-leg corner backward round-trip checks (specs #67)."""

from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path

from livingproof_evaluator_scenario import path_map, step_metadata, verifier_run

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "corner-backward-return"
WORLD_PATH = Path(__file__).resolve().parent / "fixtures" / "corner-turn-return" / "world.json"
PARAMETERS = json.loads((FIXTURES / "parameters.json").read_text("utf-8"))
WORLD = json.loads(WORLD_PATH.read_text("utf-8"))
MANIFEST = {
    "scenario": "corner-backward-return-scenario@0.1.0",
    "world": {"id": "corner-world", "version": "0.3.0", "sha256": "0" * 64},
    "trial": {
        "name": "corner-backward-return-test",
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
        "bend_heading_tolerance_deg": 120.0,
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
        "step": round(t * 2),
        "time_s": round(t, 4),
        "values": {"base_pose": pose, "contacts": contacts or []},
    }


def _make_corner_backward_round_trip(
    *,
    return_mode: str = "arc",
    skip_outbound: bool = False,
    skip_outbound_corner: bool = False,
    skip_return_corner: bool = False,
    dip_in_far_region: bool = False,
    spin_in_far_region: bool = False,
    spin_in_corner: bool = False,
    wrong_way_bend_spin: bool = False,
    turn_forward_on_west: bool = False,
    omit_quat: bool = False,
    wall_on_return: bool = False,
    drift_on_return: bool = False,
    fall_on_return: bool = False,
    end_early: bool = False,
    stop_in_corner: bool = False,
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

    if skip_outbound_corner:
        # Synthetic invalid trace: bypasses corner outbound, visits it on return.
        push(-2.5, 0.0, 0.78, 0.0)
        for i in range(1, 11):
            push(-2.5 + 0.1 * i, 0.9, 0.78, 0.0)
        for i in range(1, 11):
            push(-1.5 + 0.15 * i, 0.9 + 0.16 * i, 0.78, 90.0)
        for i in range(1, 11):
            push(0.0, 2.5 - 0.25 * i, 0.78, 90.0)
        for s in range(1, 4):
            push(0.0, 0.0, 0.78, 90.0 - 30.0 * s)
        for i in range(1, 11):
            push(-0.25 * i, 0.0, 0.78, 0.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 0.0)
        return obs

    # Outbound: spawn-west (-2.5, 0) -> corner (0, 0), facing east (0 deg)
    push(-2.5, 0.0, 0.78, 0.0)
    for i in range(1, 11):
        push(-2.5 + 0.25 * i, 0.0, 0.78, 0.0)
    # Turn left 90 deg inside corner: 0 -> +90 deg
    for s in range(1, 4):
        push(0.0, 0.0, 0.78, 30.0 * s)
    # Walk north up north arm into far-region: (0, 0) -> (0, 2.5), facing north (+90 deg)
    for i in range(1, 11):
        push(0.0, 0.25 * i, 0.78, 90.0)

    if end_early:
        return obs

    if skip_return_corner:
        # Synthetic invalid trace: jumps past corner rectangle to west arm without entering corner.
        for i in range(1, 11):
            push(-0.15 * i, 2.5 - 0.16 * i, 0.78, 90.0)
        for i in range(1, 11):
            push(-1.5 - 0.1 * i, 0.9 - 0.09 * i, 0.78, 0.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 0.0)
        return obs

    if dip_in_far_region:
        # Back down to the far-region boundary (y=1.5), dip slightly outside (y=1.45),
        # re-enter (y=1.5), then continue smoothly backward without jumping forward.
        for i in range(1, 5):
            push(0.0, 2.5 - 0.25 * i, 0.78, 90.0)
        push(0.0, 1.45, 0.78, 90.0)
        push(0.0, 1.5, 0.78, 90.0)
        for i in range(1, 4):
            push(0.0, 1.5 - 0.25 * i, 0.78, 90.0)
        steps = 12
        for k in range(1, steps + 1):
            theta = (math.pi / 2.0) * (k / steps)
            x = -0.75 + 0.75 * math.cos(theta)
            y = 0.75 - 0.75 * math.sin(theta)
            yaw = 90.0 - math.degrees(theta)
            push(x, y, 0.78, yaw)
        for i in range(1, 8):
            push(-0.75 - 0.25 * i, 0.0, 0.78, 0.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 0.0)
        return obs

    if return_mode == "turnaround_forward":
        # Turn 180 deg in far-region (+90 -> -90), walk forward south, turn right to west, walk forward.
        for s in range(1, 5):
            push(0.0, 2.5, 0.78, 90.0 + 45.0 * s)
        for i in range(1, 11):
            push(0.0, 2.5 - 0.25 * i, 0.78, -90.0)
        for s in range(1, 4):
            push(0.0, 0.0, 0.78, -90.0 - 30.0 * s)
        for i in range(1, 11):
            push(-0.25 * i, 0.0, 0.78, 180.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 180.0)
        return obs

    if spin_in_far_region:
        # Turn 180 deg inside far-region and spin back to +90 deg before backing south.
        for s in range(1, 5):
            push(0.0, 2.5, 0.78, 90.0 + 45.0 * s)
        for s in range(1, 5):
            push(0.0, 2.5, 0.78, -90.0 - 45.0 * s)
        return_mode = "arc"

    if return_mode == "early_arc":
        # Realistic early-steering smooth arc of radius 1.0 m centered at (-1.0, 1.0)
        # starting at y=1.0 (before corner entry at y=0.75) with gentle steering.
        for i in range(1, 7):
            push(0.0, 2.5 - 0.25 * i, 0.78, 90.0)
        steps = 16
        for k in range(1, steps + 1):
            theta = (math.pi / 2.0) * (k / steps)
            x = -1.0 + 1.0 * math.cos(theta)
            y = 1.0 - 1.0 * math.sin(theta)
            yaw = 90.0 - math.degrees(theta)
            push(x, y, 0.78, yaw)
        for i in range(1, 7):
            push(-1.0 - 0.25 * i, 0.0, 0.78, 0.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 0.0)
        return obs

    if return_mode == "arc":
        # Straight backward down north arm to bend entry (0, 0.75) facing north (+90 deg).
        for i in range(1, 8):
            push(0.0, 2.5 - 0.25 * i, 0.78, 90.0)
        # Smooth quarter-circle arc centered at (-0.75, 0.75) with radius 0.75 m.
        steps = 12
        for k in range(1, steps + 1):
            theta = (math.pi / 2.0) * (k / steps)
            x = -0.75 + 0.75 * math.cos(theta)
            y = 0.75 - 0.75 * math.sin(theta)
            yaw = 90.0 - math.degrees(theta)
            push(x, y, 0.78, yaw)
        # Straight backward along west arm (-0.75, 0) -> (-2.5, 0) facing east (0 deg).
        for i in range(1, 8):
            x = -0.75 - 0.25 * i
            y = 0.6 if (drift_on_return and i == 4) else 0.0
            z = 0.35 if (fall_on_return and i == 4) else 0.78
            contacts = (
                [{"geom_a": "robot_foot", "geom_b": "wall-inner-first", "depth": 0.02}]
                if (wall_on_return and i == 4)
                else None
            )
            push(x, y, z, 0.0, contacts)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 0.0)
        return obs

    if return_mode == "dip_corner_spin":
        # Enter corner at (0, 0.75), dip briefly out north (0, 0.9), spin 180 deg, spin back, finish.
        for i in range(1, 8):
            push(0.0, 2.5 - 0.25 * i, 0.78, 90.0)
        push(0.0, 0.9, 0.78, 90.0)
        for s in range(1, 5):
            push(0.0, 0.9, 0.78, 90.0 - 45.0 * s)
        for s in range(1, 5):
            push(0.0, 0.9, 0.78, -90.0 + 45.0 * s)
        for i in range(1, 4):
            push(0.0, 0.75 - 0.25 * i, 0.78, 90.0)
        for s in range(1, 4):
            push(0.0, 0.0, 0.78, 90.0 - 30.0 * s)
        for i in range(1, 11):
            push(-0.25 * i, 0.0, 0.78, 0.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 0.0)
        return obs

    # Remaining modes back down north arm to corner center (0, 0) facing north (+90 deg).
    for i in range(1, 11):
        push(0.0, 2.5 - 0.25 * i, 0.78, 90.0)

    if stop_in_corner:
        while t <= max_time:
            push(0.0, 0.0, 0.78, 90.0)
        return obs

    if return_mode == "frozen_yaw_sideways":
        # Globally frozen yaw (+90 deg): slides sideways west along west arm.
        for i in range(1, 11):
            push(-0.25 * i, 0.0, 0.78, 90.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 90.0)
        return obs

    if spin_in_corner:
        # Turns 180 deg clockwise inside corner (+90 -> -90), then back to 0 deg before backing west.
        for s in range(1, 5):
            push(0.0, 0.0, 0.78, 90.0 - 45.0 * s)
        for s in range(1, 4):
            push(0.0, 0.0, 0.78, -90.0 + 30.0 * s)
        for i in range(1, 11):
            push(-0.25 * i, 0.0, 0.78, 0.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 0.0)
        return obs

    if wrong_way_bend_spin:
        # Spins +270 deg counter-clockwise instead of steering -90 deg clockwise.
        for s in range(1, 10):
            push(0.0, 0.0, 0.78, 90.0 + 30.0 * s)
        for i in range(1, 11):
            push(-0.25 * i, 0.0, 0.78, 0.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 0.0)
        return obs

    if turn_forward_on_west:
        # Turns +90 deg left to face west (180 deg) and walks forward along west arm.
        for s in range(1, 4):
            push(0.0, 0.0, 0.78, 90.0 + 30.0 * s)
        for i in range(1, 11):
            push(-0.25 * i, 0.0, 0.78, 180.0)
        while t <= max_time:
            push(-2.5, 0.0, 0.78, 180.0)
        return obs

    # Sharp L-path backward return: steer -90 deg in corner (+90 -> 0), then back west.
    for s in range(1, 4):
        push(0.0, 0.0, 0.78, 90.0 - 30.0 * s)
    for i in range(1, 11):
        push(-0.25 * i, 0.0, 0.78, 0.0)
    while t <= max_time:
        push(-2.5, 0.0, 0.78, 0.0)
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
            started_at="2026-12-19T15:00:00Z",
            completed_at="2026-12-19T15:01:00Z",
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


def test_clean_arc_and_sharp_corner_backward_returns_pass(tmp_path):
    for mode in ("arc", "early_arc", "sharp"):
        _, steps, svg = _grade(
            _make_corner_backward_round_trip(return_mode=mode),
            tmp_path / mode,
            emit_map=True,
        )
        assert len(steps) == 8
        assert all(s["verdict"] == "PASS" for s in steps.values()), (mode, steps)
        assert svg is not None
        assert svg.count(">corner<") == 1
        assert "far-region" in svg
        assert "return-region" in svg
        assert ">Exit<" not in svg
        assert "Exit pass" not in svg


def test_dip_in_far_region_without_spin_passes(tmp_path):
    _, steps, _ = _grade(_make_corner_backward_round_trip(dip_in_far_region=True), tmp_path)
    assert all(s["verdict"] == "PASS" for s in steps.values()), steps


def test_skipping_phases_and_premature_completion_fail(tmp_path):
    _, steps, _ = _grade(_make_corner_backward_round_trip(skip_outbound=True), tmp_path / "skip")
    assert steps["outbound-passed-corner"]["verdict"] == "FAIL"
    assert steps["outbound-reached-far-region"]["verdict"] == "FAIL"
    assert steps["round-trip-completed"]["verdict"] == "FAIL"

    _, steps, _ = _grade(
        _make_corner_backward_round_trip(skip_outbound_corner=True), tmp_path / "skip_out_corner"
    )
    assert steps["outbound-reached-far-region"]["verdict"] == "FAIL"
    assert steps["round-trip-completed"]["verdict"] == "FAIL"

    _, steps, _ = _grade(
        _make_corner_backward_round_trip(skip_return_corner=True), tmp_path / "skip_ret_corner"
    )
    assert steps["return-corner-backward-travel"]["verdict"] == "FAIL"
    assert steps["round-trip-completed"]["verdict"] == "FAIL"

    _, steps, _ = _grade(
        _make_corner_backward_round_trip(return_mode="sharp", stop_in_corner=True),
        tmp_path / "stop",
    )
    assert steps["return-corner-backward-travel"]["verdict"] == "PASS"
    assert steps["return-backward-travel"]["verdict"] == "FAIL"
    assert steps["round-trip-completed"]["verdict"] == "FAIL"


def test_turnaround_spin_sideways_and_forward_west_fail(tmp_path):
    _, steps, _ = _grade(
        _make_corner_backward_round_trip(return_mode="turnaround_forward"),
        tmp_path / "turn_fwd",
    )
    assert steps["return-corner-backward-travel"]["verdict"] == "FAIL"
    assert "heading deviated 180.0 deg" in steps["return-corner-backward-travel"]["summary"]
    assert steps["return-backward-travel"]["verdict"] == "FAIL"
    assert (
        "prior phase did not complete before return" in steps["return-backward-travel"]["summary"]
    )
    assert steps["round-trip-completed"]["verdict"] == "FAIL"

    _, steps, _ = _grade(
        _make_corner_backward_round_trip(spin_in_far_region=True), tmp_path / "spin_far"
    )
    assert steps["return-corner-backward-travel"]["verdict"] == "FAIL"
    assert "heading deviated 180.0 deg" in steps["return-corner-backward-travel"]["summary"]
    assert steps["round-trip-completed"]["verdict"] == "FAIL"

    _, steps, _ = _grade(
        _make_corner_backward_round_trip(return_mode="frozen_yaw_sideways"),
        tmp_path / "sideways",
    )
    assert steps["return-corner-backward-travel"]["verdict"] == "PASS"
    assert steps["return-backward-travel"]["verdict"] == "FAIL"
    assert steps["return-backward-travel"]["details"]["observed"] < 0.8
    assert steps["round-trip-completed"]["verdict"] == "FAIL"

    _, steps, _ = _grade(
        _make_corner_backward_round_trip(return_mode="dip_corner_spin"),
        tmp_path / "dip_corner_spin",
    )
    assert steps["return-corner-backward-travel"]["verdict"] == "PASS"
    assert steps["return-backward-travel"]["verdict"] == "FAIL"
    assert "heading deviated 180.0 deg" in steps["return-backward-travel"]["summary"]

    _, steps, _ = _grade(
        _make_corner_backward_round_trip(return_mode="sharp", spin_in_corner=True),
        tmp_path / "spin_corner",
    )
    assert steps["return-corner-backward-travel"]["verdict"] == "PASS"
    assert steps["return-backward-travel"]["verdict"] == "FAIL"
    assert "heading deviated 180.0 deg" in steps["return-backward-travel"]["summary"]

    _, steps, _ = _grade(
        _make_corner_backward_round_trip(return_mode="sharp", wrong_way_bend_spin=True),
        tmp_path / "wrong_spin",
    )
    assert steps["return-corner-backward-travel"]["verdict"] == "PASS"
    assert steps["return-backward-travel"]["verdict"] == "FAIL"
    assert "heading deviated 270.0 deg" in steps["return-backward-travel"]["summary"]

    _, steps, _ = _grade(
        _make_corner_backward_round_trip(return_mode="sharp", turn_forward_on_west=True),
        tmp_path / "fwd_west",
    )
    assert steps["return-corner-backward-travel"]["verdict"] == "PASS"
    assert steps["return-backward-travel"]["verdict"] == "FAIL"
    assert steps["return-backward-travel"]["details"]["observed"] < 0.8


def test_safety_missing_orientation_and_early_end(tmp_path):
    _, steps, _ = _grade(_make_corner_backward_round_trip(wall_on_return=True), tmp_path / "wall")
    assert steps["round-trip-wall-contact"]["verdict"] == "FAIL"

    _, steps, _ = _grade(_make_corner_backward_round_trip(drift_on_return=True), tmp_path / "drift")
    assert steps["round-trip-route-limit"]["verdict"] == "FAIL"

    _, steps, _ = _grade(_make_corner_backward_round_trip(fall_on_return=True), tmp_path / "fall")
    assert steps["round-trip-fall"]["verdict"] == "FAIL"

    _, steps, _ = _grade(_make_corner_backward_round_trip(omit_quat=True), tmp_path / "no_quat")
    for sid in (
        "return-corner-backward-travel",
        "return-backward-travel",
        "round-trip-completed",
    ):
        assert steps[sid]["verdict"] == "INCONCLUSIVE", (sid, steps[sid])

    _, steps, _ = _grade(_make_corner_backward_round_trip(end_early=True), tmp_path / "early")
    assert steps["round-trip-completed"]["verdict"] == "INCONCLUSIVE"


def test_step_metadata_and_missing_heading_limits(tmp_path):
    limits = MANIFEST["parameters"]
    by_eval = {c["evaluator"]: c for c in PARAMETERS["checks"]}
    t1, d1 = step_metadata.step_copy(
        by_eval["return-corner-backward-travel"],
        "return-corner-backward-travel",
        PARAMETERS,
        limits,
    )
    t2, d2 = step_metadata.step_copy(
        by_eval["return-backward-travel"], "return-backward-travel", PARAMETERS, limits
    )
    assert t1 == "Moves in the required direction (return-corner)"
    assert t2 == "Moves in the required direction (return)"
    assert "±30.00 deg" in d1
    assert "±120.00 deg" in d2
    assert (t1, d1) != (t2, d2)

    bad_manifest = copy.deepcopy(MANIFEST)
    bad_manifest["parameters"]["fits_width"] = False
    _, steps, _ = _grade(
        _make_corner_backward_round_trip(), tmp_path / "no_fit", manifest_override=bad_manifest
    )
    assert all(s["verdict"] == "INCONCLUSIVE" for s in steps.values())

    missing_straight = copy.deepcopy(MANIFEST)
    del missing_straight["parameters"]["heading_tolerance_deg"]
    _, steps, _ = _grade(
        _make_corner_backward_round_trip(),
        tmp_path / "no_straight_tol",
        manifest_override=missing_straight,
    )
    assert steps["return-corner-backward-travel"]["verdict"] == "NOT_EVALUATED"
    assert steps["return-backward-travel"]["verdict"] == "INCONCLUSIVE"
    assert steps["round-trip-completed"]["verdict"] == "NOT_EVALUATED"

    missing_manifest = copy.deepcopy(MANIFEST)
    del missing_manifest["parameters"]["bend_heading_tolerance_deg"]
    _, steps, _ = _grade(
        _make_corner_backward_round_trip(),
        tmp_path / "no_bend_tol",
        manifest_override=missing_manifest,
    )
    assert steps["return-corner-backward-travel"]["verdict"] == "PASS"
    assert steps["return-backward-travel"]["verdict"] == "NOT_EVALUATED"
    assert steps["round-trip-completed"]["verdict"] == "NOT_EVALUATED"
