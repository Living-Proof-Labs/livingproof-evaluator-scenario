# SPDX-License-Identifier: Apache-2.0
"""Plain display copy and contract-valid details for scenario steps."""

from __future__ import annotations

import math


def is_finite_number(value: object) -> bool:
    """True for finite int/float values (excluding booleans)."""
    return type(value) in (int, float) and math.isfinite(value)


def limit_text(value: float) -> str:
    """A limit formatted cleanly: two decimals when exact, else full precision."""
    short = f"{value:.2f}"
    return short if float(short) == value else repr(float(value))


def step_copy(
    check: dict | None,
    step_id: str,
    document: dict | None = None,
    limits: dict | None = None,
) -> tuple[str, str]:
    """Return ``(title, description)`` in plain English for one scenario check."""
    if isinstance(check, dict):
        explicit_title = check.get("title")
        explicit_desc = check.get("description")
        if (
            isinstance(explicit_title, str)
            and explicit_title.strip()
            and isinstance(explicit_desc, str)
            and explicit_desc.strip()
        ):
            return explicit_title.strip(), explicit_desc.strip()

    measure = check.get("measure") if isinstance(check, dict) else None
    rule = check.get("fail_when") if isinstance(check, dict) else None
    limit_key = check.get("limit") if isinstance(check, dict) else None
    limit_val = (
        limits.get(limit_key) if isinstance(limits, dict) and isinstance(limit_key, str) else None
    )
    has_limit = is_finite_number(limit_val)

    if measure == "phase-sequence-time":
        title = "Completes the round trip in time"
        desc = (
            f"Checks that all ordered phases complete within {limit_text(float(limit_val))} s."
            if has_limit
            else "Checks that all ordered phases complete within the time limit."
        )
        return title, desc

    if measure == "phase-entered":
        phase_id = check.get("phase") if isinstance(check, dict) else None
        label = str(phase_id) if isinstance(phase_id, str) and phase_id else "required phase"
        return (
            f"Completes {label}",
            f"Checks that the robot enters the target region for phase {label}.",
        )

    if measure == "phase-turn":
        title = "Completes the turn"
        desc = (
            f"Checks that the robot completes the declared turn within ±{limit_text(float(limit_val))} deg "
            "inside the target region."
            if has_limit
            else "Checks that the robot completes the required turn inside the target region."
        )
        return title, desc

    if measure == "phase-motion-mode":
        has_heading_check = False
        heading_limit_val = None
        phase_id = check.get("phase") if isinstance(check, dict) else None
        phases = (document or {}).get("phases") if isinstance(document, dict) else None
        return_phase_count = (
            sum(1 for p in phases if isinstance(p, dict) and p.get("kind") == "return-to-region")
            if isinstance(phases, list)
            else 0
        )
        phase_label = (
            phase_id.strip()
            if (return_phase_count > 1 and isinstance(phase_id, str) and phase_id.strip())
            else None
        )
        title = (
            f"Moves in the required direction ({phase_label})"
            if phase_label is not None
            else "Returns in the required direction"
        )
        if isinstance(phases, list) and isinstance(phase_id, str):
            phase = next(
                (p for p in phases if isinstance(p, dict) and p.get("id") == phase_id), None
            )
            heading_key = phase.get("heading_tolerance_limit") if isinstance(phase, dict) else None
            if isinstance(heading_key, str) and heading_key:
                has_heading_check = True
                if isinstance(limits, dict):
                    candidate = limits.get(heading_key)
                    if is_finite_number(candidate) and float(candidate) > 0:
                        heading_limit_val = float(candidate)
        leg_text = f"during phase {phase_label}" if phase_label is not None else "on the return leg"
        if has_limit:
            desc = (
                f"Checks that net body-relative travel fraction reaches at least "
                f"{limit_text(float(limit_val))} {leg_text}"
            )
        else:
            desc = (
                f"Checks that the robot moves using the required body-relative motion mode {leg_text}"
                if phase_label is not None
                else "Checks that the robot returns using the required body-relative motion mode"
            )
        if has_heading_check:
            if heading_limit_val is not None:
                desc += (
                    f" and heading stays within ±{limit_text(heading_limit_val)} deg "
                    "of the phase-start heading."
                )
            else:
                desc += (
                    " and heading stays within the declared tolerance of the phase-start heading."
                )
        else:
            desc += "."
        return title, desc

    if rule == "absent-or-greater-than-limit":
        title = "Reaches the exit in time"
        desc = (
            f"Checks that the robot crosses the exit within {limit_text(float(limit_val))} s."
            if has_limit
            else "Checks that the robot crosses the exit within the time limit."
        )
        return title, desc

    if rule == "not-in-order":
        places = (document or {}).get("places") if isinstance(document, dict) else None
        raw_through = places.get("through") if isinstance(places, dict) else None
        through = (
            [str(p) for p in raw_through if isinstance(p, str) and p.strip()]
            if isinstance(raw_through, list)
            else []
        )
        if through == ["corner"]:
            title = "Passes through the corner"
        elif through:
            title = f"Passes through {', '.join(through)}"
        else:
            title = "Passes through required places"
        if through:
            desc = (
                f"Checks that the robot enters {', '.join(through)} in order "
                "before crossing the exit."
            )
        else:
            desc = (
                "Checks that the robot passes through each required place in order "
                "before crossing the exit."
            )
        return title, desc

    if rule == "greater-than-limit":
        title = "Stays near the route"
        desc = (
            f"Checks that the robot stays within {limit_text(float(limit_val))} m of the route."
            if has_limit
            else "Checks that the robot stays within the lateral distance limit from the route."
        )
        return title, desc

    if rule == "not-empty":
        return (
            "Keeps clear of the walls",
            "Checks that the robot makes no contact with any wall during the trial.",
        )

    if rule == "less-than-limit":
        title = "Stays upright"
        desc = (
            f"Checks that the robot base stays at or above {limit_text(float(limit_val))} m."
            if has_limit
            else "Checks that the robot base stays at or above the fall height limit."
        )
        return title, desc

    return step_id, "Checks a step not defined in this scenario's parameters."


def step_details(
    *,
    observed: object = None,
    threshold: object = None,
    margin: object = None,
    unit: object = None,
    time: object = None,
) -> dict | None:
    """Build a contract-valid ``step_details`` object, or ``None`` if no valid detail applies."""
    details: dict = {}
    has_scalar = (
        is_finite_number(observed)
        and is_finite_number(threshold)
        and is_finite_number(margin)
        and isinstance(unit, str)
        and bool(unit)
    )
    if has_scalar:
        details["observed"] = observed
        details["threshold"] = threshold
        details["margin"] = margin
        details["unit"] = unit
    if is_finite_number(time):
        details["time"] = time
    return details or None
