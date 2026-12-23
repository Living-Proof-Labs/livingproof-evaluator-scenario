# SPDX-License-Identifier: Apache-2.0
"""Grade a trial as livingproof-verifier records it.

The verifier records, for the one trial a run drives, an evidence manifest and a trial file. The
manifest gains ``scenario``, ``parameters`` (every resolved input, limit and precondition, such as
``time_limit``, ``lateral_limit``, ``exit_segment``, ``fall_height`` and ``fits_width``), the world's id,
version and sha256, and ``trial`` (``name``, ``path``, ``sha256``, ``outcome``). ``trial.path`` names the trial
file, beside the manifest: ``{"end", "observations"}`` (or just the list of observations for an
open-loop trial), each observation ``{step, time_s, values}``. The simulator's own ``values`` carry
``base_pose.position`` (x, y, z in the world frame) and ``contacts`` (``geom_a``, ``geom_b``, ``depth``).

This module reads that record and grades it with the steps the scenario's parameter file names,
through the same step checks the MCAP runner uses. It does not derive a limit: the limits are the
recorded ``parameters``. A limit the record does not give leaves its step ``NOT_EVALUATED``
(``missing_threshold``). A recorded ``fits_width`` that is false is graded before anything else: the robot
does not fit the scenario, so no step is graded against limits that are meaningless for it (the
lateral limit is negative), every step is ``INCONCLUSIVE`` and the result carries one verdict-tier
finding that says why. For the straight-route scenario, which has no world file, a recorded world whose
sha256 is missing or is not that scenario's world is treated the same way: its route, exit and walls
cannot be trusted. That uses the contract's existing vocabulary only.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from livingproof_evaluator_scenario import checks, media, path_map, result, runner
from livingproof_evaluator_scenario.compat import frozen_wall_names, frozen_world, straight_route
from livingproof_evaluator_scenario.errors import EvaluationError
from livingproof_evaluator_scenario.runner import INCONCLUSIVE
from livingproof_evaluator_scenario.step_metadata import step_copy

SOURCE = "the trial's observations"
FITS_WIDTH = "fits_width"
WALL_ROLE = "wall"


def is_recorded_run(manifest) -> bool:
    """True for an evidence manifest the verifier recorded: it names its one ``trial``."""
    return isinstance(manifest, dict) and isinstance(manifest.get("trial"), dict)


def _num(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def read_trial(manifest_path: Path, manifest: dict) -> tuple[dict, list, bytes]:
    """``(trial entry, observations, trial file bytes)`` for the trial the manifest records.

    The trial file is read from beside the manifest, and its sha256 must be the recorded one.
    """
    trial = manifest["trial"]
    for key in ("name", "path", "sha256"):
        if not isinstance(trial.get(key), str) or not trial[key]:
            raise EvaluationError(f"ERROR: manifest trial.{key} is missing (no {key}).")
    base = Path(manifest_path).resolve().parent
    path = (base / trial["path"]).resolve()
    if base not in path.parents or not path.is_file():
        raise EvaluationError(
            f"ERROR: trial file {trial['path']!r} is not a file beside the manifest."
        )
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != trial["sha256"]:
        raise EvaluationError(
            f"ERROR: trial file {trial['path']} sha256 is not the one the manifest records."
        )
    try:
        document = json.loads(raw)
    except ValueError as exc:
        raise EvaluationError(f"ERROR: trial file {trial['path']} is not JSON: {exc}.") from None
    observations = document.get("observations") if isinstance(document, dict) else document
    if not isinstance(observations, list):
        raise EvaluationError(
            f"ERROR: trial file {trial['path']} is neither a list of observations nor an "
            "object with an observations list."
        )
    return trial, observations, raw


def wall_names(world: dict | None, recorded_world) -> tuple[str, ...] | None:
    """The geometry names whose contacts are wall contacts, or ``None`` when nothing names them.

    A world document names its walls by geometry role. Without one, the frozen scenario's own
    world is recognised by the sha256 the verifier recorded for it.
    """
    if isinstance(world, dict):
        geometry = world.get("geometry")
        if isinstance(geometry, list):
            return tuple(
                item["name"]
                for item in geometry
                if isinstance(item, dict)
                and item.get("role") == WALL_ROLE
                and isinstance(item.get("name"), str)
            )
        return None
    return frozen_wall_names(recorded_world)


def _position(observation):
    values = observation.get("values") if isinstance(observation, dict) else None
    pose = values.get("base_pose") if isinstance(values, dict) else None
    position = pose.get("position") if isinstance(pose, dict) else None
    time = observation.get("time_s") if isinstance(observation, dict) else None
    if (
        _num(time)
        and isinstance(position, list)
        and len(position) == 3
        and all(_num(v) for v in position)
    ):
        return time, position
    return None


def _touches(observation, walls) -> dict[str, float] | None:
    """Each wall touched in this observation and its depth, or ``None`` if contacts are unreadable."""
    values = observation.get("values") if isinstance(observation, dict) else None
    contacts = values.get("contacts") if isinstance(values, dict) else None
    if not isinstance(contacts, list):
        return None
    touched: dict[str, float] = {}
    for contact in contacts:
        if not isinstance(contact, dict) or not _num(contact.get("depth")):
            return None
        names = [contact.get("geom_a"), contact.get("geom_b")]
        if not all(isinstance(name, str) for name in names):
            return None
        for name in names:
            # A contact with depth below zero is within the margin, not touching.
            if name in walls and contact["depth"] >= 0:
                touched[name] = max(touched.get(name, 0.0), contact["depth"])
    return touched


def _quaternion(observation):
    from livingproof_evaluator_scenario.phases import normalize_quaternion

    values = observation.get("values") if isinstance(observation, dict) else None
    pose = values.get("base_pose") if isinstance(values, dict) else None
    time = observation.get("time_s") if isinstance(observation, dict) else None
    raw = pose.get("quaternion") if isinstance(pose, dict) else None
    if not _num(time):
        return None
    quat = normalize_quaternion(raw)
    if quat is None:
        return None
    return time, quat


def read_signals(observations: list, walls: tuple[str, ...] | None) -> dict:
    """The observables the steps read, from the verifier's per-tick observations."""
    base = runner._Signal(SOURCE)
    height = runner._Signal(SOURCE)
    contact = runner._Signal(SOURCE)
    orientation = runner._Signal(SOURCE)
    for observation in observations:
        found = _position(observation)
        if found is None:
            base.problem = height.problem = (
                "an observation has no finite time_s or base_pose.position"
            )
            base.rows, height.rows = [], []
            break
        time, (x, y, z) = found
        base.rows.append({"t": time, "x": x, "y": y})
        height.rows.append({"t": time, "z": z})
    for observation in observations:
        qfound = _quaternion(observation)
        if qfound is None:
            orientation.problem = "an observation has no finite non-zero base_pose.quaternion"
            orientation.rows = []
            break
        time, (qw, qx, qy, qz) = qfound
        orientation.rows.append({"t": time, "w": qw, "x": qx, "y": qy, "z": qz})
    if walls is None:
        contact.problem = "the trial's world is unknown, so its walls are not named"
    else:
        _contacts(observations, walls, contact)
    return {
        "base": base,
        "base_height": height,
        "body_contact": contact,
        "base_orientation": orientation,
    }


def _contacts(observations: list, walls: tuple[str, ...], signal) -> None:
    """Wall contact events: a run of consecutive observations touching one wall is one event."""
    open_events: dict[str, dict] = {}
    for observation in observations:
        touched = _touches(observation, walls)
        time = observation.get("time_s") if isinstance(observation, dict) else None
        if touched is None or not _num(time):
            signal.problem = "an observation has no readable contacts"
            signal.rows = []
            return
        for wall, depth in sorted(touched.items()):
            event = open_events.get(wall)
            if event is None:
                event = {"wall": wall, "t": time, "start": time, "end": time, "depth": depth}
                open_events[wall] = event
                signal.rows.append(event)
            else:
                event["end"] = time
                event["depth"] = max(event["depth"], depth)
        for wall in [wall for wall in open_events if wall not in touched]:
            del open_events[wall]
    signal.rows.sort(key=lambda row: (row["start"], row["wall"]))


def thresholds_from_parameters(parameters: dict, document: dict) -> tuple[dict, dict]:
    """``(thresholds, missing)``: the limits the record gives, and why the others are missing."""
    recorded = parameters if isinstance(parameters, dict) else {}
    thresholds = {
        name: recorded[name]
        for name in document["limits"]
        if name in recorded and _num(recorded[name])
    }
    missing = {
        name: "it is not a number in the recorded parameters"
        for name in document["limits"]
        if name not in thresholds
    }
    return thresholds, missing


def _recorded_span(observations: list) -> tuple[float | None, float]:
    """``(time of the last observation, time between the last two)``; ``(None, 0)`` if unknown."""
    times = [o.get("time_s") if isinstance(o, dict) else None for o in observations[-2:]]
    if not times or not _num(times[-1]):
        return None, 0.0
    if len(times) == 2 and _num(times[0]) and times[1] > times[0]:
        return times[-1], times[1] - times[0]
    return times[-1], 0.0


def _fits_width(parameters) -> bool | None:
    recorded = parameters.get(FITS_WIDTH) if isinstance(parameters, dict) else None
    if recorded is None or isinstance(recorded, bool):
        return recorded
    raise EvaluationError(
        f"ERROR: recorded parameter {FITS_WIDTH} must be true or false, got {recorded!r}. "
        'Example: {"fits_width": true}.'
    )


def _not_graded(document: dict, summary: str, steps=None, limits: dict | None = None) -> list[dict]:
    by_name = {check["evaluator"]: check for check in document["checks"]}
    names = [check["evaluator"] for check in document["checks"]]
    out = []
    for step_id in names if steps is None else steps:
        title, description = step_copy(by_name.get(step_id), step_id, document, limits)
        out.append(
            {
                "id": step_id,
                "title": title,
                "description": description,
                "verdict": INCONCLUSIVE,
                "summary": summary,
            }
        )
    return out


def _width_finding(parameters: dict, trial_name: str) -> dict:
    values = [parameters.get(k) for k in ("robot_width", "wall_clearance", "clear_width")]
    if all(_num(v) for v in values):
        width, clearance, clear = values
        text = (
            f"The robot does not fit: its width {width:g} m plus {clearance:g} m of clearance "
            f"on each side is {width + 2 * clearance:.3f} m, more than the {clear:g} m clear width."
        )
    else:
        text = "The robot does not fit: its width plus its wall clearance on each side exceeds the clear width."
    return {
        "text": text,
        "severity": "robot does not fit",
        "trial": trial_name[:40],
        "tier": result.TIER,
        "reported_by": result.DISPLAY_NAME,
    }


def _world_finding(recorded_world, trial_name: str) -> dict:
    digest = recorded_world.get("sha256") if isinstance(recorded_world, dict) else None
    told = f"sha256 {digest[:12]}" if isinstance(digest, str) and digest else "no sha256"
    return {
        "text": (
            f"The recorded world ({told}) is not the world this scenario is graded on, "
            "so its route, exit and walls cannot be trusted and no step was graded."
        ),
        "severity": "unknown world",
        "trial": trial_name[:40],
        "tier": result.TIER,
        "reported_by": result.DISPLAY_NAME,
    }


def _grade_with_context(
    manifest: dict, trial: dict, observations: list, thresholds: dict | None, world, document
) -> tuple[list[dict], list[dict], dict | None, dict | None]:
    parameters = manifest.get("parameters")
    fits = _fits_width(parameters)
    if fits is False:
        why = "the robot does not fit the scenario (recorded fits_width is false), so it was not graded"
        return (
            _not_graded(document, why),
            [_width_finding(parameters, trial["name"])],
            None,
            None,
        )
    if world is None and frozen_wall_names(manifest.get("world")) is None:
        # The straight route, its exit and its walls are the frozen world's. A recorded world that
        # is not that world (no sha256, or another one) has geometry nothing here can trust.
        why = (
            "the recorded world is not the scenario's world (its sha256 is missing or differs), "
            "so the route, the exit and the walls are unknown and it was not graded"
        )
        return (
            _not_graded(document, why),
            [_world_finding(manifest.get("world"), trial["name"])],
            None,
            None,
        )
    if trial.get("outcome") == "ERROR":
        why = "the verifier recorded this trial as ERROR, which is not a robot result"
        return _not_graded(document, why), [], None, None
    if not observations:
        return _not_graded(document, "the trial file has no observations"), [], None, None
    if thresholds is None:
        thresholds, missing = thresholds_from_parameters(parameters, document)
    else:
        missing = {}
    limits = runner._limits(document, thresholds, missing or None)
    if world is None:
        if "exit_segment" not in limits:
            raise EvaluationError(
                "ERROR: the recorded parameters give no exit_segment, which the straight route "
                'needs. Example: {"exit_segment": 0.75}.'
            )
        route = straight_route(limits["exit_segment"])
    else:
        route = checks._route_from_world(world, document)
    walls = wall_names(world, manifest.get("world"))
    signals = read_signals(observations, walls)
    last, interval = _recorded_span(observations)
    steps = runner.grade_signals(
        signals,
        [],
        limits,
        route,
        document,
        world,
        missing=missing or None,
        recorded_until=last,
        interval=interval,
        observations=observations,
        recorded_parameters=parameters if isinstance(parameters, dict) else None,
    )
    return steps, result.step_findings(steps, trial_id=trial["name"]), limits, signals


def grade(
    manifest: dict, trial: dict, observations: list, thresholds: dict | None, world, document
) -> tuple[list[dict], list[dict]]:
    """``(steps, findings)`` for the recorded trial.

    ``thresholds`` replace the recorded limits when given. ``world`` is the scenario's world
    document, or ``None`` for the straight-route scenario, which has none.
    """
    steps, findings, _, _ = _grade_with_context(
        manifest, trial, observations, thresholds, world, document
    )
    return steps, findings


def _trial_end(raw: bytes) -> str | None:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if isinstance(parsed, dict):
        end = parsed.get("end")
        return end if isinstance(end, str) else None
    return None


def write_run(
    manifest_path,
    out_dir,
    *,
    started_at: str,
    completed_at: str,
    world: dict | None = None,
    parameters: dict | None = None,
    thresholds: dict | None = None,
) -> list[Path]:
    """Write the result for the recorded trial, ``thresholds.json``, and ``path-map.svg`` (when available).

    ``thresholds`` replace the recorded limits when given. Nothing is written if the trial
    cannot be graded.
    """
    manifest_path = Path(manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    trial, observations, raw = read_trial(manifest_path, manifest)
    document = parameters if parameters is not None else checks.parameters_document()
    steps, findings, limits, signals = _grade_with_context(
        manifest, trial, observations, thresholds, world, document
    )
    if thresholds is None:
        graded, missing = thresholds_from_parameters(manifest.get("parameters"), document)
    else:
        graded, missing = thresholds, {}
    bound = media._thresholds_bytes(graded, missing, parameters)
    ident = trial["name"]
    inputs = [
        {"role": "observation", "uri": trial["path"], "sha256": hashlib.sha256(raw).hexdigest()},
        {
            "role": "manifest",
            "uri": manifest_path.name,
            "sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        },
        {
            "role": result.THRESHOLDS_ROLE,
            "uri": result.THRESHOLDS_FILENAME,
            "sha256": hashlib.sha256(bound).hexdigest(),
        },
    ]
    map_artifact = None
    if signals is not None and signals["base"].rows:
        map_world = world
        if map_world is None and frozen_wall_names(manifest.get("world")) is not None:
            half_width = (
                limits["exit_segment"]
                if isinstance(limits, dict) and "exit_segment" in limits
                else 0.75
            )
            map_world = frozen_world(half_width)
        samples = [[row["t"], row["x"], row["y"]] for row in signals["base"].rows]
        map_artifact = path_map.build_path_map(
            samples,
            map_world,
            document,
            limits,
            steps,
            end=_trial_end(raw),
            wall_contacts=signals["body_contact"].rows,
        )
        if map_artifact is not None:
            svg_bytes = map_artifact.svg.encode("utf-8")
            inputs.append(
                {
                    "role": "evaluator-output",
                    "uri": map_artifact.filename,
                    "sha256": hashlib.sha256(svg_bytes).hexdigest(),
                }
            )
    written_document = media._document(ident, steps, inputs, started_at, completed_at, findings)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / result.THRESHOLDS_FILENAME).write_bytes(bound)
    if map_artifact is not None:
        (out_dir / map_artifact.filename).write_bytes(map_artifact.svg.encode("utf-8"))
    path = out_dir / f"{ident}.json"
    path.write_text(json.dumps(written_document, indent=2) + "\n", encoding="utf-8")
    return [path]
