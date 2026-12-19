# SPDX-License-Identifier: Apache-2.0
"""Top-down SVG map of the robot's path over the scenario world.

Reads the trial's trajectory samples and world geometry at evaluation time and
produces ``path-map.svg`` using only the reporter's CSS colour variables with
plain hex fallbacks, an accessible ``<title>`` and ``<desc>``, and no scripts
or inline styles.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from xml.sax.saxutils import escape as xml_escape

from livingproof_evaluator_scenario.step_metadata import is_finite_number

PATH_MAP_FILENAME = "path-map.svg"
_WIDTH = 760
_HEADER_H = 54
_FOOTER_H = 34
_PAD_X = 74.0
_PAD_Y = 36.0
_MAX_MAP_H = 360.0
_MIN_MAP_H = 220.0
_MAX_POLYLINE_POINTS = 800
_WORLD_OUTLIER_MARGIN = 2.0

_TOKEN_FALLBACKS = {
    "--bg": "#f4f7fb",
    "--surface": "#ffffff",
    "--text": "#1f2328",
    "--muted": "#59636e",
    "--border": "#d5dee9",
    "--link": "#0b6e6c",
    "--pass": "#1a7f37",
    "--fail": "#cf222e",
    "--inconclusive": "#9a6700",
}


@dataclass(frozen=True)
class PathMapArtifact:
    """Self-describing SVG path map written beside the result JSON."""

    filename: str
    title: str
    description: str
    svg: str


def _color(token: str) -> str:
    return f"var({token}, {_TOKEN_FALLBACKS[token]})"


def _valid_samples(raw_samples: object) -> list[tuple[float, float, float]]:
    if not isinstance(raw_samples, list):
        return []
    out: list[tuple[float, float, float]] = []
    for sample in raw_samples:
        if isinstance(sample, (list, tuple)) and len(sample) >= 3:
            t, x, y = sample[0], sample[1], sample[2]
            if is_finite_number(t) and is_finite_number(x) and is_finite_number(y):
                out.append((float(t), float(x), float(y)))
    out.sort(key=lambda item: item[0])
    return out


def _interpolate_xy(
    samples: list[tuple[float, float, float]], target_t: float
) -> tuple[float, float]:
    if not samples:
        return 0.0, 0.0
    if target_t <= samples[0][0]:
        return samples[0][1], samples[0][2]
    if target_t >= samples[-1][0]:
        return samples[-1][1], samples[-1][2]
    for (t0, x0, y0), (t1, x1, y1) in zip(samples, samples[1:], strict=False):
        if t0 <= target_t <= t1:
            if t1 <= t0:
                return x1, y1
            ratio = (target_t - t0) / (t1 - t0)
            return x0 + (x1 - x0) * ratio, y0 + (y1 - y0) * ratio
    return samples[-1][1], samples[-1][2]


def _two_second_ticks(
    samples: list[tuple[float, float, float]],
) -> list[tuple[float, float, float]]:
    if len(samples) < 2:
        return []
    start_t = samples[0][0]
    end_t = samples[-1][0]
    if end_t - start_t < 2.0:
        return []
    first_tick = max(2.0, math.ceil(start_t / 2.0) * 2.0)
    if first_tick <= start_t:
        first_tick += 2.0
    ticks: list[tuple[float, float, float]] = []
    t = first_tick
    while t < end_t - 0.15 and len(ticks) < 60:
        x, y = _interpolate_xy(samples, t)
        ticks.append((t, x, y))
        t += 2.0
    return ticks


def _decimate(samples: list[tuple[float, float, float]]) -> list[tuple[float, float, float]]:
    n = len(samples)
    if n <= _MAX_POLYLINE_POINTS:
        return samples
    step = (n - 1) / (_MAX_POLYLINE_POINTS - 1)
    indices = {round(i * step) for i in range(_MAX_POLYLINE_POINTS)}
    indices.add(0)
    indices.add(n - 1)
    return [samples[i] for i in sorted(indices)]


def _extract_world(world: dict, parameters: dict | None) -> dict:
    geometry = world.get("geometry") if isinstance(world.get("geometry"), list) else []
    floors: list[tuple[float, float, float, float, str]] = []
    walls: list[tuple[float, float, float, float, str]] = []
    for item in geometry:
        if not isinstance(item, dict) or item.get("type") != "box":
            continue
        centre = item.get("centre")
        size = item.get("size")
        if not (
            isinstance(centre, list)
            and len(centre) >= 2
            and isinstance(size, list)
            and len(size) >= 2
            and is_finite_number(centre[0])
            and is_finite_number(centre[1])
            and is_finite_number(size[0])
            and is_finite_number(size[1])
        ):
            continue
        cx, cy = float(centre[0]), float(centre[1])
        sx, sy = abs(float(size[0])), abs(float(size[1]))
        rect = (
            cx - sx / 2.0,
            cx + sx / 2.0,
            cy - sy / 2.0,
            cy + sy / 2.0,
            str(item.get("name") or ""),
        )
        if item.get("role") == "floor":
            floors.append(rect)
        elif item.get("role") == "wall":
            walls.append(rect)

    places_raw = world.get("places") if isinstance(world.get("places"), list) else []
    places_by_name = {
        p["name"]: p for p in places_raw if isinstance(p, dict) and isinstance(p.get("name"), str)
    }
    param_places = (parameters or {}).get("places") if isinstance(parameters, dict) else None
    param_places = param_places if isinstance(param_places, dict) else {}

    route_name = param_places.get("route")
    route_place = places_by_name.get(route_name) if isinstance(route_name, str) else None
    if route_place is None:
        route_place = next(
            (p for p in places_raw if isinstance(p, dict) and p.get("type") == "polyline"),
            None,
        )
    route_pts: list[tuple[float, float]] = []
    if isinstance(route_place, dict) and isinstance(route_place.get("points"), list):
        for pt in route_place["points"]:
            if (
                isinstance(pt, (list, tuple))
                and len(pt) >= 2
                and is_finite_number(pt[0])
                and is_finite_number(pt[1])
            ):
                route_pts.append((float(pt[0]), float(pt[1])))

    def _segment(name: object) -> list[tuple[float, float]] | None:
        place = places_by_name.get(name) if isinstance(name, str) else None
        if not isinstance(place, dict) or not isinstance(place.get("points"), list):
            return None
        pts: list[tuple[float, float]] = []
        for pt in place["points"]:
            if (
                isinstance(pt, (list, tuple))
                and len(pt) >= 2
                and is_finite_number(pt[0])
                and is_finite_number(pt[1])
            ):
                pts.append((float(pt[0]), float(pt[1])))
        return pts if len(pts) == 2 else None

    has_exit_place = "exit" in param_places and param_places.get("exit") is not None
    has_phases = isinstance((parameters or {}).get("phases"), list)
    exit_name = param_places.get("exit") if has_exit_place else (None if has_phases else "exit")
    exit_seg = _segment(exit_name) if isinstance(exit_name, str) else None
    entrance_name: object = "entrance"
    traversals = world.get("traversals") if isinstance(world, dict) else None
    if isinstance(traversals, list):
        for traversal in traversals:
            if not isinstance(traversal, dict):
                continue
            route_match = isinstance(route_name, str) and traversal.get("route") == route_name
            finish_match = isinstance(exit_name, str) and traversal.get("finish") == exit_name
            if (route_match or (not isinstance(route_name, str) and finish_match)) and isinstance(
                traversal.get("from"), str
            ):
                entrance_name = traversal["from"]
                break
    entrance_seg = _segment(entrance_name)

    through_names = param_places.get("through")
    through_names = through_names if isinstance(through_names, list) else []
    through_regions: list[tuple[str, float, float, float, float]] = []
    for name in through_names:
        place = places_by_name.get(name) if isinstance(name, str) else None
        if isinstance(place, dict) and place.get("type") == "region":
            xr, yr = place.get("x"), place.get("y")
            if (
                isinstance(xr, list)
                and len(xr) == 2
                and isinstance(yr, list)
                and len(yr) == 2
                and all(is_finite_number(v) for v in (*xr, *yr))
            ):
                through_regions.append(
                    (
                        str(name),
                        float(min(xr[0], xr[1])),
                        float(max(xr[0], xr[1])),
                        float(min(yr[0], yr[1])),
                        float(max(yr[0], yr[1])),
                    )
                )
    seen_regions = {entry[0] for entry in through_regions}
    if isinstance((parameters or {}).get("regions"), dict):
        for name, region in parameters["regions"].items():
            if not isinstance(region, dict) or str(name) in seen_regions:
                continue
            xr, yr = region.get("x"), region.get("y")
            if (
                isinstance(xr, list)
                and len(xr) == 2
                and isinstance(yr, list)
                and len(yr) == 2
                and all(is_finite_number(v) for v in (*xr, *yr))
            ):
                through_regions.append(
                    (
                        str(name),
                        float(min(xr[0], xr[1])),
                        float(max(xr[0], xr[1])),
                        float(min(yr[0], yr[1])),
                        float(max(yr[0], yr[1])),
                    )
                )

    return {
        "floors": floors,
        "walls": walls,
        "route": route_pts,
        "entrance": entrance_seg,
        "exit": exit_seg,
        "through": through_regions,
    }


def _offset_polyline(
    route: list[tuple[float, float]], distance: float, side: float
) -> list[tuple[float, float]]:
    """Compute a parallel polyline at signed normal offset ``side * distance``."""
    if len(route) < 2 or distance <= 0:
        return []
    segments: list[
        tuple[tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float]]
    ] = []
    for p0, p1 in zip(route, route[1:], strict=False):
        dx = p1[0] - p0[0]
        dy = p1[1] - p0[1]
        length = math.hypot(dx, dy)
        if length <= 1e-9:
            continue
        ux, uy = dx / length, dy / length
        nx, ny = -uy * side, ux * side
        a = (p0[0] + distance * nx, p0[1] + distance * ny)
        b = (p1[0] + distance * nx, p1[1] + distance * ny)
        segments.append((a, b, (ux, uy), p1))
    if not segments:
        return []
    out: list[tuple[float, float]] = [segments[0][0]]
    for (a0, b0, u0, corner), (a1, _b1, u1, _end) in zip(segments, segments[1:], strict=False):
        det = u0[0] * u1[1] - u0[1] * u1[0]
        if abs(det) > 1e-5:
            da_x = a1[0] - a0[0]
            da_y = a1[1] - a0[1]
            t = (da_x * u1[1] - da_y * u1[0]) / det
            ix = a0[0] + t * u0[0]
            iy = a0[1] + t * u0[1]
            if math.hypot(ix - corner[0], iy - corner[1]) <= 4.0 * distance:
                out.append((ix, iy))
                continue
        out.append(b0)
        out.append(a1)
    out.append(segments[-1][1])
    return out


def _map_title(world: dict) -> str:
    raw = world.get("title") if isinstance(world, dict) else None
    if isinstance(raw, str) and raw.strip():
        clean = raw.strip().lower()
        return f"Path over the {clean}"
    return "Path over the world"


def _stop_callout(
    end: object,
    departure: dict | None,
    end_t: float,
    steps: list[dict],
    time_limit: object = None,
) -> tuple[str, str]:
    if isinstance(departure, dict) and not departure.get("malformed"):
        via = str(departure.get("via") or "boundary")
        dep_t = departure.get("time")
        t_val = float(dep_t) if is_finite_number(dep_t) else end_t
        return f"Left via {via} ({t_val:.2f} s)", "--fail"
    if isinstance(end, str) and end:
        if end in ("crossed_exit", "mission-done"):
            exit_step = next(
                (s for s in steps if s.get("id", "").endswith("exit-reached")),
                None,
            )
            tone = "--pass" if not any(s.get("verdict") == "FAIL" for s in steps) else "--link"
            if exit_step and exit_step.get("verdict") == "FAIL":
                tone = "--fail"
            return f"Crossed exit ({end_t:.2f} s)", tone
        if end == "time_limit":
            tone = "--fail" if any(s.get("verdict") == "FAIL" for s in steps) else "--inconclusive"
            if is_finite_number(time_limit) and end_t < float(time_limit) - 0.5:
                return f"Ended early ({end_t:.2f} s)", tone
            return f"Time limit ({end_t:.2f} s)", tone
        if end == "non_finite_state":
            return f"Simulation broke ({end_t:.2f} s)", "--fail"
        if "left" in end:
            return f"Left bounds ({end_t:.2f} s)", "--fail"
    if any(s.get("verdict") == "FAIL" for s in steps):
        return f"Ended at {end_t:.2f} s", "--fail"
    if any(s.get("verdict") in ("INCONCLUSIVE", "NOT_EVALUATED") for s in steps):
        return f"Ended at {end_t:.2f} s", "--inconclusive"
    return f"Finished ({end_t:.2f} s)", "--pass"


def _step_title(step: dict) -> str:
    title = step.get("title")
    if isinstance(title, str) and title.strip():
        return title.strip()
    return str(step.get("id") or "check")


def _build_description(
    samples: list[tuple[float, float, float]],
    steps: list[dict],
    missed_items: list[tuple[int, dict, float | None]],
    stop_label: str,
) -> str:
    start = samples[0]
    end = samples[-1]
    duration = max(0.0, end[0] - start[0])
    parts = [
        (
            f"Top-down path from ({start[1]:.2f}, {start[2]:.2f}) m to "
            f"({end[1]:.2f}, {end[2]:.2f}) m over {duration:.2f} s; {stop_label}."
        )
    ]
    if missed_items:
        entries = []
        for idx, step, miss_t in missed_items:
            name = _step_title(step)
            summary = str(step.get("summary") or "failed").strip().rstrip(".")
            if miss_t is not None:
                entries.append(f"({idx}) {name} at {miss_t:.2f} s: {summary}")
            else:
                entries.append(f"({idx}) {name}: {summary}")
        parts.append("Missed checks: " + "; ".join(entries) + ".")
    else:
        met = sum(1 for s in steps if s.get("verdict") == "PASS")
        other = len(steps) - met
        if other == 0 and met > 0:
            parts.append(f"All {met} scenario checks passed.")
        else:
            parts.append(f"{met} of {len(steps)} scenario checks passed; {other} not verified.")
    return " ".join(parts)


def build_path_map(
    samples: list,
    world: dict | None,
    parameters: dict | None,
    limits: dict | None,
    steps: list[dict],
    *,
    end: object = None,
    departure: dict | None = None,
    wall_contacts: list[dict] | None = None,
    filename: str = PATH_MAP_FILENAME,
) -> PathMapArtifact | None:
    """Render ``path-map.svg`` for one trial, or ``None`` when no trajectory or world exists."""
    valid = _valid_samples(samples)
    if not valid or not isinstance(world, dict):
        return None

    geo = _extract_world(world, parameters)
    world_xs: list[float] = []
    world_ys: list[float] = []
    for x0, x1, y0, y1, _ in [*geo["floors"], *geo["walls"]]:
        world_xs.extend([x0, x1])
        world_ys.extend([y0, y1])
    for x, y in geo["route"]:
        world_xs.append(x)
        world_ys.append(y)
    for seg in (geo["entrance"], geo["exit"]):
        if seg:
            for x, y in seg:
                world_xs.append(x)
                world_ys.append(y)
    for _, x0, x1, y0, y1 in geo["through"]:
        world_xs.extend([x0, x1])
        world_ys.extend([y0, y1])

    if not world_xs or not world_ys:
        world_xs = [pt[1] for pt in valid]
        world_ys = [pt[2] for pt in valid]

    w_xmin, w_xmax = min(world_xs), max(world_xs)
    w_ymin, w_ymax = min(world_ys), max(world_ys)

    # Expand viewport slightly for trajectories that step just outside the walls, while
    # ignoring extreme divergence spikes so the world remains legible.
    xs = list(world_xs)
    ys = list(world_ys)
    for _, sx, sy in valid:
        if (
            w_xmin - _WORLD_OUTLIER_MARGIN <= sx <= w_xmax + _WORLD_OUTLIER_MARGIN
            and w_ymin - _WORLD_OUTLIER_MARGIN <= sy <= w_ymax + _WORLD_OUTLIER_MARGIN
        ):
            xs.append(sx)
            ys.append(sy)

    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    world_w = max(xmax - xmin, 1.0)
    world_h = max(ymax - ymin, 0.8)

    avail_w = _WIDTH - 2.0 * _PAD_X
    scale = min(avail_w / world_w, _MAX_MAP_H / world_h)
    map_draw_w = world_w * scale
    map_draw_h = max(world_h * scale, _MIN_MAP_H - 2.0 * _PAD_Y)
    map_box_h = max(_MIN_MAP_H, min(_MAX_MAP_H + 2.0 * _PAD_Y, map_draw_h + 2.0 * _PAD_Y))
    total_h = int(round(_HEADER_H + map_box_h + _FOOTER_H))

    origin_x = (_WIDTH - map_draw_w) / 2.0
    origin_y = _HEADER_H + (map_box_h - world_h * scale) / 2.0

    def tx(wx: float) -> float:
        return origin_x + (wx - xmin) * scale

    def ty(wy: float) -> float:
        return origin_y + (ymax - wy) * scale

    def clamp_pt(wx: float, wy: float) -> tuple[float, float]:
        sx = max(12.0, min(_WIDTH - 12.0, tx(wx)))
        sy = max(_HEADER_H + 12.0, min(_HEADER_H + map_box_h - 12.0, ty(wy)))
        return sx, sy

    lateral_limit = (limits or {}).get("lateral_limit") if isinstance(limits, dict) else None
    has_lateral = is_finite_number(lateral_limit) and float(lateral_limit) > 0
    time_limit = (limits or {}).get("time_limit") if isinstance(limits, dict) else None

    end_t = valid[-1][0]
    stop_label, stop_tone = _stop_callout(end, departure, end_t, steps, time_limit)

    missed_steps = [s for s in steps if s.get("verdict") == "FAIL"]
    missed_items: list[tuple[int, dict, float | None]] = []
    for idx, step in enumerate(missed_steps, start=1):
        details = step.get("details") if isinstance(step.get("details"), dict) else {}
        t_val = details.get("time")
        miss_t = float(t_val) if is_finite_number(t_val) else None
        missed_items.append((idx, step, miss_t))

    title = _map_title(world)
    description = _build_description(valid, steps, missed_items, stop_label)

    parts: list[str] = [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_WIDTH} {total_h}" '
            f'width="{_WIDTH}" height="{total_h}" role="img" '
            'aria-labelledby="path-map-title path-map-desc" '
            'font-family="system-ui, -apple-system, sans-serif">'
        ),
        f'<title id="path-map-title">{xml_escape(title)}</title>',
        f'<desc id="path-map-desc">{xml_escape(description)}</desc>',
        (
            f'<rect x="0" y="0" width="{_WIDTH}" height="{total_h}" rx="10" '
            f'fill="{_color("--surface")}" stroke="{_color("--border")}" stroke-width="1"/>'
        ),
    ]

    # Header bar + legend
    header_parts = []
    if has_lateral:
        header_parts.append(f"Lateral limit: \u00b1{float(lateral_limit):.2f} m")
    if is_finite_number(time_limit):
        header_parts.append(f"Time limit: {float(time_limit):g} s")
    header_parts.append(f"Duration: {max(0.0, end_t - valid[0][0]):.2f} s")
    parts.append(
        f'<text x="16" y="25" font-size="12" font-weight="600" '
        f'fill="{_color("--text")}">{xml_escape("   \u00b7   ".join(header_parts))}</text>'
    )
    parts.append(
        f'<line x1="16" y1="38" x2="{_WIDTH - 16}" y2="38" '
        f'stroke="{_color("--border")}" stroke-width="1"/>'
    )

    all_passed = bool(steps) and all(s.get("verdict") == "PASS" for s in steps)
    if missed_items:
        badge_entry = ("Missed #", _color("--fail"), "badge")
    elif all_passed:
        badge_entry = (
            ("Exit pass" if geo["exit"] else "All pass"),
            _color("--pass"),
            "badge",
        )
    else:
        badge_entry = ("Unverified", _color("--inconclusive"), "badge")

    legend_y = 25
    legend_x = _WIDTH - 16
    legend_entries = [
        badge_entry,
        ("2s tick", _color("--link"), "tick"),
        ("Path", _color("--link"), "line"),
        ("Limit", _color("--muted"), "dash"),
    ]
    cur_x = legend_x
    for label, colour, kind in legend_entries:
        est_w = len(label) * 6.5 + 18
        cur_x -= est_w
        if kind == "line":
            parts.append(
                f'<line x1="{cur_x}" y1="{legend_y - 4}" x2="{cur_x + 12}" y2="{legend_y - 4}" '
                f'stroke="{colour}" stroke-width="2.5" stroke-linecap="round"/>'
            )
        elif kind == "dash":
            parts.append(
                f'<line x1="{cur_x}" y1="{legend_y - 4}" x2="{cur_x + 12}" y2="{legend_y - 4}" '
                f'stroke="{colour}" stroke-width="1.5" stroke-dasharray="3 2"/>'
            )
        elif kind == "tick":
            parts.append(
                f'<circle cx="{cur_x + 6}" cy="{legend_y - 4}" r="3" '
                f'fill="{_color("--surface")}" stroke="{colour}" stroke-width="1.8"/>'
            )
        else:
            parts.append(f'<circle cx="{cur_x + 6}" cy="{legend_y - 4}" r="5" fill="{colour}"/>')
        parts.append(
            f'<text x="{cur_x + 15}" y="{legend_y}" font-size="11" '
            f'fill="{_color("--muted")}">{xml_escape(label)}</text>'
        )
        cur_x -= 10

    # 1. Floor boxes
    for x0, x1, y0, y1, _ in geo["floors"]:
        rx, ry = tx(x0), ty(y1)
        rw, rh = max(1.0, (x1 - x0) * scale), max(1.0, (y1 - y0) * scale)
        parts.append(
            f'<rect x="{rx:.1f}" y="{ry:.1f}" width="{rw:.1f}" height="{rh:.1f}" '
            f'fill="{_color("--bg")}" stroke="{_color("--border")}" stroke-width="1"/>'
        )

    # 2. Required through regions (e.g. corner)
    for name, x0, x1, y0, y1 in geo["through"]:
        rx, ry = tx(x0), ty(y1)
        rw, rh = max(1.0, (x1 - x0) * scale), max(1.0, (y1 - y0) * scale)
        parts.append(
            f'<rect x="{rx:.1f}" y="{ry:.1f}" width="{rw:.1f}" height="{rh:.1f}" '
            f'fill="{_color("--link")}" opacity="0.08"/>'
        )
        parts.append(
            f'<rect x="{rx:.1f}" y="{ry:.1f}" width="{rw:.1f}" height="{rh:.1f}" '
            f'fill="none" stroke="{_color("--link")}" stroke-width="1.2" '
            f'stroke-dasharray="4 3" opacity="0.6"/>'
        )
        parts.append(
            f'<text x="{rx + 6:.1f}" y="{ry + 14:.1f}" font-size="10.5" font-weight="600" '
            f'fill="{_color("--link")}">{xml_escape(name)}</text>'
        )

    # 3. Dashed sideways limits and route centreline
    if len(geo["route"]) >= 2:
        if has_lateral:
            for side in (1.0, -1.0):
                offset_pts = _offset_polyline(geo["route"], float(lateral_limit), side)
                if len(offset_pts) >= 2:
                    pts_attr = " ".join(f"{tx(px):.1f},{ty(py):.1f}" for px, py in offset_pts)
                    parts.append(
                        f'<polyline points="{pts_attr}" fill="none" stroke="{_color("--muted")}" '
                        'stroke-width="1.3" stroke-dasharray="5 4" opacity="0.7"/>'
                    )
        route_attr = " ".join(f"{tx(px):.1f},{ty(py):.1f}" for px, py in geo["route"])
        parts.append(
            f'<polyline points="{route_attr}" fill="none" stroke="{_color("--muted")}" '
            'stroke-width="1.2" stroke-dasharray="2 4" opacity="0.6"/>'
        )

    # 4. Walls (highlight walls with contacts)
    touched_walls = {
        str(c.get("wall"))
        for c in (wall_contacts or [])
        if isinstance(c, dict) and isinstance(c.get("wall"), str)
    }
    for x0, x1, y0, y1, name in geo["walls"]:
        rx, ry = tx(x0), ty(y1)
        rw, rh = max(2.0, (x1 - x0) * scale), max(2.0, (y1 - y0) * scale)
        hit = name in touched_walls
        stroke = _color("--fail") if hit else _color("--muted")
        fill = _color("--fail") if hit else _color("--border")
        fill_opacity = "0.28" if hit else "0.85"
        parts.append(
            f'<rect x="{rx:.1f}" y="{ry:.1f}" width="{rw:.1f}" height="{rh:.1f}" '
            f'fill="{fill}" fill-opacity="{fill_opacity}" stroke="{stroke}" '
            f'stroke-width="{1.6 if hit else 1.1}"><title>{xml_escape(name or "wall")}</title></rect>'
        )

    # 5. Entrance and Exit segments
    if geo["entrance"]:
        (ex0, ey0), (ex1, ey1) = geo["entrance"]
        sx0, sy0 = tx(ex0), ty(ey0)
        sx1, sy1 = tx(ex1), ty(ey1)
        parts.append(
            f'<line x1="{sx0:.1f}" y1="{sy0:.1f}" x2="{sx1:.1f}" y2="{sy1:.1f}" '
            f'stroke="{_color("--muted")}" stroke-width="3" stroke-linecap="round"/>'
        )
        horizontal_entrance = abs(sy0 - sy1) < abs(sx0 - sx1)
        if horizontal_entrance:
            lbl_x = (sx0 + sx1) / 2.0
            lbl_y = max(sy0, sy1) + 14.0
            anchor = "middle"
        else:
            lbl_x = max(58.0, min(sx0, sx1) - 6.0)
            lbl_y = (sy0 + sy1) / 2.0 + 4.0
            anchor = "end"
        parts.append(
            f'<text x="{lbl_x:.1f}" y="{lbl_y:.1f}" text-anchor="{anchor}" font-size="11" '
            f'font-weight="600" fill="{_color("--muted")}">Entrance</text>'
        )

    exit_step = next(
        (s for s in steps if s.get("id", "").endswith("exit-reached")),
        None,
    )
    exit_tone = (
        "--pass"
        if exit_step and exit_step.get("verdict") == "PASS"
        else "--fail"
        if exit_step and exit_step.get("verdict") == "FAIL"
        else "--link"
    )
    if geo["exit"]:
        (gx0, gy0), (gx1, gy1) = geo["exit"]
        sx0, sy0 = tx(gx0), ty(gy0)
        sx1, sy1 = tx(gx1), ty(gy1)
        parts.append(
            f'<line x1="{sx0:.1f}" y1="{sy0:.1f}" x2="{sx1:.1f}" y2="{sy1:.1f}" '
            f'stroke="{_color(exit_tone)}" stroke-width="3.5" stroke-linecap="round"/>'
        )
        # Position Exit label cleanly outside the exit line without clipping
        horizontal_exit = abs(sy0 - sy1) < abs(sx0 - sx1)
        if horizontal_exit:
            lbl_x = (sx0 + sx1) / 2.0
            lbl_y = min(sy0, sy1) - 10.0
            anchor = "middle"
        else:
            lbl_x = max(sx0, sx1) + 8.0
            lbl_y = (sy0 + sy1) / 2.0 + 4.0
            anchor = "start"
        parts.append(
            f'<text x="{lbl_x:.1f}" y="{lbl_y:.1f}" text-anchor="{anchor}" font-size="11" '
            f'font-weight="600" fill="{_color(exit_tone)}">Exit</text>'
        )

    # 6. Robot trajectory polyline
    drawn_pts = _decimate(valid)
    path_coords = [clamp_pt(px, py) for _, px, py in drawn_pts]
    path_attr = " ".join(f"{sx:.1f},{sy:.1f}" for sx, sy in path_coords)
    parts.append(
        f'<polyline points="{path_attr}" fill="none" stroke="{_color("--link")}" '
        'stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>'
    )

    # Start dot
    start_sx, start_sy = clamp_pt(valid[0][1], valid[0][2])
    parts.append(
        f'<circle cx="{start_sx:.1f}" cy="{start_sy:.1f}" r="4.5" '
        f'fill="{_color("--surface")}" stroke="{_color("--link")}" stroke-width="2">'
        "<title>Start</title></circle>"
    )

    # 7. Two-second ticks along the path
    last_label_xy: tuple[float, float] | None = None
    for tick_t, wx, wy in _two_second_ticks(valid):
        sx, sy = clamp_pt(wx, wy)
        parts.append(
            f'<circle cx="{sx:.1f}" cy="{sy:.1f}" r="2.8" '
            f'fill="{_color("--surface")}" stroke="{_color("--link")}" stroke-width="1.8">'
            f"<title>{tick_t:.0f} s</title></circle>"
        )
        if (
            last_label_xy is None
            or math.hypot(sx - last_label_xy[0], sy - last_label_xy[1]) >= 26.0
        ):
            parts.append(
                f'<text x="{sx:.1f}" y="{sy - 7:.1f}" text-anchor="middle" font-size="9.5" '
                f'font-weight="600" fill="{_color("--muted")}">{tick_t:.0f}s</text>'
            )
            last_label_xy = (sx, sy)

    # 8. Passing exit tick OR failing numbered markers + departure callout
    if all_passed:
        exit_t = end_t
        done_step = exit_step or next(
            (s for s in steps if s.get("id", "").endswith("completed")),
            None,
        )
        if done_step and isinstance(done_step.get("details"), dict):
            et = done_step["details"].get("time")
            if is_finite_number(et):
                exit_t = float(et)
        ex, ey = _interpolate_xy(valid, exit_t)
        esx, esy = clamp_pt(ex, ey)
        done_label = "Passed exit" if geo["exit"] else "Completed"
        parts.append(
            f'<circle cx="{esx:.1f}" cy="{esy:.1f}" r="10" '
            f'fill="{_color("--pass")}" stroke="{_color("--surface")}" stroke-width="2">'
            f"<title>{done_label} at {exit_t:.2f} s</title></circle>"
        )
        parts.append(
            f'<path d="M {esx - 4.5:.1f} {esy + 0.3:.1f} L {esx - 1.2:.1f} {esy + 3.8:.1f} '
            f'L {esx + 4.8:.1f} {esy - 3.2:.1f}" fill="none" stroke="{_color("--surface")}" '
            'stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>'
        )
    else:
        placed: list[tuple[float, float]] = []
        for idx, step, miss_t in missed_items:
            target_t = miss_t if miss_t is not None else end_t
            wx, wy = _interpolate_xy(valid, target_t)
            anchor_sx, anchor_sy = clamp_pt(wx, wy)
            msx, msy = anchor_sx, anchor_sy
            # Avoid overlapping previous numbered markers
            offset_idx = 0
            while (
                any(math.hypot(msx - px, msy - py) < 20.0 for px, py in placed) and offset_idx < 8
            ):
                angle = offset_idx * (math.pi / 4.0) - math.pi / 2.0
                msx = max(14.0, min(_WIDTH - 14.0, anchor_sx + 20.0 * math.cos(angle)))
                msy = max(
                    _HEADER_H + 14.0,
                    min(_HEADER_H + map_box_h - 14.0, anchor_sy + 20.0 * math.sin(angle)),
                )
                offset_idx += 1
            placed.append((msx, msy))
            if math.hypot(msx - anchor_sx, msy - anchor_sy) > 2.0:
                parts.append(
                    f'<line x1="{anchor_sx:.1f}" y1="{anchor_sy:.1f}" x2="{msx:.1f}" y2="{msy:.1f}" '
                    f'stroke="{_color("--fail")}" stroke-width="1.2"/>'
                )
                parts.append(
                    f'<circle cx="{anchor_sx:.1f}" cy="{anchor_sy:.1f}" r="3" fill="{_color("--fail")}"/>'
                )
            tip = f"({idx}) {_step_title(step)}"
            if miss_t is not None:
                tip += f" at {miss_t:.2f} s"
            parts.append(
                f'<circle cx="{msx:.1f}" cy="{msy:.1f}" r="10" '
                f'fill="{_color("--fail")}" stroke="{_color("--surface")}" stroke-width="1.8">'
                f"<title>{xml_escape(tip)}</title></circle>"
            )
            parts.append(
                f'<text x="{msx:.1f}" y="{msy + 4:.1f}" text-anchor="middle" font-size="11" '
                f'font-weight="700" fill="{_color("--surface")}">{idx}</text>'
            )

        # Callout where the robot left or stopped
        end_wx, end_wy = valid[-1][1], valid[-1][2]
        end_sx, end_sy = clamp_pt(end_wx, end_wy)
        parts.append(
            f'<circle cx="{end_sx:.1f}" cy="{end_sy:.1f}" r="4.5" '
            f'fill="{_color(stop_tone)}" stroke="{_color("--surface")}" stroke-width="1.5">'
            f"<title>{xml_escape(stop_label)}</title></circle>"
        )
        box_w = min(220.0, max(110.0, len(stop_label) * 6.8 + 20.0))
        box_h = 22.0
        # Place callout to avoid edges
        box_x = end_sx - box_w / 2.0
        box_x = max(14.0, min(_WIDTH - box_w - 14.0, box_x))
        above_y = end_sy - 30.0
        below_y = end_sy + 14.0
        box_y = (
            above_y
            if above_y >= _HEADER_H + 8.0
            else min(_HEADER_H + map_box_h - box_h - 6.0, below_y)
        )
        parts.append(
            f'<rect x="{box_x:.1f}" y="{box_y:.1f}" width="{box_w:.1f}" height="{box_h:.1f}" '
            f'rx="6" fill="{_color("--surface")}" stroke="{_color(stop_tone)}" stroke-width="1.3"/>'
        )
        parts.append(
            f'<text x="{box_x + box_w / 2.0:.1f}" y="{box_y + 15:.1f}" text-anchor="middle" '
            f'font-size="11" font-weight="600" fill="{_color(stop_tone)}">{xml_escape(stop_label)}</text>'
        )

    # Footer bar
    footer_top = _HEADER_H + map_box_h
    parts.append(
        f'<line x1="16" y1="{footer_top:.1f}" x2="{_WIDTH - 16}" y2="{footer_top:.1f}" '
        f'stroke="{_color("--border")}" stroke-width="1"/>'
    )
    parts.append(
        f'<text x="16" y="{footer_top + 21:.1f}" font-size="11.5" font-weight="600" '
        f'fill="{_color(stop_tone)}">{xml_escape("End: " + stop_label)}</text>'
    )
    met_count = sum(1 for s in steps if s.get("verdict") == "PASS")
    missed_count = len(missed_steps)
    other_count = len(steps) - met_count - missed_count
    tally = f"{met_count} met \u00b7 {missed_count} missed"
    if other_count > 0:
        tally += f" \u00b7 {other_count} unverified"
    parts.append(
        f'<text x="{_WIDTH - 16}" y="{footer_top + 21:.1f}" text-anchor="end" font-size="11.5" '
        f'fill="{_color("--muted")}">{xml_escape(tally)}</text>'
    )
    parts.append("</svg>")
    return PathMapArtifact(
        filename=filename,
        title=title,
        description=description,
        svg="\n".join(parts) + "\n",
    )
