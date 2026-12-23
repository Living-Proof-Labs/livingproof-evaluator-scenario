# SPDX-License-Identifier: Apache-2.0
"""Grade one trial from its MCAP recording, read through its merged observation binding.

The binding (livingproof-observation-binding/1.0.0, ``kind: merged``) says which channel and
fields carry each observable: ``base`` (x, y), ``base_height`` (z) and ``body_contact``
(``{wall, start, end, depth}``, one message per contact event). This module names no topic and
no field path of its own; it reads what the binding names. An observable the binding does not
bind makes the steps that need it ``NOT_EVALUATED`` (``unbound_observable``). A bound observable
whose channel the recording never declares, or whose messages are malformed, leaves its steps
``INCONCLUSIVE``: "no contacts" is a declared channel with no messages, not a missing channel.

The result is the contract's scenario payload (``trial_id`` and one verdict per step). Limits are
the ones the caller passes in, resolved with ``livingproof_scenario_parameters`` as in
:mod:`livingproof_evaluator_scenario.checks`, and the fall rule is the absolute ``fall_height``
(the profile's ``fall_base_height``); the nominal base height is reference data only.

    python -m livingproof_evaluator_scenario.runner trial-01.mcap trial-01.binding.json \\
        --thresholds thresholds.json --world world.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

from mcap.reader import make_reader

from livingproof_evaluator_scenario import checks
from livingproof_evaluator_scenario.errors import EvaluationError
from livingproof_evaluator_scenario.step_metadata import limit_text, step_copy, step_details

FORMAT = "livingproof-observation-binding/1.0.0"
PASS, FAIL, INCONCLUSIVE, NOT_EVALUATED = "PASS", "FAIL", "INCONCLUSIVE", "NOT_EVALUATED"
# The observable vocabulary's terms and the value names a bound term must have (livingproof-evaluator
# v1.6.0, docs/observable-vocabulary.md).
FIELDS = {
    "base": ("x", "y"),
    "base_height": ("z",),
    "body_contact": ("wall", "start", "end", "depth"),
}
# The observable each parameter-file rule (``fail_when``) reads. The steps themselves, their ids
# and their order are the parameter file's ``checks``; this module names none of them.
RULE_OBSERVABLE = {
    "absent-or-greater-than-limit": "base",
    "greater-than-limit": "base",
    "not-empty": "body_contact",
    "less-than-limit": "base_height",
    "not-in-order": "base",
}


class BindingError(EvaluationError):
    """The binding is not one this runner can trust. Nothing is guessed in its place."""


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def read_binding(source) -> dict:
    """The merged binding as a dict, checked for what reading the recording relies on."""
    if isinstance(source, (str, Path)):
        try:
            binding = json.loads(Path(source).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise BindingError(f"ERROR: cannot read binding {source}: {exc}") from None
    else:
        binding = source
    if not isinstance(binding, dict):
        raise BindingError("ERROR: the binding must be a JSON object.")
    if binding.get("format") != FORMAT:
        raise BindingError(f"ERROR: binding format {binding.get('format')!r} is not {FORMAT}.")
    if binding.get("kind") != "merged":
        raise BindingError(
            f"ERROR: binding kind {binding.get('kind')!r} is not 'merged'. "
            "Read the per-trial merged binding, not a robot or producer binding."
        )
    observables = binding.get("observables")
    if not isinstance(observables, dict):
        raise BindingError("ERROR: binding observables must be an object.")
    if binding.get("bound_observables") != list(observables):
        raise BindingError(
            "ERROR: binding bound_observables must list exactly the observables, in order."
        )
    recording = binding.get("recording")
    if not isinstance(recording, dict) or not _text(recording.get("sha256")):
        raise BindingError("ERROR: binding recording has no sha256.")
    for name, entry in observables.items():
        if name not in FIELDS:
            raise BindingError(f"ERROR: observable {name!r} is not an observable vocabulary term.")
        if not isinstance(entry, dict):
            raise BindingError(f"ERROR: observable {name} entry must be an object.")
        if not _text(entry.get("topic")):
            raise BindingError(f"ERROR: observable {name} has no topic, so no channel carries it.")
        if entry.get("encoding") != "json":
            raise BindingError(
                f"ERROR: observable {name} encoding {entry.get('encoding')!r} is not supported; "
                "this runner reads json."
            )
        if entry.get("frame") != "world":
            raise BindingError(
                f"ERROR: observable {name} frame {entry.get('frame')!r} is not 'world'."
            )
        fields = entry.get("fields")
        if not isinstance(fields, dict):
            raise BindingError(f"ERROR: observable {name} has no fields.")
        for needed in FIELDS[name]:
            if not _text(fields.get(needed)):
                raise BindingError(f"ERROR: observable {name} is bound without its field {needed}.")
    unbound = binding.get("unbound")
    if not isinstance(unbound, list):
        raise BindingError("ERROR: binding unbound must be a list.")
    return binding


def _path(message: dict, dotted: str):
    node = message
    for key in dotted.split("."):
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


def _number(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


class _Signal:
    """What one bound observable read from the recording: rows, or why there are none to use."""

    def __init__(self, topic: str):
        self.topic = topic
        self.rows: list[dict] = []
        self.problem: str | None = None


def read_signals(mcap_path, binding: dict) -> dict[str, _Signal]:
    """For each bound observable, its messages as rows of ``{t, <value name>: value}``."""
    signals = {name: _Signal(entry["topic"]) for name, entry in binding["observables"].items()}
    with Path(mcap_path).open("rb") as stream:
        reader = make_reader(stream)
        summary = reader.get_summary()
        declared = {c.topic: c for c in (summary.channels.values() if summary else [])}
        for name, signal in signals.items():
            channel = declared.get(signal.topic)
            if channel is None:
                signal.problem = f"the recording declares no {signal.topic} channel"
            elif channel.message_encoding != binding["observables"][name]["encoding"]:
                signal.problem = f"{signal.topic} is not encoded as the binding says"
        wanted = sorted({s.topic for s in signals.values() if s.problem is None})
        if wanted:
            for _schema, channel, message in reader.iter_messages(topics=wanted):
                try:
                    body = json.loads(message.data)
                except ValueError:
                    body = None
                for name, signal in signals.items():
                    if signal.topic != channel.topic or signal.problem is not None:
                        continue
                    fields = binding["observables"][name]["fields"]
                    row = {"t": message.log_time / 1e9}
                    for value_name in FIELDS[name]:
                        row[value_name] = _path(body, fields[value_name]) if body else None
                    numeric = [v for k, v in row.items() if k != "wall"]
                    if not all(_number(v) for v in numeric) or (
                        name == "body_contact" and not _text(row["wall"])
                    ):
                        signal.problem = f"a {signal.topic} message lacks its {name} fields"
                        signal.rows = []
                    else:
                        signal.rows.append(row)
    return signals


def _sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _unusable(name: str, signal: _Signal | None, unbound: list):
    """The step result when the observable is unbound or its recording is unusable, else None."""
    if signal is None:
        reason = next((u.get("reason") for u in unbound if u.get("id") == name), None)
        why = f" ({reason})" if reason else ""
        return (
            NOT_EVALUATED,
            f"observable {name} is unbound in the binding{why}",
            "unbound_observable",
        )
    if signal.problem is not None:
        return INCONCLUSIVE, f"{name}: {signal.problem}", None
    if name != "body_contact" and not signal.rows:
        return INCONCLUSIVE, f"{name}: no messages on {signal.topic}", None
    return None


def _samples(signal: _Signal) -> list[list[float]]:
    return [[row["t"], row["x"], row["y"]] for row in signal.rows]


def covers_limit(recorded_until: float, interval: float, limit: float) -> bool:
    """Whether a recording that ends at ``recorded_until`` shows the whole time up to ``limit``.

    It does when it reaches the limit, or when its next observation, one ``interval`` later, would
    come after the limit: a crossing it has not seen would then be recorded after the limit too.
    A limit that falls between two observations is covered by the sample interval, not by a fixed
    tolerance. Only float rounding is tolerated, relative to the limit.
    """
    tolerance = 1e-9 * max(1.0, abs(limit))
    return recorded_until >= limit - tolerance or recorded_until + interval > limit + tolerance


def _exit(samples, limits, route, exit_place, recorded_until=None, interval=0.0):
    """The exit step. ``recorded_until`` is how long a recording runs, when that is not implied.

    A recording that stops before the time limit without crossing has not shown the base failing
    to cross within the limit, so that is inconclusive rather than a fail. ``interval`` is the
    recording's time between observations; see :func:`covers_limit`.
    """
    crossing = checks.first_crossing(samples, route, exit_place)
    limit = limits["time_limit"]
    if crossing is None:
        if recorded_until is not None and not covers_limit(recorded_until, interval, limit):
            return (
                INCONCLUSIVE,
                f"the recording ends at {recorded_until:.2f} s, before the {limit_text(limit)} s limit, "
                "without crossing the exit",
                None,
            )
        end_time = recorded_until if recorded_until is not None else limit
        return (
            FAIL,
            f"the base did not cross the exit within {limit_text(limit)} s",
            step_details(time=end_time),
        )
    margin = round(limit - crossing[0], 4)
    details = step_details(
        observed=crossing[0],
        threshold=limit,
        margin=margin,
        unit="s",
        time=crossing[0],
    )
    if crossing[0] > limit:
        return FAIL, f"exit at {crossing[0]:.2f} s > {limit_text(limit)} s", details
    spare = limit - crossing[0]
    return (
        PASS,
        f"exit at {crossing[0]:.2f} s <= {limit_text(limit)} s ({spare:.2f} s spare)",
        details,
    )


def _lateral(samples, limits, route):
    limit = limits["lateral_limit"]
    distances = [(checks.trace_distance(route, [s[1], s[2], 0.0]), s[0]) for s in samples]
    over = next(((d, t) for d, t in distances if d > limit), None)
    if over is not None:
        return (
            FAIL,
            f"lateral {over[0]:.2f} m > {limit_text(limit)} m at {over[1]:.2f} s",
            step_details(
                observed=over[0],
                threshold=limit,
                margin=round(limit - over[0], 6),
                unit="m",
                time=over[1],
            ),
        )
    far, when = max(distances)
    return (
        PASS,
        f"lateral {far:.2f} m <= {limit_text(limit)} m, largest at {when:.2f} s",
        step_details(
            observed=far,
            threshold=limit,
            margin=round(limit - far, 6),
            unit="m",
            time=when,
        ),
    )


def _wall(signal: _Signal):
    if not signal.rows:
        return (
            PASS,
            "no wall contact",
            step_details(observed=0, threshold=0, margin=0, unit="contacts"),
        )
    first = signal.rows[0]
    more = f" (and {len(signal.rows) - 1} more)" if len(signal.rows) > 1 else ""
    return (
        FAIL,
        f"wall contact with {first['wall']} at {first['start']:.2f} s, "
        f"depth {first['depth']:.2f} m{more}",
        step_details(
            observed=first["depth"],
            threshold=0.0,
            margin=round(-first["depth"], 6),
            unit="m",
            time=first["start"],
        ),
    )


def _in_order(check, signal, limits, route, exit_place, document, world):
    """``passes-through-places`` on the recorded base track, by the same check the trial path uses."""
    observation = {"trace": {"samples": _samples(signal)}}
    item = checks.fail_not_in_order(
        check, observation, limits, "recording", None, route, exit_place, document, world, None
    )
    verdict = {"PASS": PASS, "FAIL": FAIL}.get(item["status"], INCONCLUSIVE)
    details_raw = item.get("details") or {}
    event_time = details_raw.get("time")
    if (
        verdict == PASS
        and isinstance(details_raw.get("observed"), list)
        and details_raw["observed"]
    ):
        last_entered = details_raw["observed"][-1].get("time")
        if _number(last_entered):
            event_time = last_entered
    return verdict, item["rationale"], step_details(time=event_time)


def _fall(signal: _Signal, limits):
    limit = limits["fall_height"]
    low = min(signal.rows, key=lambda row: row["z"])
    details = step_details(
        observed=low["z"],
        threshold=limit,
        margin=round(low["z"] - limit, 6),
        unit="m",
        time=low["t"],
    )
    if low["z"] < limit:
        return (
            FAIL,
            f"base height {low['z']:.2f} m < {limit_text(limit)} m at {low['t']:.2f} s",
            details,
        )
    return (
        PASS,
        f"base height {low['z']:.2f} m >= {limit_text(limit)} m, lowest at {low['t']:.2f} s",
        details,
    )


MISSING_THRESHOLD = "missing_threshold"


def _mcap_observations(signals) -> list | None:
    """Per-tick observations rebuilt from an MCAP recording's bound base and base_height."""
    base = signals.get("base")
    height = signals.get("base_height")
    if base is None or height is None or base.problem or height.problem:
        return None
    if not base.rows or len(base.rows) != len(height.rows):
        return None
    out = []
    for b, h in zip(base.rows, height.rows, strict=True):
        if b["t"] != h["t"]:
            return None
        out.append(
            {
                "time_s": b["t"],
                "values": {"base_pose": {"position": [b["x"], b["y"], h["z"]]}},
            }
        )
    return out


_TERRAIN_MEASURES = frozenset(
    {"hazard-contacts", "threshold-crossing", "raised-landing", "region-dwell", "slope-hold"}
)


def _finite_number(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _terrain_copy_needed(check, title) -> bool:
    """Use the terrain titles unless the parameter file gives its own copy."""
    return not (
        isinstance(check.get("title"), str)
        and check["title"].strip()
        and isinstance(check.get("description"), str)
        and check["description"].strip()
    )


def _limits(document: dict, thresholds: dict, missing: dict | None) -> dict:
    """The limits the thresholds give. ``missing`` names limits the caller could not resolve."""
    if missing is None:
        return checks.limits_from_thresholds(document, thresholds)
    narrowed = {
        **document,
        "limits": {k: v for k, v in document["limits"].items() if k not in missing},
    }
    return checks.limits_from_thresholds(narrowed, thresholds)


def run_trial_with_signals(
    mcap_path, binding, thresholds, world, *, steps=None, parameters=None, missing=None
) -> tuple[dict, dict[str, _Signal], dict, dict]:
    """Grade one MCAP trial and return ``(payload, signals, document, limits)``."""
    binding = read_binding(binding)
    actual = _sha256(mcap_path)
    if actual != binding["recording"]["sha256"]:
        raise BindingError(
            f"ERROR: recording sha256 {actual[:12]} is not the binding's "
            f"{binding['recording']['sha256'][:12]}; the binding is for a different recording."
        )
    document = parameters if parameters is not None else checks.parameters_document()
    limits = _limits(document, thresholds, missing)
    route, exit_place = checks._route_from_world(world, document)
    signals = read_signals(mcap_path, binding)
    graded_steps = grade_signals(
        signals,
        binding["unbound"],
        limits,
        (route, exit_place),
        document,
        world,
        steps=steps,
        missing=missing,
    )
    return {"trial_id": binding["trial_id"], "steps": graded_steps}, signals, document, limits


def run_trial(
    mcap_path, binding, thresholds, world, *, steps=None, parameters=None, missing=None
) -> dict:
    """Verdicts for one trial: ``{"trial_id": ..., "steps": [{id, title, description, verdict, summary[, details][, reason]}]}``.

    ``binding`` is a merged binding (dict or file). Its recording sha256 must be that of
    ``mcap_path``. ``thresholds`` and ``world`` are as for :func:`checks.assess`.

    ``missing`` (limit name -> why) lists limits the caller could not resolve. A step that needs
    one is ``NOT_EVALUATED`` (``missing_threshold``); nothing stands in for it. Without
    ``missing`` every limit must be given, as before.
    """
    payload, _, _, _ = run_trial_with_signals(
        mcap_path,
        binding,
        thresholds,
        world,
        steps=steps,
        parameters=parameters,
        missing=missing,
    )
    return payload


def grade_signals(
    signals,
    unbound,
    limits,
    route_and_exit,
    document,
    world,
    *,
    steps=None,
    missing=None,
    recorded_until=None,
    interval=0.0,
    observations=None,
    recorded_parameters=None,
) -> list[dict]:
    """One verdict per step from the observables read for a trial, however they were read.

    ``signals`` maps an observable to its :class:`_Signal`; a missing one is unbound, with the
    reason ``unbound`` gives. ``limits`` are resolved, and ``missing`` names the ones that could not be.
    """
    from livingproof_evaluator_scenario import phases as phase_checks

    route, exit_place = route_and_exit
    by_name = {check["evaluator"]: check for check in document["checks"]}
    rules = {name: check["fail_when"] for name, check in by_name.items()}
    needs = {check["evaluator"]: check.get("limit") for check in document["checks"]}
    phase_state = None
    has_phase_checks = any(
        isinstance(c, dict) and c.get("measure") in phase_checks.PHASE_RULES
        for c in document["checks"]
    )
    if has_phase_checks:
        base_sig = signals.get("base")
        blocked_base = _unusable("base", base_sig, unbound)
        if blocked_base is None and base_sig is not None:
            phase_state = phase_checks.evaluate_phases(
                document, base_sig.rows, signals.get("base_orientation"), limits
            )
    results = []
    terrain_evidence = None
    for step in steps if steps is not None else list(rules):
        check = by_name.get(step)
        title, description = step_copy(check, step, document, limits)
        rule = rules.get(step)
        measure = check.get("measure") if isinstance(check, dict) else None
        if isinstance(check, dict) and check.get("measure") in _TERRAIN_MEASURES:
            # Imported only when a scenario lists such a check, so existing scenarios never need
            # the livingproof-world/0.4 geometry helpers.
            from livingproof_evaluator_scenario import terrain as terrain_checks

            if terrain_evidence is None:
                terrain_evidence = terrain_checks.Evidence(
                    observations if observations is not None else _mcap_observations(signals),
                    "the recording",
                )
                if observations is None and terrain_evidence.pose_problem is None:
                    # The bound contact channel (/wall_contacts) records wall contacts only, so
                    # contacts with obstacles, thresholds and coamings are not evidence here.
                    terrain_evidence.contact_problem = (
                        "the MCAP recording's contact channel records wall contacts only"
                    )
            terrain_limits = dict(limits) if isinstance(limits, dict) else {}
            if isinstance(recorded_parameters, dict):
                for key, value in recorded_parameters.items():
                    if key not in terrain_limits and _finite_number(value):
                        terrain_limits[key] = value
            verdict, summary, details, reason = terrain_checks.grade(
                check, terrain_evidence, terrain_limits, missing, world, document
            )
            if _terrain_copy_needed(check, title):
                title, description = terrain_checks.terrain_copy(check)
            item = {
                "id": step,
                "title": title,
                "description": description,
                "verdict": verdict,
                "summary": summary,
            }
            if details is not None:
                item["details"] = details
            if reason:
                item["reason"] = reason
            results.append(item)
            continue
        if measure in phase_checks.PHASE_RULES:
            if rule != phase_checks.PHASE_RULES[measure]:
                results.append(
                    {
                        "id": step,
                        "title": title,
                        "description": description,
                        "verdict": NOT_EVALUATED,
                        "summary": f"step {step!r} pairs measure {measure!r} with unsupported rule {rule!r}",
                        "reason": "unknown_step",
                    }
                )
                continue
            if missing and needs.get(step) in missing:
                limit_name = needs[step]
                results.append(
                    {
                        "id": step,
                        "title": title,
                        "description": description,
                        "verdict": NOT_EVALUATED,
                        "summary": f"the run manifest does not give {limit_name} ({missing[limit_name]}), "
                        "so the step was not evaluated",
                        "reason": MISSING_THRESHOLD,
                    }
                )
                continue
            blocked = _unusable("base", signals.get("base"), unbound)
            if blocked is not None:
                verdict, summary, reason = blocked
                details = None
            elif phase_state is None:
                verdict, summary, reason, details = (
                    INCONCLUSIVE,
                    "phase checks could not be evaluated",
                    None,
                    None,
                )
            else:
                verdict, summary, details, reason = phase_checks.grade_phase_check(
                    check,
                    phase_state,
                    limits,
                    recorded_until=recorded_until,
                    interval=interval,
                    covers_limit=covers_limit,
                )
            item: dict = {
                "id": step,
                "title": title,
                "description": description,
                "verdict": verdict,
                "summary": summary,
            }
            if details is not None:
                item["details"] = details
            if reason:
                item["reason"] = reason
            results.append(item)
            continue
        if rule not in RULE_OBSERVABLE:
            results.append(
                {
                    "id": step,
                    "title": title,
                    "description": description,
                    "verdict": NOT_EVALUATED,
                    "summary": f"step {step!r} is not one this evaluator knows",
                    "reason": "unknown_step",
                }
            )
            continue
        if missing and needs.get(step) in missing:
            limit_name = needs[step]
            results.append(
                {
                    "id": step,
                    "title": title,
                    "description": description,
                    "verdict": NOT_EVALUATED,
                    "summary": f"the run manifest does not give {limit_name} ({missing[limit_name]}), "
                    "so the step was not evaluated",
                    "reason": MISSING_THRESHOLD,
                }
            )
            continue
        name = RULE_OBSERVABLE[rule]
        signal = signals.get(name)
        blocked = _unusable(name, signal, unbound)
        if blocked is not None:
            verdict, summary, reason = blocked
            details = None
        else:
            reason = None
            if rule == "absent-or-greater-than-limit":
                verdict, summary, details = _exit(
                    _samples(signal), limits, route, exit_place, recorded_until, interval
                )
            elif rule == "greater-than-limit":
                verdict, summary, details = _lateral(_samples(signal), limits, route)
            elif rule == "not-empty":
                verdict, summary, details = _wall(signal)
            elif rule == "not-in-order":
                verdict, summary, details = _in_order(
                    by_name[step], signal, limits, route, exit_place, document, world
                )
            else:
                verdict, summary, details = _fall(signal, limits)
        item = {
            "id": step,
            "title": title,
            "description": description,
            "verdict": verdict,
            "summary": summary,
        }
        if details is not None:
            item["details"] = details
        if reason:
            item["reason"] = reason
        results.append(item)
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("mcap", type=Path, help="the trial recording, e.g. trial-01.mcap")
    parser.add_argument("binding", type=Path, help="its merged binding, e.g. trial-01.binding.json")
    parser.add_argument(
        "--thresholds",
        type=Path,
        required=True,
        help='JSON of time_limit, lateral_limit, half_width, fall_height. Example: {"time_limit": 27.0, '
        '"lateral_limit": 0.49, "half_width": 0.75, "fall_height": 0.5}',
    )
    parser.add_argument("--world", type=Path, required=True, help="the world.json of the trial")
    args = parser.parse_args(argv)
    try:
        payload = run_trial(
            args.mcap,
            args.binding,
            json.loads(args.thresholds.read_text(encoding="utf-8")),
            json.loads(args.world.read_text(encoding="utf-8")),
        )
    except EvaluationError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
