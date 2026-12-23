# SPDX-License-Identifier: Apache-2.0
"""Scenario checks for real-world building and factory features of ``livingproof-world/0.4`` worlds.

Each check is single-focus and is graded only when the scenario's parameter file lists it in
``checks``; existing scenarios list none of them, so their steps and verdicts are unchanged. A check
names what it grades with optional fields the evaluator reads:

* ``target``: a geometry name, or a geometry role (``obstacle``, ``threshold``, ``coaming``, ``step``,
  ``ramp``), or ``hazards`` for obstacle, threshold and coaming together. A contact check with no
  target grades every ``obstacle``, ``threshold`` and ``coaming``.
* ``place``: a region place of the world (a dwell region, or a raised landing region with ``z``).
* ``direction``: ``+x``, ``-x``, ``+y`` or ``-y`` for a crossing; otherwise the scenario route's
  direction where it crosses the target.
* ``limit``: a key of the recorded limits (a contact depth in m, or a dwell time in s).

The checks read the trial's recorded per-tick observations (``base_pose.position`` and ``contacts``),
the recorded world, and the recorded limits. Evidence that is absent, unreadable or incomplete is
``INCONCLUSIVE`` ("not checked"), never ``PASS``; a limit the record does not give is
``NOT_EVALUATED`` (``missing_threshold``).
"""

from __future__ import annotations

import math

from livingproof_worlds import geometry as world_geometry

from livingproof_evaluator_scenario.step_metadata import step_details

PASS, FAIL, INCONCLUSIVE, NOT_EVALUATED = "PASS", "FAIL", "INCONCLUSIVE", "NOT_EVALUATED"

HAZARD_ROLES = ("obstacle", "threshold", "coaming")
CROSSING_ROLES = ("threshold", "coaming")
EPS = 1e-9

# measure -> (accepted fail_when rules, observables the check reads)
TERRAIN_RULES = {
    "hazard-contacts": (("not-empty", "greater-than-limit"), ("contacts",)),
    "threshold-crossing": (("absent",), ("base",)),
    "raised-landing": (("absent",), ("base",)),
    "region-dwell": (("less-than-limit",), ("base",)),
    "slope-hold": (("less-than-limit",), ("base",)),
}

_TITLES = {
    "hazard-contacts": (
        "Keeps clear of obstacles and sills",
        "Checks that the robot makes no contact, or no contact deeper than the limit, with the "
        "obstacles, thresholds and coamings it names.",
    ),
    "threshold-crossing": (
        "Crosses the threshold or coaming",
        "Checks that the robot's base passes beyond the threshold or coaming along the traversal "
        "direction.",
    ),
    "raised-landing": (
        "Reaches the raised landing",
        "Checks that the robot reaches the raised landing or elevated surface.",
    ),
    "region-dwell": (
        "Holds position in the region",
        "Checks that the robot stays inside the target region and holds its position for the "
        "required time.",
    ),
    "slope-hold": (
        "Holds position on the slope",
        "Checks that the robot stays on the ramp and holds its position there for the required time.",
    ),
}


def is_terrain_check(check) -> bool:
    return isinstance(check, dict) and check.get("measure") in TERRAIN_RULES


def terrain_copy(check: dict) -> tuple[str, str]:
    return _TITLES[check["measure"]]


def _num(v) -> bool:
    return type(v) in (int, float) and math.isfinite(v)


def _fmt(v: float) -> str:
    return f"{v:.2f}"


class Evidence:
    """The recorded per-tick evidence a terrain check reads."""

    def __init__(self, observations, source: str = "the recording"):
        self.source = source
        self.samples: list[tuple[float, float, float, float]] = []
        self.contacts: list[list[tuple[str, str, float]]] = []
        self.pose_problem: str | None = None
        self.contact_problem: str | None = None
        if observations is None:
            self.pose_problem = self.contact_problem = (
                f"{source} does not record per-tick contacts and base height together"
            )
            return
        if not isinstance(observations, list) or not observations:
            self.pose_problem = self.contact_problem = "the trial has no observations"
            return
        last_t = None
        for obs in observations:
            t = obs.get("time_s") if isinstance(obs, dict) else None
            values = obs.get("values") if isinstance(obs, dict) else None
            pose = values.get("base_pose") if isinstance(values, dict) else None
            pos = pose.get("position") if isinstance(pose, dict) else None
            if (
                not _num(t)
                or not isinstance(pos, list)
                or len(pos) != 3
                or not all(_num(v) for v in pos)
            ):
                self.pose_problem = "an observation has no finite time_s or base_pose.position"
                break
            if last_t is not None and t <= last_t:
                self.pose_problem = f"observation times are not increasing at {t:.2f} s"
                break
            last_t = t
            self.samples.append((float(t), float(pos[0]), float(pos[1]), float(pos[2])))
        if self.pose_problem is None:
            for obs in observations:
                values = obs.get("values")
                contacts = values.get("contacts") if isinstance(values, dict) else None
                if not isinstance(contacts, list):
                    self.contact_problem = "an observation has no readable contacts"
                    break
                row = []
                bad = False
                for c in contacts:
                    if (
                        not isinstance(c, dict)
                        or not isinstance(c.get("geom_a"), str)
                        or not isinstance(c.get("geom_b"), str)
                        or not _num(c.get("depth"))
                    ):
                        bad = True
                        break
                    row.append((c["geom_a"], c["geom_b"], float(c["depth"])))
                if bad:
                    self.contact_problem = "an observation has no readable contacts"
                    break
                self.contacts.append(row)


# --- world helpers -------------------------------------------------------------------------------


def _geometry(world) -> list[dict] | None:
    if not isinstance(world, dict) or not isinstance(world.get("geometry"), list):
        return None
    return [g for g in world["geometry"] if isinstance(g, dict) and isinstance(g.get("name"), str)]


def _roles_by_name(world) -> dict[str, str]:
    return {g["name"]: g.get("role") for g in _geometry(world) or []}


_ROLE_NAMES = ("obstacle", "threshold", "coaming", "step", "ramp", "floor", "wall")


def _select(world, target, default_roles) -> tuple[list[dict], str | None]:
    geometry = _geometry(world)
    if geometry is None:
        return [], "the scenario's world is not available"
    if target is None:
        roles = tuple(default_roles)
    elif target == "hazards":
        roles = HAZARD_ROLES
    elif target in _ROLE_NAMES:
        roles = (target,)
    else:
        found = [g for g in geometry if g["name"] == target]
        if not found:
            return [], f"the world has no geometry named {target!r}"
        return found, None
    found = [g for g in geometry if g.get("role") in roles]
    if not found:
        return [], f"the world has no geometry with role {' or '.join(roles)}"
    return found, None


def _place(world, name) -> dict | None:
    if not isinstance(world, dict) or not isinstance(world.get("places"), list):
        return None
    for p in world["places"]:
        if isinstance(p, dict) and p.get("name") == name:
            return p
    return None


def _region(place) -> tuple[float, float, float, float] | None:
    if not isinstance(place, dict) or place.get("type") != "region":
        return None
    x, y = place.get("x"), place.get("y")
    for iv in (x, y):
        if not (isinstance(iv, list) and len(iv) == 2 and all(_num(v) for v in iv)):
            return None
    return min(x), max(x), min(y), max(y)


def _in_rect(x, y, rect) -> bool:
    x0, x1, y0, y1 = rect
    return x0 - EPS <= x <= x1 + EPS and y0 - EPS <= y <= y1 + EPS


def _footprint(g: dict):
    try:
        return world_geometry.plan_footprint(g)
    except (KeyError, TypeError, ValueError, ZeroDivisionError, IndexError):
        return None


def _tol(world) -> float:
    t = world.get("tolerances") if isinstance(world, dict) else None
    d = t.get("distance_m") if isinstance(t, dict) else None
    return float(d) if _num(d) and d > 0 else 0.01


def _surfaces(world, x, y):
    try:
        return list(world_geometry.surface_heights(world, x, y))
    except (KeyError, TypeError, ValueError, ZeroDivisionError, IndexError):
        return []


def _support(world, x, y, z) -> tuple[float, str] | None:
    """``(surface height, geometry name)`` of the highest walkable surface at or below the base."""
    surfaces = [(h, n) for h, n in _surfaces(world, x, y) if h <= z + EPS]
    if not surfaces:
        return None
    return max(surfaces, key=lambda s: s[0])


def _route_points(world, document) -> list | None:
    places = document.get("places") if isinstance(document, dict) else None
    name = places.get("route") if isinstance(places, dict) else None
    route = _place(world, name) if isinstance(name, str) else None
    pts = route.get("points") if isinstance(route, dict) else None
    if not isinstance(pts, list) or len(pts) < 2:
        return None
    return pts


# --- results -------------------------------------------------------------------------------------


def _result(verdict, summary, details=None, reason=None):
    return verdict, summary, details, reason


def _not_checked(why):
    return _result(INCONCLUSIVE, f"not checked: {why}")


def _limit(check, limits, missing):
    name = check.get("limit")
    if not isinstance(name, str) or not name:
        return None, ("missing", "limit", "the check names no limit")
    if missing and name in missing:
        return None, ("missing", name, missing[name])
    value = limits.get(name) if isinstance(limits, dict) else None
    if not _num(value):
        return None, ("missing", name, "it is not a number in the recorded parameters")
    return float(value), None


# --- 1. contact and clearance --------------------------------------------------------------------


def _contacts(check, ev: Evidence, limits, missing, world):
    if ev.contact_problem is not None:
        return _not_checked(ev.contact_problem)
    targets, why = _select(world, check.get("target"), HAZARD_ROLES)
    if why:
        return _not_checked(why)
    names = {g["name"]: g.get("role") for g in targets}
    rule = check.get("fail_when")
    depth_limit = 0.0
    if rule == "greater-than-limit":
        depth_limit, problem = _limit(check, limits, missing)
        if problem:
            return ("limit", problem)
    hits = []  # (t, name, role, depth)
    deepest = 0.0
    for (t, *_), row in zip(ev.samples, ev.contacts, strict=False):
        for a, b, depth in row:
            if depth < 0:
                continue
            for name in (a, b):
                if name in names:
                    hits.append((t, name, names[name], depth))
                    deepest = max(deepest, depth)
    graded = ", ".join(f"{n} ({r})" for n, r in sorted(names.items()))
    if not hits:
        return _result(
            PASS,
            f"no contact with {graded}",
            step_details(observed=0.0, threshold=depth_limit, margin=depth_limit, unit="m"),
        )
    first = hits[0]
    by_role: dict[str, int] = {}
    for _, _, role, _ in hits:
        by_role[role] = by_role.get(role, 0) + 1
    roles_text = ", ".join(f"{n} {role} contact samples" for role, n in sorted(by_role.items()))
    details = step_details(
        observed=deepest,
        threshold=depth_limit,
        margin=depth_limit - deepest,
        unit="m",
        time=first[0],
    )
    if rule == "greater-than-limit":
        if deepest <= depth_limit:
            return _result(
                PASS,
                f"contact with {first[1]} ({first[2]}) at {first[0]:.2f} s, deepest "
                f"{_fmt(deepest)} m <= {_fmt(depth_limit)} m ({roles_text})",
                details,
            )
        return _result(
            FAIL,
            f"contact with {first[1]} ({first[2]}) at {first[0]:.2f} s, deepest {_fmt(deepest)} m "
            f"> {_fmt(depth_limit)} m ({roles_text})",
            details,
        )
    return _result(
        FAIL,
        f"contact with {first[1]} ({first[2]}) at {first[0]:.2f} s, depth {_fmt(first[3])} m "
        f"({roles_text})",
        details,
    )


# --- 2. crossing ---------------------------------------------------------------------------------


def _segment_hits_rect(a, b, rect) -> bool:
    x0, x1, y0, y1 = rect
    t0, t1 = 0.0, 1.0
    for i, (lo, hi) in enumerate(((x0, x1), (y0, y1))):
        d = b[i] - a[i]
        if abs(d) <= EPS:
            if a[i] < lo - EPS or a[i] > hi + EPS:
                return False
            continue
        ta, tb = sorted(((lo - a[i]) / d, (hi - a[i]) / d))
        t0, t1 = max(t0, ta), min(t1, tb)
        if t0 > t1:
            return False
    return True


def _direction(check, world, document, box):
    """``(axis index, sign, text)`` of the traversal direction across ``box``, or None."""
    given = check.get("direction")
    if isinstance(given, str) and given in ("+x", "-x", "+y", "-y"):
        return (0 if given[1] == "x" else 1), (1 if given[0] == "+" else -1), given
    pts = _route_points(world, document)
    rect = _footprint(box)
    if pts is None or rect is None:
        return None
    thin = 0 if (rect[1] - rect[0]) <= (rect[3] - rect[2]) else 1
    for p, q in zip(pts, pts[1:], strict=False):
        try:
            a, b = [float(p[0]), float(p[1])], [float(q[0]), float(q[1])]
        except (TypeError, ValueError, IndexError):
            return None
        if a == b or not _segment_hits_rect(a, b, rect):
            continue
        d = b[thin] - a[thin]
        if abs(d) <= EPS:
            continue
        sign = 1 if d > 0 else -1
        return thin, sign, ("+" if sign > 0 else "-") + ("x" if thin == 0 else "y")
    return None


def _crossing(check, ev: Evidence, world, document):
    if ev.pose_problem is not None:
        return _not_checked(ev.pose_problem)
    targets, why = _select(world, check.get("target"), CROSSING_ROLES)
    if why:
        return _not_checked(why)
    if len(targets) > 1:
        return _not_checked(
            "the world has several thresholds or coamings; the check must name one as its target"
        )
    box = targets[0]
    if box.get("role") not in CROSSING_ROLES:
        return _not_checked(f"{box['name']} is not a threshold or coaming")
    rect = _footprint(box)
    direction = _direction(check, world, document, box)
    if rect is None or direction is None:
        return _not_checked(f"the traversal direction across {box['name']} is not known")
    axis, sign, text = direction
    lo, hi = (rect[0], rect[1]) if axis == 0 else (rect[2], rect[3])
    lat = (rect[2], rect[3]) if axis == 0 else (rect[0], rect[1])
    far = hi if sign > 0 else lo
    near = lo if sign > 0 else hi
    approached = False
    for t, x, y, _ in ev.samples:
        p = (x, y)[axis]
        q = (x, y)[1 - axis]
        if sign * p <= sign * near + EPS:
            approached = True
        elif approached and sign * p > sign * far + EPS and lat[0] - EPS <= q <= lat[1] + EPS:
            return _result(
                PASS,
                f"base crossed {box['name']} ({box['role']}) in direction {text} at {t:.2f} s",
                step_details(time=t),
            )
    end = ev.samples[-1][0]
    return _result(
        FAIL,
        f"base did not pass beyond {box['name']} ({box['role']}) in direction {text} "
        f"by the end of the recording at {end:.2f} s",
    )


# --- 3. raised landing ---------------------------------------------------------------------------


def _top(g) -> float:
    try:
        if world_geometry.is_pitched_ramp(g):
            return max(c[2] for c in world_geometry.pitched_ramp_corners(g))
        return world_geometry.top(g)
    except (KeyError, TypeError, ValueError, IndexError):
        return float("-inf")


def _upright_floor(ev: Evidence, world) -> tuple[float, float] | None:
    """``(standing clearance, lowest clearance still counted as upright)``."""
    values = []
    for _, x, y, z in ev.samples:
        s = _support(world, x, y, z)
        if s is not None:
            values.append(z - s[0])
    if not values:
        return None
    standing = values[0]
    # Upright means within a quarter of the standing clearance of it (and at least the world's
    # distance tolerance). The recording's own lowest clearance is not used: a fall would widen it.
    return standing, standing - max(_tol(world), 0.25 * standing)


def _landing_target(check, world):
    """``(footprint, surface height or None, label, geometry name or None, why)``."""
    place_name = check.get("place")
    if isinstance(place_name, str):
        place = _place(world, place_name)
        rect = _region(place)
        if rect is None:
            return None, None, None, None, f"the world has no region place named {place_name!r}"
        z = place.get("z", 0.0)
        if not _num(z):
            return None, None, None, None, f"region {place_name!r} has no readable height"
        return rect, float(z), f"region {place_name}", None, None
    targets, why = _select(world, check.get("target"), ("step",))
    if why:
        return None, None, None, None, why
    if len(targets) > 1:
        if check.get("target") is None:
            targets = [max(targets, key=_top)]
        else:
            return None, None, None, None, "the check must name one step or ramp as its target"
    g = targets[0]
    rect = _footprint(g)
    if rect is None:
        return None, None, None, None, f"{g['name']} has no readable footprint"
    if g.get("role") == "step":
        return rect, _top(g), f"{g['name']} (step)", g["name"], None
    if g.get("role") == "ramp":
        return rect, None, f"{g['name']} (ramp top)", g["name"], None
    return None, None, None, None, f"{g['name']} is not a step, landing or ramp"


def _ramp_top(world, name, rect) -> float:
    x0, x1, y0, y1 = rect
    best = float("-inf")
    for i in range(21):
        for j in range(21):
            x = x0 + (x1 - x0) * i / 20
            y = y0 + (y1 - y0) * j / 20
            for h, n in _surfaces(world, x, y):
                if n == name:
                    best = max(best, h)
    return best


def _landing(check, ev: Evidence, world):
    if ev.pose_problem is not None:
        return _not_checked(ev.pose_problem)
    if _geometry(world) is None:
        return _not_checked("the scenario's world is not available")
    rect, height, label, geom, why = _landing_target(check, world)
    if why:
        return _not_checked(why)
    upright = _upright_floor(ev, world)
    if upright is None:
        return _not_checked("no walkable surface is recorded under the base")
    _, min_clearance = upright
    tol = _tol(world)
    roles = _roles_by_name(world)
    ramp_top = _ramp_top(world, geom, rect) if height is None else None
    for t, x, y, z in ev.samples:
        if not _in_rect(x, y, rect):
            continue
        s = _support(world, x, y, z)
        if s is None:
            continue
        surface, name = s
        if height is not None:
            if abs(surface - height) > tol:
                continue
        elif roles.get(name) != "ramp" or name != geom or surface < ramp_top - tol:
            continue
        if z - surface >= min_clearance:
            return _result(
                PASS,
                f"base reached {label} at height {_fmt(surface)} m at {t:.2f} s",
                step_details(time=t),
            )
    end = ev.samples[-1][0]
    return _result(
        FAIL,
        f"base did not reach {label} upright by the end of the recording at {end:.2f} s",
    )


# --- 4 & 5. dwell --------------------------------------------------------------------------------


def _hold_limits(check, limits, world) -> tuple[float, float]:
    def pick(name, default):
        v = limits.get(name) if isinstance(limits, dict) else None
        if not _num(v) or v <= 0:
            v = check.get(name)
        return float(v) if _num(v) and v > 0 else default

    return pick("hold_position", max(_tol(world), 0.05)), pick("hold_speed", 0.05)


def _longest_hold(samples, inside, radius, speed):
    """``(longest hold s, its start, hold still running at the end)``.

    A hold runs over consecutive samples that are inside and stay within ``radius`` of the sample
    that started it, with speed between consecutive samples at most ``speed``.
    """
    best, best_start = 0.0, None
    start = None
    anchor = None
    prev = None
    for s in samples:
        t, x, y = s[0], s[1], s[2]
        ok = inside(s)
        if ok and start is not None:
            if math.hypot(x - anchor[0], y - anchor[1]) > radius + EPS:
                ok = False
            elif prev is not None and t > prev[0]:
                if math.hypot(x - prev[1], y - prev[2]) / (t - prev[0]) > speed + EPS:
                    ok = False
        if ok:
            if start is None:
                start, anchor = t, (x, y)
            if t - start > best:
                best, best_start = t - start, start
        elif inside(s):
            # Broke the hold envelope while still inside: a new hold starts at this sample.
            start, anchor = t, (x, y)
        else:
            start = None
        prev = s
    return best, best_start, start is not None


def _dwell(check, ev: Evidence, limits, missing, world, slope: bool):
    if ev.pose_problem is not None:
        return _not_checked(ev.pose_problem)
    if _geometry(world) is None:
        return _not_checked("the scenario's world is not available")
    need, problem = _limit(check, limits, missing)
    if problem:
        return ("limit", problem)
    if need <= 0:
        return _not_checked("the dwell time limit is not positive")
    if slope:
        targets, why = _select(world, check.get("target"), ("ramp",))
        if why:
            return _not_checked(why)
        if len(targets) > 1:
            return _not_checked(
                "the world has several ramps; the check must name one as its target"
            )
        ramp = targets[0]
        if ramp.get("role") != "ramp":
            return _not_checked(f"{ramp['name']} is not a ramp")
        rect = _footprint(ramp)
        if rect is None:
            return _not_checked(f"{ramp['name']} has no readable footprint")
        upright = _upright_floor(ev, world)
        if upright is None:
            return _not_checked("no walkable surface is recorded under the base")
        min_clearance = upright[1]
        ramp_name = ramp["name"]
        label = f"ramp {ramp_name}"

        def inside(s):
            _, x, y, z = s
            if not _in_rect(x, y, rect):
                return False
            sup = _support(world, x, y, z)
            if sup is None or sup[1] != ramp_name:
                return False
            return z - sup[0] >= min_clearance
    else:
        place_name = check.get("place")
        rect = _region(_place(world, place_name)) if isinstance(place_name, str) else None
        if rect is None:
            return _not_checked(f"the world has no region place named {place_name!r}")
        label = f"region {place_name}"

        def inside(s):
            return _in_rect(s[1], s[2], rect)

    radius, speed = _hold_limits(check, limits, world)
    best, start, running = _longest_hold(ev.samples, inside, radius, speed)
    details = step_details(
        observed=round(best, 6),
        threshold=need,
        margin=round(best - need, 6),
        unit="s",
        time=start,
    )
    if best >= need - EPS:
        return _result(
            PASS,
            f"held position in {label} for {_fmt(best)} s >= {_fmt(need)} s from {start:.2f} s "
            f"(within {_fmt(radius)} m, at most {_fmt(speed)} m/s)",
            details,
        )
    if running:
        return _result(
            INCONCLUSIVE,
            f"not checked to the end: the recording ends at {ev.samples[-1][0]:.2f} s while the "
            f"robot was still holding in {label}, after {_fmt(best)} s < {_fmt(need)} s",
            details,
        )
    return _result(FAIL, f"longest hold in {label} was {_fmt(best)} s < {_fmt(need)} s", details)


# --- dispatch ------------------------------------------------------------------------------------


def grade(check, evidence: Evidence, limits, missing, world, document) -> tuple:
    """``(verdict, summary, details, reason)`` for one terrain check."""
    measure = check["measure"]
    rules, needs = TERRAIN_RULES[measure]
    if check.get("fail_when") not in rules:
        return _result(
            NOT_EVALUATED,
            f"step {check.get('evaluator')!r} pairs measure {measure!r} with unsupported rule "
            f"{check.get('fail_when')!r}",
            None,
            "unknown_step",
        )
    if (
        "contacts" in needs
        and evidence.contact_problem is None
        and len(evidence.contacts) != len(evidence.samples)
    ):
        evidence.contact_problem = "contacts are not recorded for every observation"
    if measure == "hazard-contacts":
        out = _contacts(check, evidence, limits, missing, world)
    elif measure == "threshold-crossing":
        out = _crossing(check, evidence, world, document)
    elif measure == "raised-landing":
        out = _landing(check, evidence, world)
    elif measure == "region-dwell":
        out = _dwell(check, evidence, limits, missing, world, slope=False)
    else:
        out = _dwell(check, evidence, limits, missing, world, slope=True)
    if out[0] == "limit":
        _, name, why = out[1]
        return _result(
            NOT_EVALUATED,
            f"the run manifest does not give {name} ({why}), so the step was not evaluated",
            None,
            "missing_threshold",
        )
    return out
