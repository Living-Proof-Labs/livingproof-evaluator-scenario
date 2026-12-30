# SPDX-License-Identifier: Apache-2.0
"""Live streaming evaluator speaking ``livingproof-evaluator-live/1`` over stdin/stdout NDJSON.

Reads ``begin``, zero or more ``step`` messages, and ``end`` from stdin (one JSON object per line),
writes ``status`` or ``settled`` JSON Lines replies to stdout, and writes the same
``livingproof-evaluator-result/1.1.0`` document, ``thresholds.json``, and ``path-map.svg``
(when available) that replay grading produces for the same observations.

Monotonic failure checks (fall height, wall contact, lateral deviation, and exit time limit
exceeded) settle ``FAIL`` on the first failing tick so a consumer with ``can_end_trial`` may stop
the trial early with ``verdict-settled``. Passing and inconclusive trials stay ``open`` until
``end``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TextIO

from livingproof_evaluator_scenario import checks, media, path_map, result, runner, verifier_run
from livingproof_evaluator_scenario.catalog import catalog_inputs
from livingproof_evaluator_scenario.compat import frozen_wall_names, frozen_world, straight_route
from livingproof_evaluator_scenario.errors import EvaluationError
from livingproof_evaluator_scenario.runner import FAIL, INCONCLUSIVE, PASS
from livingproof_evaluator_scenario.step_metadata import limit_text

LIVE_PROTOCOL = "livingproof-evaluator-live/1"
VALID_END_REASONS = frozenset({"time-limit", "mission-done", "left-world", "verdict-settled"})


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _finite_number(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _non_negative_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _validate_trial_name(name: Any) -> str:
    if not isinstance(name, str) or not name.strip():
        raise EvaluationError("ERROR: live begin trial.name must be a non-empty string.")
    if "/" in name or "\\" in name or name in (".", "..") or Path(name).name != name:
        raise EvaluationError(f"ERROR: live begin trial.name {name!r} is not a safe file stem.")
    return name


def _parse_json_line(raw_line: str) -> dict[str, Any]:
    try:
        msg = json.loads(raw_line)
    except json.JSONDecodeError as exc:
        raise EvaluationError(f"ERROR: malformed NDJSON message on stdin: {exc}.") from None
    if not isinstance(msg, dict):
        raise EvaluationError(
            f"ERROR: NDJSON message must be a JSON object, got {type(msg).__name__}."
        )
    return msg


def _validate_begin(msg: dict[str, Any]) -> dict[str, Any]:
    if msg.get("type") != "begin":
        raise EvaluationError(
            f"ERROR: expected first live message 'begin', got {msg.get('type')!r}."
        )
    protocol = msg.get("protocol")
    if protocol != LIVE_PROTOCOL:
        raise EvaluationError(
            f"ERROR: unsupported live protocol {protocol!r}; expected {LIVE_PROTOCOL!r}."
        )
    trial = msg.get("trial")
    if not isinstance(trial, dict):
        raise EvaluationError("ERROR: live begin message requires a 'trial' object.")
    _validate_trial_name(trial.get("name"))
    duration_s = trial.get("duration_s")
    if not _finite_number(duration_s) or duration_s < 0:
        raise EvaluationError("ERROR: live begin trial.duration_s must be a number >= 0.")
    control_dt_s = trial.get("control_dt_s")
    if not _finite_number(control_dt_s) or control_dt_s <= 0:
        raise EvaluationError("ERROR: live begin trial.control_dt_s must be a number > 0.")
    planned_steps = trial.get("planned_steps")
    if not _non_negative_int(planned_steps):
        raise EvaluationError("ERROR: live begin trial.planned_steps must be an integer >= 0.")
    return msg


def _validate_step(msg: dict[str, Any], last_tick: int) -> tuple[int, float, dict[str, Any]]:
    tick = msg.get("tick")
    if not _positive_int(tick):
        raise EvaluationError(f"ERROR: live step 'tick' must be a positive integer, got {tick!r}.")
    if tick <= last_tick:
        raise EvaluationError(
            f"ERROR: live step 'tick' must strictly increase (got {tick} after {last_tick})."
        )
    time_s = msg.get("time_s")
    if not _finite_number(time_s):
        raise EvaluationError(f"ERROR: live step 'time_s' must be a finite number, got {time_s!r}.")
    values = msg.get("values")
    if not isinstance(values, dict):
        raise EvaluationError("ERROR: live step 'values' must be a JSON object.")
    return tick, float(time_s), values


def _validate_end(msg: dict[str, Any]) -> tuple[str, int]:
    reason = msg.get("reason")
    if reason not in VALID_END_REASONS:
        raise EvaluationError(
            f"ERROR: live end 'reason' must be one of {sorted(VALID_END_REASONS)}, got {reason!r}."
        )
    tick = msg.get("tick")
    if not _non_negative_int(tick):
        raise EvaluationError(
            f"ERROR: live end 'tick' must be a non-negative integer, got {tick!r}."
        )
    return reason, tick


def _synthetic_manifest(begin: dict[str, Any]) -> dict[str, Any]:
    """Build the manifest shape ``catalog_inputs`` and ``verifier_run`` read from ``begin``."""
    trial_name = begin["trial"]["name"]
    manifest: dict[str, Any] = {
        "format": "livingproof-run-manifest/0.1",
        "trial": {"name": trial_name, "outcome": "PASS"},
    }
    raw_scenario = begin.get("scenario")
    raw_world = begin.get("world")
    if isinstance(raw_scenario, dict):
        scenario_ref = raw_scenario.get("scenario")
        if isinstance(scenario_ref, str) and scenario_ref:
            manifest["scenario"] = scenario_ref
        if isinstance(raw_scenario.get("parameters"), dict):
            manifest["parameters"] = dict(raw_scenario["parameters"])
        if isinstance(raw_scenario.get("world"), dict):
            manifest["world"] = dict(raw_scenario["world"])
        elif isinstance(raw_world, dict):
            manifest["world"] = dict(raw_world)
    else:
        if isinstance(raw_scenario, str) and raw_scenario:
            manifest["scenario"] = raw_scenario
        if isinstance(raw_world, dict):
            manifest["world"] = dict(raw_world)
    return manifest


def _resolve_thresholds(
    begin: dict[str, Any], cli_thresholds: dict[str, Any] | None
) -> dict[str, Any] | None:
    if cli_thresholds is not None:
        return cli_thresholds
    raw = begin.get("thresholds")
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        path = Path(raw)
        if not path.is_file():
            raise EvaluationError(f"ERROR: thresholds file {raw!r} does not exist.")
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise EvaluationError(
                f"ERROR: thresholds file {raw!r} is not valid JSON: {exc}."
            ) from None
        if not isinstance(parsed, dict):
            raise EvaluationError(f"ERROR: thresholds file {raw!r} must contain a JSON object.")
        return parsed
    return None


def _fold_verdict(steps: list[dict[str, Any]]) -> str:
    verdicts = [step.get("verdict") for step in steps]
    if FAIL in verdicts:
        return FAIL
    if INCONCLUSIVE in verdicts:
        return INCONCLUSIVE
    if PASS in verdicts:
        return PASS
    return INCONCLUSIVE


def _wire_to_trial_end(reason: str) -> str:
    if reason == "time-limit":
        return "time_limit"
    return reason


@dataclass
class _Settled:
    tick: int
    verdict: str
    check: str
    detail: str

    def to_message(self) -> dict[str, Any]:
        return {
            "type": "settled",
            "tick": self.tick,
            "verdict": self.verdict,
            "check": self.check,
            "detail": self.detail,
        }


class LiveScenarioEvaluator:
    """Stateful streaming evaluator for one closed-loop trial.

    Evaluates strictly monotonic failure checks on each tick (fall height, wall contact, lateral
    deviation, exit time limit exceeded) so settled ``FAIL`` verdicts are reported immediately, then
    grades the complete observation sequence at ``end`` through ``verifier_run._grade_with_context``
    for exact live-vs-replay parity.
    """

    def __init__(
        self,
        begin: dict[str, Any],
        *,
        specs_root: Path | None = None,
        worlds_root: Path | None = None,
        thresholds: dict[str, Any] | None = None,
    ) -> None:
        self.begin = _validate_begin(begin)
        self.manifest = _synthetic_manifest(self.begin)
        self.trial = self.manifest["trial"]
        self.world, self.parameters = catalog_inputs(
            self.manifest,
            specs_root,
            worlds_root,
            recorded=self.begin.get("recorded_inputs"),
        )
        self.document = (
            self.parameters if self.parameters is not None else checks.parameters_document()
        )
        self.explicit_thresholds = _resolve_thresholds(self.begin, thresholds)
        self.observations: list[dict[str, Any]] = []
        self.last_tick = 0
        self.settled: _Settled | None = None

        self._early_settle_enabled = False
        self._limits: dict[str, float] = {}
        self._missing: dict[str, str] = {}
        self._route: Any = None
        self._exit_place: Any = None
        self._walls: tuple[str, ...] | None = None
        self._position_broken = False
        self._contacts_broken = False
        self._prev_sample: list[float] | None = None
        self._crossed = False

        self._init_streaming_checks()

    def _init_streaming_checks(self) -> None:
        parameters = self.manifest.get("parameters")
        fits = verifier_run._fits_width(parameters)
        if fits is False:
            return
        if self.world is None and frozen_wall_names(self.manifest.get("world")) is None:
            return
        if self.explicit_thresholds is None:
            resolved, missing = verifier_run.thresholds_from_parameters(parameters, self.document)
        else:
            resolved, missing = self.explicit_thresholds, {}
        self._missing = missing
        self._limits = runner._limits(self.document, resolved, missing or None)
        if self.world is None:
            if "exit_segment" not in self._limits:
                raise EvaluationError(
                    "ERROR: the recorded parameters give no exit_segment, which the straight route "
                    'needs. Example: {"exit_segment": 0.75}.'
                )
            self._route, self._exit_place = straight_route(self._limits["exit_segment"])
        else:
            self._route, self._exit_place = checks._route_from_world(self.world, self.document)
        self._walls = verifier_run.wall_names(self.world, self.manifest.get("world"))
        self._early_settle_enabled = True

    def step(self, tick: int, time_s: float, values: dict[str, Any]) -> dict[str, Any] | None:
        """Process one control tick and return the wire reply (or ``None`` if already settled)."""
        obs = {"step": tick, "time_s": time_s, "values": values}
        self.observations.append(obs)
        self.last_tick = tick

        if self.settled is not None:
            return None

        if not self._early_settle_enabled:
            return {"type": "status", "tick": tick, "state": "open"}

        found_pos = verifier_run._position(obs)
        if found_pos is None:
            self._position_broken = True
        touched: dict[str, float] | None = None
        if self._walls is not None:
            touched = verifier_run._touches(obs, self._walls)
            if touched is None:
                self._contacts_broken = True

        sample: list[float] | None = None
        pos_xyz: tuple[float, float, float] | None = None
        if not self._position_broken and found_pos is not None:
            t, (x, y, z) = found_pos
            pos_xyz = (x, y, z)
            sample = [t, x, y]

        for check in self.document["checks"]:
            step_id = check["evaluator"]
            rule = check.get("fail_when")
            limit_name = check.get("limit")
            if limit_name and limit_name in self._missing:
                continue

            if rule == "less-than-limit" and pos_xyz is not None:
                limit = self._limits["fall_height"]
                z = pos_xyz[2]
                if z < limit:
                    self.settled = _Settled(
                        tick=tick,
                        verdict=FAIL,
                        check=step_id,
                        detail=f"base height {z:.2f} m < {limit_text(limit)} m at {time_s:.2f} s",
                    )
                    break

            elif rule == "not-empty" and self._walls is not None and not self._contacts_broken:
                if touched:
                    wall = sorted(touched)[0]
                    depth = touched[wall]
                    self.settled = _Settled(
                        tick=tick,
                        verdict=FAIL,
                        check=step_id,
                        detail=f"wall contact with {wall} at {time_s:.2f} s, depth {depth:.2f} m",
                    )
                    break

            elif rule == "greater-than-limit" and pos_xyz is not None:
                limit = self._limits["lateral_limit"]
                dist = checks.trace_distance(self._route, [pos_xyz[0], pos_xyz[1], 0.0])
                if dist > limit:
                    self.settled = _Settled(
                        tick=tick,
                        verdict=FAIL,
                        check=step_id,
                        detail=f"lateral {dist:.2f} m > {limit_text(limit)} m at {time_s:.2f} s",
                    )
                    break

            elif rule == "absent-or-greater-than-limit" and sample is not None:
                limit = self._limits["time_limit"]
                if not self._crossed:
                    if self._prev_sample is not None and checks.trace_crosses(
                        checks._point(self._prev_sample),
                        checks._point(sample),
                        self._route,
                        self._exit_place,
                    ):
                        self._crossed = True
                        if sample[0] > limit:
                            self.settled = _Settled(
                                tick=tick,
                                verdict=FAIL,
                                check=step_id,
                                detail=f"exit at {sample[0]:.2f} s > {limit_text(limit)} s",
                            )
                            break
                    else:
                        tolerance = 1e-9 * max(1.0, abs(limit))
                        if sample[0] > limit + tolerance:
                            self.settled = _Settled(
                                tick=tick,
                                verdict=FAIL,
                                check=step_id,
                                detail=(
                                    f"the base did not cross the exit within {limit_text(limit)} s"
                                ),
                            )
                            break

        if sample is not None:
            self._prev_sample = sample

        if self.settled is not None:
            return self.settled.to_message()
        return {"type": "status", "tick": tick, "state": "open"}

    def finish(
        self,
        out_dir: Path,
        *,
        end_reason: str,
        started_at: str,
        completed_at: str,
    ) -> tuple[Path, dict[str, Any] | None]:
        """Grade all received observations, write the result files, and return an optional final reply."""
        steps, findings, limits, signals = verifier_run._grade_with_context(
            self.manifest,
            self.trial,
            self.observations,
            self.explicit_thresholds,
            self.world,
            self.document,
        )
        if self.explicit_thresholds is None:
            graded, missing = verifier_run.thresholds_from_parameters(
                self.manifest.get("parameters"), self.document
            )
        else:
            graded, missing = self.explicit_thresholds, {}

        bound = media._thresholds_bytes(graded, missing, self.parameters)
        ident = self.trial["name"]
        inputs: list[dict[str, Any]] = [
            {
                "role": result.THRESHOLDS_ROLE,
                "uri": result.THRESHOLDS_FILENAME,
                "sha256": hashlib.sha256(bound).hexdigest(),
            }
        ]
        map_artifact = None
        if signals is not None and signals["base"].rows:
            map_world = self.world
            if map_world is None and frozen_wall_names(self.manifest.get("world")) is not None:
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
                self.document,
                limits,
                steps,
                end=_wire_to_trial_end(end_reason),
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
        out_path = Path(out_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        (out_path / result.THRESHOLDS_FILENAME).write_bytes(bound)
        if map_artifact is not None:
            (out_path / map_artifact.filename).write_bytes(map_artifact.svg.encode("utf-8"))
        result_path = out_path / f"{ident}.json"
        result_path.write_text(json.dumps(written_document, indent=2) + "\n", encoding="utf-8")

        final_reply: dict[str, Any] | None = None
        if self.settled is None and _fold_verdict(steps) == FAIL and self.last_tick >= 1:
            first_fail = next(step for step in steps if step.get("verdict") == FAIL)
            self.settled = _Settled(
                tick=self.last_tick,
                verdict=FAIL,
                check=str(first_fail["id"]),
                detail=str(first_fail.get("summary", "")),
            )
            final_reply = self.settled.to_message()
        return result_path, final_reply


def _write_reply(stream: TextIO, message: dict[str, Any]) -> None:
    stream.write(json.dumps(message, separators=(",", ":"), allow_nan=False) + "\n")
    stream.flush()


def run_live_stream(
    stdin: TextIO,
    stdout: TextIO,
    out_dir: Path,
    *,
    specs_root: Path | None = None,
    worlds_root: Path | None = None,
    thresholds: dict[str, Any] | None = None,
    started_at: str | None = None,
    completed_at: str | None = None,
) -> Path:
    """Run one complete ``livingproof-evaluator-live/1`` session from ``stdin`` to ``stdout``."""
    started = started_at or _now()
    evaluator: LiveScenarioEvaluator | None = None
    end_reason: str | None = None

    for raw_line in stdin:
        stripped = raw_line.strip()
        if not stripped:
            continue
        msg = _parse_json_line(stripped)
        if evaluator is None:
            evaluator = LiveScenarioEvaluator(
                msg,
                specs_root=specs_root,
                worlds_root=worlds_root,
                thresholds=thresholds,
            )
            continue

        msg_type = msg.get("type")
        if msg_type == "step":
            tick, time_s, values = _validate_step(msg, evaluator.last_tick)
            reply = evaluator.step(tick, time_s, values)
            if reply is not None:
                _write_reply(stdout, reply)
        elif msg_type == "end":
            end_reason, _ = _validate_end(msg)
            break
        else:
            raise EvaluationError(
                f"ERROR: unexpected live message type {msg_type!r} after 'begin'."
            )

    if evaluator is None:
        raise EvaluationError("ERROR: live stream ended before 'begin' was received.")
    if end_reason is None:
        raise EvaluationError("ERROR: live stream ended before 'end' was received.")

    completed = completed_at or _now()
    result_path, final_reply = evaluator.finish(
        out_dir,
        end_reason=end_reason,
        started_at=started,
        completed_at=completed,
    )
    if final_reply is not None:
        _write_reply(stdout, final_reply)
    return result_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m livingproof_evaluator_scenario live",
        description="Run the scenario evaluator in livingproof-evaluator-live/1 NDJSON streaming mode.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Directory for the trial result JSON, thresholds.json, and path-map.svg.",
    )
    parser.add_argument(
        "--thresholds",
        type=Path,
        help="Optional JSON file overriding the scenario limits from the begin message.",
    )
    parser.add_argument(
        "--specs-root",
        type=Path,
        help="Deprecated and ignored; live grading reads the recorded copies the begin message names.",
    )
    parser.add_argument(
        "--worlds-root",
        type=Path,
        help="Deprecated and ignored; live grading reads the recorded copies the begin message names.",
    )
    parser.add_argument("--started-at", help="UTC timestamp, default the current time")
    parser.add_argument("--completed-at", help="UTC timestamp, default the completion time")
    args = parser.parse_args(argv)
    try:
        thresholds = None
        if args.thresholds is not None:
            thresholds = json.loads(args.thresholds.read_text(encoding="utf-8"))
        run_live_stream(
            sys.stdin,
            sys.stdout,
            args.out,
            specs_root=args.specs_root,
            worlds_root=args.worlds_root,
            thresholds=thresholds,
            started_at=args.started_at,
            completed_at=args.completed_at,
        )
    except EvaluationError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
