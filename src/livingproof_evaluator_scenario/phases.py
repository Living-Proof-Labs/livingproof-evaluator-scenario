# SPDX-License-Identifier: Apache-2.0
"""Generic multi-phase checks derived from continuous pose and orientation traces.

Used for ``livingproof-scenario-parameters/0.2`` scenarios that declare scenario-defined
``regions`` and ordered ``phases`` (``reach-region``, ``turn-in-region``, ``return-to-region``).
Phase progression is inferred strictly from recorded ``base_pose.position`` and
``base_pose.quaternion`` (MuJoCo ``[w, x, y, z]`` order), never from an adapter-reported phase.
"""

from __future__ import annotations

import math

from livingproof_evaluator_scenario.errors import EvaluationError
from livingproof_evaluator_scenario.step_metadata import is_finite_number, limit_text, step_details

PASS, FAIL, INCONCLUSIVE, NOT_EVALUATED = "PASS", "FAIL", "INCONCLUSIVE", "NOT_EVALUATED"
MISSING_THRESHOLD = "missing_threshold"
PHASE_RULES = {
    "phase-sequence-time": "absent-or-greater-than-limit",
    "phase-entered": "absent",
    "phase-turn": "turn-not-completed",
    "phase-motion-mode": "wrong-motion-mode",
}
_MIN_QUAT_NORM = 1e-6
_MAX_STEP_JUMP_M = 0.5
_MAX_STEP_SPEED_MPS = 4.0
_MAX_YAW_STEP_DEG = 120.0


def normalize_quaternion(raw: object) -> tuple[float, float, float, float] | None:
    """Validate and normalize a ``[w, x, y, z]`` quaternion safely, or return ``None``."""
    if not (isinstance(raw, list) and len(raw) == 4 and all(is_finite_number(v) for v in raw)):
        return None
    w, x, y, z = (float(v) for v in raw)
    norm = math.hypot(w, x, y, z)
    if not math.isfinite(norm) or norm < 0.9 or norm > 1.1:
        return None
    return (w / norm, x / norm, y / norm, z / norm)


def body_forward_xy(quat: tuple[float, float, float, float]) -> tuple[float, float] | None:
    """Floor-plane projection of the body ``+x`` axis from unit ``(w, x, y, z)``."""
    w, x, y, z = quat
    norm_q = math.hypot(w, x, y, z)
    if not math.isfinite(norm_q) or norm_q <= _MIN_QUAT_NORM:
        return None
    fx = 1.0 - 2.0 * (y * y + z * z)
    fy = 2.0 * (x * y + w * z)
    norm = math.hypot(fx, fy)
    if not math.isfinite(norm) or norm <= _MIN_QUAT_NORM:
        return None
    return (fx / norm, fy / norm)


def yaw_deg_from_quat(quat: tuple[float, float, float, float]) -> float | None:
    """World-frame heading in degrees around ``+z`` from unit ``(w, x, y, z)``."""
    fwd = body_forward_xy(quat)
    if fwd is None:
        return None
    return math.degrees(math.atan2(fwd[1], fwd[0]))


def wrap_deg(angle: float) -> float:
    """Wrap an angle in degrees into ``[-180, 180)``."""
    return ((angle + 180.0) % 360.0) - 180.0


def in_region(region: dict, x: float, y: float) -> bool:
    """True when floor-plane point ``(x, y)`` is inside ``region`` (boundaries included)."""
    x0, x1 = region["x"]
    y0, y1 = region["y"]
    return min(x0, x1) <= x <= max(x0, x1) and min(y0, y1) <= y <= max(y0, y1)


def _position_continuity_error(base_rows: list[dict]) -> str | None:
    for i in range(1, len(base_rows)):
        prev, cur = base_rows[i - 1], base_rows[i]
        dt = cur["t"] - prev["t"]
        if dt <= 0:
            return f"non-monotonic sample timestamp at {cur['t']:.2f} s"
        dist = math.hypot(cur["x"] - prev["x"], cur["y"] - prev["y"])
        if dist > _MAX_STEP_JUMP_M and dist / dt > _MAX_STEP_SPEED_MPS:
            return f"discontinuous position jump of {dist:.2f} m in {dt:.3f} s at {cur['t']:.2f} s"
    return None


def _orientation_continuity_error(
    base_rows: list[dict], orientation_rows: list[dict]
) -> str | None:
    if len(orientation_rows) != len(base_rows):
        return "base orientation sample count does not match base position samples"
    for i in range(len(base_rows)):
        if orientation_rows[i]["t"] != base_rows[i]["t"]:
            return f"base orientation timestamp mismatch at sample {i}"
    prev_yaw: float | None = None
    for row in orientation_rows:
        yaw = yaw_deg_from_quat((row["w"], row["x"], row["y"], row["z"]))
        if yaw is None:
            return f"base orientation is vertical/degenerate at {row['t']:.2f} s"
        if prev_yaw is not None and abs(wrap_deg(yaw - prev_yaw)) > _MAX_YAW_STEP_DEG:
            return (
                f"discontinuous yaw jump of {abs(wrap_deg(yaw - prev_yaw)):.1f} deg "
                f"at {row['t']:.2f} s"
            )
        prev_yaw = yaw
    return None


def _unwrap_yaws(orientation_rows: list[dict]) -> list[float]:
    first = yaw_deg_from_quat(
        (
            orientation_rows[0]["w"],
            orientation_rows[0]["x"],
            orientation_rows[0]["y"],
            orientation_rows[0]["z"],
        )
    )
    assert first is not None
    unwrapped = [first]
    prev = first
    for row in orientation_rows[1:]:
        cur = yaw_deg_from_quat((row["w"], row["x"], row["y"], row["z"]))
        assert cur is not None
        unwrapped.append(unwrapped[-1] + wrap_deg(cur - prev))
        prev = cur
    return unwrapped


def _turn_failure_reason(
    delta_deg: float,
    abs_yaw_path: float,
    raw_yaw_deg: float,
    *,
    target_delta: float,
    direction: str,
    target_heading: float | None,
    tolerance: float,
) -> str | None:
    """Return ``None`` if the turn meets all criteria, else a specific failure description."""
    if direction == "left" and delta_deg <= 0:
        return f"wrong turn direction ({delta_deg:.1f} deg; expected left)"
    if direction == "right" and delta_deg >= 0:
        return f"wrong turn direction ({delta_deg:.1f} deg; expected right)"
    if abs(abs(delta_deg) - target_delta) > tolerance:
        return (
            f"net turn {abs(delta_deg):.1f} deg outside "
            f"{target_delta:.0f} +/- {limit_text(tolerance)} deg"
        )
    if abs_yaw_path > target_delta + tolerance:
        return (
            f"excess cumulative rotation {abs_yaw_path:.1f} deg > "
            f"{limit_text(target_delta + tolerance)} deg"
        )
    if target_heading is not None and abs(wrap_deg(raw_yaw_deg - target_heading)) > tolerance:
        return (
            f"final heading {raw_yaw_deg:.1f} deg outside "
            f"{target_heading:.0f} +/- {limit_text(tolerance)} deg"
        )
    return None


def _motion_ratio(
    base_rows: list[dict],
    orientation_rows: list[dict],
    i_start: int,
    i_end: int,
    mode: str,
    deadband: float,
) -> tuple[float | None, float, float]:
    """Return ``(signed_ratio, net_forward, total_path)`` using anchor-based deadband."""
    net_forward = 0.0
    total_path = 0.0
    anchor = i_start
    for k in range(i_start + 1, i_end + 1):
        dx = base_rows[k]["x"] - base_rows[anchor]["x"]
        dy = base_rows[k]["y"] - base_rows[anchor]["y"]
        chord = math.hypot(dx, dy)
        if chord < deadband:
            continue
        f0 = body_forward_xy(
            (
                orientation_rows[anchor]["w"],
                orientation_rows[anchor]["x"],
                orientation_rows[anchor]["y"],
                orientation_rows[anchor]["z"],
            )
        )
        f1 = body_forward_xy(
            (
                orientation_rows[k]["w"],
                orientation_rows[k]["x"],
                orientation_rows[k]["y"],
                orientation_rows[k]["z"],
            )
        )
        if f0 is None or f1 is None:
            return None, 0.0, 0.0
        mx, my = f0[0] + f1[0], f0[1] + f1[1]
        mn = math.hypot(mx, my)
        fx, fy = (mx / mn, my / mn) if mn > _MIN_QUAT_NORM else f0
        net_forward += dx * fx + dy * fy
        total_path += chord
        anchor = k
    if total_path <= 0.0:
        return None, net_forward, total_path
    signed = net_forward if mode == "forward" else -net_forward
    return signed / total_path, net_forward, total_path


def _stay_end(base_rows: list[dict], start: int, region: dict, limit_idx: int) -> int:
    end = start
    while end + 1 <= limit_idx and in_region(
        region, base_rows[end + 1]["x"], base_rows[end + 1]["y"]
    ):
        end += 1
    return end


def _max_heading_deviation(unwrapped: list[float], i_start: int, i_end: int) -> tuple[float, int]:
    """Return ``(max_abs_deviation_deg, worst_index)`` relative to ``unwrapped[i_start]``."""
    ref_yaw = unwrapped[i_start]
    max_dev = 0.0
    worst_idx = i_start
    for k in range(i_start + 1, i_end + 1):
        dev = abs(unwrapped[k] - ref_yaw)
        if dev > max_dev:
            max_dev = dev
            worst_idx = k
    return max_dev, worst_idx


def _missing_result(limit_name: str) -> dict:
    return {
        "verdict": NOT_EVALUATED,
        "summary": (f"the run manifest does not give {limit_name}, so the phase was not evaluated"),
        "time": None,
        "reason": MISSING_THRESHOLD,
    }


def _prior_unusable_result(pid: str) -> dict:
    return {
        "verdict": INCONCLUSIVE,
        "summary": f"prior phase could not be evaluated before {pid}",
        "time": None,
    }


def evaluate_phases(
    document: dict,
    base_rows: list[dict],
    orientation_signal,
    limits: dict,
) -> dict:
    """Evaluate all declared ``document['phases']`` in order from continuous evidence."""
    phases = document.get("phases")
    regions = document.get("regions")
    if not isinstance(phases, list) or not phases or not isinstance(regions, dict):
        raise EvaluationError(
            "ERROR: phase checks require non-empty 'phases' and 'regions' in parameters.json."
        )
    needs_orientation = any(
        isinstance(p, dict) and p.get("kind") in ("turn-in-region", "return-to-region")
        for p in phases
    )
    orientation_problem: str | None = None
    orientation_rows: list[dict] | None = None
    if needs_orientation:
        if orientation_signal is None:
            orientation_problem = "base orientation is not available in this observation source"
        elif orientation_signal.problem is not None:
            orientation_problem = orientation_signal.problem
        elif not orientation_signal.rows:
            orientation_problem = "no base orientation samples were recorded"
        else:
            orientation_rows = orientation_signal.rows

    pos_err = _position_continuity_error(base_rows)
    if pos_err is not None:
        return {
            "continuity_error": pos_err,
            "orientation_continuity_error": None,
            "orientation_problem": orientation_problem,
            "results": {},
            "completed_at": None,
        }

    orient_err = (
        _orientation_continuity_error(base_rows, orientation_rows)
        if orientation_rows is not None
        else None
    )
    unwrapped = (
        _unwrap_yaws(orientation_rows)
        if (orientation_rows is not None and orient_err is None)
        else None
    )
    results: dict[str, dict] = {}
    cursor = 0
    last_reached_idx: int | None = None
    last_reached_region: dict | None = None
    last_phase_kind: str | None = None
    chain_state = "ok"  # "ok", "failed", or "unevaluated"
    failed_phase_idx: int | None = None
    diagnostic_turn_region: dict | None = None
    last_time: float | None = None

    for p_idx, phase in enumerate(phases):
        pid = phase["id"]
        kind = phase["kind"]
        region = regions.get(phase["region"])
        if not isinstance(region, dict):
            raise EvaluationError(
                f"ERROR: phase {pid!r} references missing region {phase['region']!r}."
            )

        if kind == "reach-region":
            if chain_state == "unevaluated":
                results[pid] = _prior_unusable_result(pid)
                continue
            if chain_state == "failed":
                results[pid] = {
                    "verdict": FAIL,
                    "summary": f"prior phase did not complete before {pid}",
                    "time": None,
                }
                continue
            found = next(
                (
                    i
                    for i in range(cursor, len(base_rows))
                    if in_region(region, base_rows[i]["x"], base_rows[i]["y"])
                ),
                None,
            )
            if found is None:
                chain_state = "failed"
                results[pid] = {
                    "verdict": FAIL,
                    "summary": f"the base never entered {phase['region']}",
                    "time": None,
                }
            else:
                cursor = found
                last_reached_idx = found
                last_reached_region = region
                last_phase_kind = kind
                last_time = base_rows[found]["t"]
                results[pid] = {
                    "verdict": PASS,
                    "summary": f"entered {phase['region']} at {last_time:.2f} s",
                    "time": last_time,
                    "details": step_details(time=last_time),
                }
        elif kind == "turn-in-region":
            if phase["tolerance_limit"] not in limits:
                chain_state = "unevaluated"
                results[pid] = _missing_result(phase["tolerance_limit"])
                continue
            tol = float(limits[phase["tolerance_limit"]])
            target_delta = float(phase["target_delta_deg"])
            direction = str(phase.get("turn_direction", "either"))
            target_heading = (
                float(phase["target_heading_deg"])
                if phase.get("target_heading_deg") is not None
                else None
            )
            if orient_err is not None:
                chain_state = "unevaluated"
                results[pid] = {
                    "verdict": INCONCLUSIVE,
                    "summary": f"incomplete or discontinuous orientation: {orient_err}",
                    "time": None,
                }
                continue
            if orientation_problem is not None or orientation_rows is None or unwrapped is None:
                chain_state = "unevaluated"
                results[pid] = {
                    "verdict": INCONCLUSIVE,
                    "summary": f"base orientation unavailable: {orientation_problem}",
                    "time": None,
                }
                continue
            if chain_state == "unevaluated":
                results[pid] = _prior_unusable_result(pid)
                continue
            if chain_state == "failed":
                results[pid] = {
                    "verdict": FAIL,
                    "summary": f"prior phase did not complete before {pid}",
                    "time": None,
                }
                continue
            entry = next(
                (
                    i
                    for i in range(cursor, len(base_rows))
                    if in_region(region, base_rows[i]["x"], base_rows[i]["y"])
                ),
                None,
            )
            if entry is None:
                chain_state = "failed"
                results[pid] = {
                    "verdict": FAIL,
                    "summary": f"the base never entered {phase['region']} to turn",
                    "time": None,
                }
                continue
            # Bound tracking before the robot enters any subsequent target region so brief dips
            # out of turn-region and re-entries keep the original entry heading baseline.
            next_region_idx = len(base_rows)
            for later in phases[p_idx + 1 :]:
                later_reg = regions.get(later.get("region"))
                if isinstance(later_reg, dict) and later_reg != region:
                    first_later = next(
                        (
                            i
                            for i in range(entry + 1, len(base_rows))
                            if in_region(later_reg, base_rows[i]["x"], base_rows[i]["y"])
                        ),
                        None,
                    )
                    if first_later is not None:
                        next_region_idx = min(next_region_idx, first_later)
            visit_indices = [
                i
                for i in range(entry, next_region_idx)
                if in_region(region, base_rows[i]["x"], base_rows[i]["y"])
            ]
            last_idx = visit_indices[-1]
            start_yaw = unwrapped[entry]
            final_delta = unwrapped[last_idx] - start_yaw
            abs_yaw_path = sum(
                abs(unwrapped[i] - unwrapped[i - 1]) for i in range(entry + 1, last_idx + 1)
            )
            final_raw = yaw_deg_from_quat(
                (
                    orientation_rows[last_idx]["w"],
                    orientation_rows[last_idx]["x"],
                    orientation_rows[last_idx]["y"],
                    orientation_rows[last_idx]["z"],
                )
            )
            assert final_raw is not None
            failure = _turn_failure_reason(
                final_delta,
                abs_yaw_path,
                final_raw,
                target_delta=target_delta,
                direction=direction,
                target_heading=target_heading,
                tolerance=tol,
            )
            if failure is None:
                cursor = last_idx
                last_phase_kind = kind
                last_time = base_rows[last_idx]["t"]
                delta_mag = abs(final_delta)
                margin = round(tol - abs(delta_mag - target_delta), 4)
                results[pid] = {
                    "verdict": PASS,
                    "summary": (
                        f"turned {delta_mag:.1f} deg inside {phase['region']} "
                        f"(heading {final_raw:.1f} deg) by {last_time:.2f} s"
                    ),
                    "time": last_time,
                    "details": step_details(
                        observed=round(delta_mag, 4),
                        threshold=target_delta,
                        margin=margin,
                        unit="deg",
                        time=last_time,
                    ),
                }
            else:
                chain_state = "failed"
                failed_phase_idx = p_idx
                diagnostic_turn_region = region
                delta_mag = abs(final_delta)
                only_angle_fail = abs(abs(final_delta) - target_delta) > tol and (
                    direction == "either"
                    or (direction == "left" and final_delta > 0)
                    or (direction == "right" and final_delta < 0)
                )
                details = (
                    step_details(
                        observed=round(delta_mag, 4),
                        threshold=target_delta,
                        margin=round(tol - abs(delta_mag - target_delta), 4),
                        unit="deg",
                        time=base_rows[last_idx]["t"],
                    )
                    if only_angle_fail
                    else step_details(time=base_rows[last_idx]["t"])
                )
                results[pid] = {
                    "verdict": FAIL,
                    "summary": f"{failure} inside {phase['region']}",
                    "time": base_rows[last_idx]["t"],
                    "details": details,
                }
        elif kind == "return-to-region":
            mode = str(phase["motion_mode"])
            heading_tol_key: str | None = None
            if "heading_tolerance_limit" in phase:
                raw_key = phase["heading_tolerance_limit"]
                if not isinstance(raw_key, str) or not raw_key:
                    raise EvaluationError(
                        f"ERROR: phase {pid!r} heading_tolerance_limit must be a non-empty string."
                    )
                heading_tol_key = raw_key
            required_limits = [phase["fraction_limit"], phase["deadband_limit"]]
            if heading_tol_key is not None:
                required_limits.append(heading_tol_key)
            missing_name = next((name for name in required_limits if name not in limits), None)
            if missing_name is not None:
                chain_state = "unevaluated"
                results[pid] = _missing_result(missing_name)
                continue
            min_fraction = float(limits[phase["fraction_limit"]])
            deadband = float(limits[phase["deadband_limit"]])
            heading_tol: float | None = None
            if heading_tol_key is not None:
                raw_heading_tol = limits[heading_tol_key]
                if not is_finite_number(raw_heading_tol) or float(raw_heading_tol) <= 0:
                    raise EvaluationError(
                        f"ERROR: phase {pid!r} limit {heading_tol_key!r} must be a finite "
                        f"positive number, got {raw_heading_tol!r}."
                    )
                heading_tol = float(raw_heading_tol)
            if orient_err is not None:
                chain_state = "unevaluated"
                results[pid] = {
                    "verdict": INCONCLUSIVE,
                    "summary": f"incomplete or discontinuous orientation: {orient_err}",
                    "time": None,
                }
                continue
            if (
                orientation_problem is not None
                or orientation_rows is None
                or (heading_tol is not None and unwrapped is None)
            ):
                chain_state = "unevaluated"
                results[pid] = {
                    "verdict": INCONCLUSIVE,
                    "summary": f"base orientation unavailable: {orientation_problem}",
                    "time": None,
                }
                continue
            if chain_state == "unevaluated":
                # Do not turn a prior missing threshold or inconclusive phase into a robot FAIL.
                results[pid] = _prior_unusable_result(pid)
                continue
            if chain_state == "failed":
                # Only immediately after a turn-in-region that entered last_reached_region and
                # failed (e.g., returned backward without turning), measure from leaving that
                # region to entering this distinct phase region for honest diagnostics. Never
                # reuse a stale region across later return-to-region phases or reach-region fails.
                can_diagnose = (
                    failed_phase_idx is not None
                    and p_idx == failed_phase_idx + 1
                    and diagnostic_turn_region is not None
                    and diagnostic_turn_region is last_reached_region
                    and diagnostic_turn_region != region
                    and last_reached_idx is not None
                )
                prev_entry = last_reached_idx if can_diagnose else None
                found = (
                    next(
                        (
                            i
                            for i in range(prev_entry + 1, len(base_rows))
                            if in_region(region, base_rows[i]["x"], base_rows[i]["y"])
                        ),
                        None,
                    )
                    if prev_entry is not None
                    else None
                )
                if found is not None and prev_entry is not None:
                    measure_start = (
                        _stay_end(base_rows, prev_entry, last_reached_region, found - 1)
                        if last_reached_region is not None
                        else prev_entry
                    )
                    ratio, _, total_path = _motion_ratio(
                        base_rows, orientation_rows, measure_start, found, mode, deadband
                    )
                    if ratio is not None and ratio < min_fraction:
                        results[pid] = {
                            "verdict": FAIL,
                            "summary": (
                                f"{mode} motion fraction {ratio:.2f} < "
                                f"{limit_text(min_fraction)} over {total_path:.2f} m "
                                f"returning to {phase['region']}"
                            ),
                            "time": base_rows[found]["t"],
                            "details": step_details(
                                observed=round(ratio, 4),
                                threshold=min_fraction,
                                margin=round(ratio - min_fraction, 4),
                                unit="1",
                                time=base_rows[found]["t"],
                            ),
                        }
                        continue
                results[pid] = {
                    "verdict": FAIL,
                    "summary": f"prior phase did not complete before {pid}",
                    "time": None,
                }
                continue
            found = next(
                (
                    i
                    for i in range(cursor + 1, len(base_rows))
                    if in_region(region, base_rows[i]["x"], base_rows[i]["y"])
                ),
                None,
            )
            if found is None:
                chain_state = "failed"
                results[pid] = {
                    "verdict": FAIL,
                    "summary": f"the base never returned to {phase['region']}",
                    "time": None,
                }
                continue
            measure_start = (
                _stay_end(base_rows, cursor, last_reached_region, found - 1)
                if (last_phase_kind == "reach-region" and last_reached_region is not None)
                else cursor
            )
            ratio, _, total_path = _motion_ratio(
                base_rows, orientation_rows, measure_start, found, mode, deadband
            )
            max_dev = 0.0
            worst_idx = cursor
            heading_exceeded = False
            if heading_tol is not None:
                assert unwrapped is not None
                max_dev, worst_idx = _max_heading_deviation(unwrapped, cursor, found)
                heading_exceeded = max_dev > heading_tol
            heading_suffix = (
                f"; heading deviated {max_dev:.1f} deg > {limit_text(heading_tol)} deg "
                "from phase-start heading"
                if (heading_exceeded and heading_tol is not None)
                else ""
            )
            if ratio is None:
                chain_state = "failed"
                results[pid] = {
                    "verdict": FAIL,
                    "summary": (
                        f"no measurable {mode} motion while returning to "
                        f"{phase['region']}{heading_suffix}"
                    ),
                    "time": base_rows[found]["t"],
                }
            elif ratio < min_fraction:
                chain_state = "failed"
                results[pid] = {
                    "verdict": FAIL,
                    "summary": (
                        f"{mode} motion fraction {ratio:.2f} < {limit_text(min_fraction)} "
                        f"over {total_path:.2f} m returning to {phase['region']}{heading_suffix}"
                    ),
                    "time": base_rows[found]["t"],
                    "details": step_details(
                        observed=round(ratio, 4),
                        threshold=min_fraction,
                        margin=round(ratio - min_fraction, 4),
                        unit="1",
                        time=base_rows[found]["t"],
                    ),
                }
            elif heading_exceeded and heading_tol is not None:
                chain_state = "failed"
                worst_time = base_rows[worst_idx]["t"]
                results[pid] = {
                    "verdict": FAIL,
                    "summary": (
                        f"heading deviated {max_dev:.1f} deg > {limit_text(heading_tol)} deg "
                        f"from phase-start heading returning to {phase['region']}"
                    ),
                    "time": worst_time,
                    "details": step_details(
                        observed=round(max_dev, 4),
                        threshold=heading_tol,
                        margin=round(heading_tol - max_dev, 4),
                        unit="deg",
                        time=worst_time,
                    ),
                }
            else:
                cursor = found
                last_phase_kind = kind
                last_time = base_rows[found]["t"]
                heading_note = (
                    f" (max heading deviation {max_dev:.1f} deg <= {limit_text(heading_tol)} deg)"
                    if heading_tol is not None
                    else ""
                )
                results[pid] = {
                    "verdict": PASS,
                    "summary": (
                        f"{mode} motion fraction {ratio:.2f} >= {limit_text(min_fraction)} "
                        f"over {total_path:.2f} m{heading_note}, "
                        f"returned to {phase['region']} at {last_time:.2f} s"
                    ),
                    "time": last_time,
                    "details": step_details(
                        observed=round(ratio, 4),
                        threshold=min_fraction,
                        margin=round(ratio - min_fraction, 4),
                        unit="1",
                        time=last_time,
                    ),
                }
        else:
            raise EvaluationError(f"ERROR: unknown phase kind {kind!r} in phase {pid!r}.")

    return {
        "continuity_error": None,
        "orientation_continuity_error": orient_err,
        "orientation_problem": orientation_problem,
        "results": results,
        "completed_at": last_time if chain_state == "ok" else None,
    }


def grade_phase_check(
    check: dict,
    phase_state: dict,
    limits: dict,
    *,
    recorded_until: float | None,
    interval: float,
    covers_limit,
) -> tuple[str, str, dict | None, str | None]:
    """Grade one phase-based check from :func:`evaluate_phases`."""
    measure = check["measure"]
    if phase_state["continuity_error"] is not None:
        return (
            INCONCLUSIVE,
            f"incomplete or discontinuous trace: {phase_state['continuity_error']}",
            None,
            None,
        )

    if measure == "phase-sequence-time":
        if phase_state["orientation_continuity_error"] is not None:
            return (
                INCONCLUSIVE,
                (
                    "incomplete or discontinuous orientation: "
                    f"{phase_state['orientation_continuity_error']}"
                ),
                None,
                None,
            )
        if phase_state["orientation_problem"] is not None:
            return (
                INCONCLUSIVE,
                f"base orientation unavailable: {phase_state['orientation_problem']}",
                None,
                None,
            )
        limit = float(limits[check["limit"]])
        completed_at = phase_state["completed_at"]
        if completed_at is None:
            missing_phase = next(
                (
                    r
                    for r in phase_state["results"].values()
                    if r.get("reason") == MISSING_THRESHOLD
                ),
                None,
            )
            if missing_phase is not None:
                return NOT_EVALUATED, missing_phase["summary"], None, MISSING_THRESHOLD
            if any(r["verdict"] == INCONCLUSIVE for r in phase_state["results"].values()):
                return (
                    INCONCLUSIVE,
                    "an ordered phase could not be evaluated from the recorded observations",
                    None,
                    None,
                )
            if recorded_until is not None and not covers_limit(recorded_until, interval, limit):
                return (
                    INCONCLUSIVE,
                    (
                        f"the recording ends at {recorded_until:.2f} s, before the "
                        f"{limit_text(limit)} s limit, without completing all ordered phases"
                    ),
                    None,
                    None,
                )
            failed = next(
                (pid for pid, r in phase_state["results"].items() if r["verdict"] == FAIL),
                "unknown",
            )
            return (
                FAIL,
                f"ordered phases did not complete within {limit_text(limit)} s (failed at {failed})",
                step_details(time=recorded_until if recorded_until is not None else limit),
                None,
            )
        margin = round(limit - completed_at, 4)
        details = step_details(
            observed=completed_at,
            threshold=limit,
            margin=margin,
            unit="s",
            time=completed_at,
        )
        if completed_at > limit:
            return (
                FAIL,
                f"completed phases at {completed_at:.2f} s > {limit_text(limit)} s",
                details,
                None,
            )
        return (
            PASS,
            f"completed phases at {completed_at:.2f} s <= {limit_text(limit)} s ({margin:.2f} s spare)",
            details,
            None,
        )

    pid = check.get("phase")
    entry = phase_state["results"].get(pid)
    if entry is None:
        return INCONCLUSIVE, f"phase {pid!r} was not evaluated", None, None
    return entry["verdict"], entry["summary"], entry.get("details"), entry.get("reason")
