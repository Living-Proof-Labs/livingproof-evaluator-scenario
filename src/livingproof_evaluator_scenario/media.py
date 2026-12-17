# SPDX-License-Identifier: Apache-2.0
"""Grade a verification run's media: each trial's MCAP, read through its merged binding.

This is the pipeline entry for the runner. It takes the run's evidence ``manifest.json`` and the
``media`` artifact (``media.json`` 2.1.0, ``mcap/`` with the recordings and their bindings) and
writes one ``livingproof-evaluator-result/1.1.0`` document per trial, plus ``media/thresholds.json``.

Limits come from the run manifest alone: the inputs it records (world, robot and configuration
profile, ``plan.command_speed``) resolved through the scenario parameter file's formulas. A
limit the manifest cannot give is *missing*, and the steps that need it are ``NOT_EVALUATED``
(``missing_threshold``). Neither the parameter file's own values nor any verifier supplies it.

Each result names the evaluator: ``evaluator.id`` and ``evaluator.version``, and an input of role
``evaluator`` whose ``uri`` is the identity the caller states (a commit or an image digest) and
whose ``sha256`` is the digest of this package's own source, so the two can be checked together.

    python -m livingproof_evaluator_scenario.media manifest.json media out \\
        --specs-root SPECS --worlds-root WORLDS --identity git+https://github.com/ORG/REPO@COMMIT
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

from livingproof_scenario_parameters.parameters import (
    _get_path,
    evaluate,
    resolve_input,
    round_half_even_binary,
)

from livingproof_evaluator_scenario import path_map, result, runner
from livingproof_evaluator_scenario.catalog import catalog_inputs
from livingproof_evaluator_scenario.checks import limits_alias, parameters_document
from livingproof_evaluator_scenario.errors import EvaluationError

MEDIA_FORMAT = re.compile(r"livingproof-[a-z0-9-]+-media/[0-9]+\.[0-9]+\.[0-9]+")
EVALUATOR_ROLE = "evaluator"
# Under its own directory so it sits beside, not over, the thresholds.json that write_run writes
# into the same results directory (the collector refuses two different files at one path).
THRESHOLDS_URI = "media/" + result.THRESHOLDS_FILENAME


def source_digest() -> str:
    """sha256 over this package's source and view files (path and bytes, sorted)."""
    root = Path(__file__).resolve().parent
    digest = hashlib.sha256()
    for path in sorted(
        p
        for p in root.rglob("*")
        if p.suffix in (".py", ".json", ".html", ".css", ".js") and p.is_file()
    ):
        digest.update(
            path.relative_to(root).as_posix().encode() + b"\0" + path.read_bytes() + b"\0"
        )
    return digest.hexdigest()


def thresholds_from_manifest(manifest: dict, parameters: dict | None = None) -> tuple[dict, dict]:
    """``(thresholds, missing)`` read from the run manifest only.

    ``thresholds`` is keyed as the evaluator reads it (``half_width`` for ``exit_segment``).
    ``missing`` maps each limit the manifest cannot give to why.
    """
    document = json.loads(json.dumps(parameters_document() if parameters is None else parameters))
    world = manifest.get("world") if isinstance(manifest.get("world"), dict) else {}
    robot = manifest.get("robot") if isinstance(manifest.get("robot"), dict) else {}
    configuration = manifest.get("configuration")
    configuration = configuration if isinstance(configuration, dict) else {}
    plan = manifest.get("plan") if isinstance(manifest.get("plan"), dict) else {}
    sources = {
        "world": {"dimensions": {"clear_width": world.get("clear_width")}},
        "robot-profile": robot.get("profile"),
        "configuration-profile": configuration.get("profile"),
    }
    speed = plan.get("command_speed")
    document["parameters"]["command_speed"] = {"value": speed, "unit": "m/s"}
    inputs, why = {}, {}
    for name, spec in document["inputs"].items():
        if spec.get("rule") == "route-length-from-start-to-exit":
            raw = world.get("route_length")
        else:
            raw = (
                _get_path(sources[spec["source"]], spec["path"])
                if sources[spec["source"]]
                else None
            )
        try:
            inputs[name] = resolve_input(name, spec, raw)
        except Exception as exc:  # the library's own message says what is missing
            why[name] = str(exc)
    limits, missing = {}, {}
    for name, limit in document["limits"].items():
        try:
            value = evaluate(limit["expression"], document, inputs)
            if limit.get("round"):
                value = round_half_even_binary(value, limit["round"]["decimals"])
            limits[name] = value
        except Exception as exc:
            missing[name] = why.get(_first_input(limit["expression"]), str(exc))
    thresholds = {(limits_alias(k) or k): v for k, v in limits.items()}
    return thresholds, missing


def _first_input(expression) -> str | None:
    if isinstance(expression, dict):
        if "input" in expression:
            return expression["input"]
        for value in expression.values():
            found = _first_input(value)
            if found:
                return found
    if isinstance(expression, list):
        for value in expression:
            found = _first_input(value)
            if found:
                return found
    return None


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _listed(media_dir: Path, entry, what: str, index) -> Path:
    if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
        raise EvaluationError(f"ERROR: media.json trial {index} lists no {what} file (no {what}).")
    path = (media_dir / entry["path"]).resolve()
    if media_dir.resolve() not in path.parents or not path.is_file():
        raise EvaluationError(
            f"ERROR: trial {index} {what} {entry['path']!r} is not under the media directory."
        )
    if _sha256(path) != entry.get("sha256"):
        raise EvaluationError(
            f"ERROR: trial {index} {what} sha256 is not the one media.json lists for {entry['path']}."
        )
    return path


def _thresholds_bytes(thresholds: dict, missing: dict, parameters: dict | None = None) -> bytes:
    if not missing:
        return result.thresholds_bytes(thresholds, parameters)
    document = result.thresholds_document(
        {**thresholds, **{limits_alias(k) or k: 0 for k in missing}}, parameters
    )
    document["limits"] = {k: v for k, v in document["limits"].items() if k not in missing}
    document["missing"] = dict(sorted(missing.items()))
    return result.canonical_json(document)


def _configuration_name(manifest: dict) -> str:
    configuration = manifest.get("configuration")
    name = configuration.get("name") if isinstance(configuration, dict) else None
    if not isinstance(name, str) or not name.strip():
        raise EvaluationError("ERROR: the run manifest has no configuration.name (no name).")
    return name


def _check_trials(trials: list, manifest: dict) -> None:
    """Refuse a media.json that disagrees with the plan; nothing is graded or overwritten."""
    plan = manifest.get("plan")
    trial_plan = plan.get("trials") if isinstance(plan, dict) else None
    count = trial_plan.get("count") if isinstance(trial_plan, dict) else None
    if not isinstance(count, int) or isinstance(count, bool) or count < 1:
        raise EvaluationError("ERROR: the run manifest has no plan.trials.count (no trial count).")
    if not trials:
        raise EvaluationError(f"ERROR: media.json lists no trials; the manifest plans {count}.")
    seen: set[int] = set()
    for position, trial in enumerate(trials, start=1):
        if not isinstance(trial, dict):
            raise EvaluationError(f"ERROR: media.json trial entry {position} is not an object.")
        if "index" not in trial:
            raise EvaluationError(f"ERROR: media.json trial entry {position} has no index.")
        number = trial["index"]
        if not isinstance(number, int) or isinstance(number, bool):
            raise EvaluationError(
                f"ERROR: media.json trial entry {position}: index {number!r} is not an integer."
            )
        if not 1 <= number <= count:
            raise EvaluationError(
                f"ERROR: media.json trial {number} is outside the plan (1 to {count})."
            )
        if number in seen:
            raise EvaluationError(f"ERROR: media.json trial {number} is listed twice.")
        seen.add(number)
    if len(trials) != count:
        raise EvaluationError(
            f"ERROR: media.json lists {len(trials)} {'trial' if len(trials) == 1 else 'trials'} "
            f"but the manifest plans {count}."
        )


def write_media_run(
    manifest_path,
    media_dir,
    out_dir,
    *,
    started_at: str,
    completed_at: str,
    world: dict,
    identity: str,
    parameters: dict | None = None,
) -> list[Path]:
    """One result file per trial, and ``thresholds.json``. Nothing is written if any trial fails."""
    if not isinstance(identity, str) or not identity.strip():
        raise EvaluationError("ERROR: an evaluator identity (commit or image digest) is required.")
    manifest_path, media_dir = Path(manifest_path), Path(media_dir)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    index = json.loads((media_dir / "media.json").read_text(encoding="utf-8"))
    fmt = index.get("format", "")
    trials = index.get("trials")
    if not (isinstance(fmt, str) and MEDIA_FORMAT.fullmatch(fmt)):
        raise EvaluationError(f"ERROR: media.json format {fmt!r} is not a media index.")
    if not isinstance(trials, list):
        raise EvaluationError(
            f"ERROR: media.json trials must be a list, not {type(trials).__name__}."
        )
    thresholds, missing = thresholds_from_manifest(manifest, parameters)
    bound = _thresholds_bytes(thresholds, missing, parameters)
    threshold_ref = {
        "role": result.THRESHOLDS_ROLE,
        "uri": THRESHOLDS_URI,
        "sha256": hashlib.sha256(bound).hexdigest(),
    }
    configuration = _configuration_name(manifest)
    _check_trials(trials, manifest)
    manifest_ref = {"role": "manifest", "uri": manifest_path.name, "sha256": _sha256(manifest_path)}
    evaluator_ref = {"role": EVALUATOR_ROLE, "uri": identity.strip(), "sha256": source_digest()}
    documents = []
    extra_files: list[tuple[str, bytes]] = []
    ordered = sorted(trials, key=lambda item: item["index"])
    single_trial = len(ordered) == 1
    for trial in ordered:
        number = trial["index"]
        if "binding" not in trial:
            raise EvaluationError(
                f"ERROR: media.json trial {number} has no binding file ({fmt}); "
                "the recording cannot be read without its binding."
            )
        mcap = _listed(media_dir, trial.get("mcap"), "mcap", number)
        binding = _listed(media_dir, trial.get("binding"), "binding", number)
        ident = result.trial_id(configuration, number)
        payload, signals, param_doc, resolved_limits = runner.run_trial_with_signals(
            mcap, binding, thresholds, world, parameters=parameters, missing=missing or None
        )
        steps = payload["steps"]
        inputs = [
            {
                "role": "recording",
                "uri": trial["mcap"]["path"],
                "sha256": _sha256(mcap),
            },
            {
                "role": "binding",
                "uri": trial["binding"]["path"],
                "sha256": _sha256(binding),
            },
            manifest_ref,
            threshold_ref,
            evaluator_ref,
        ]
        base_sig = signals.get("base")
        samples = (
            runner._samples(base_sig)
            if base_sig is not None and base_sig.problem is None and base_sig.rows
            else []
        )
        contact_sig = signals.get("body_contact")
        wall_contacts = (
            contact_sig.rows if contact_sig is not None and contact_sig.problem is None else []
        )
        map_filename = (
            path_map.PATH_MAP_FILENAME if single_trial else f"{ident}-{path_map.PATH_MAP_FILENAME}"
        )
        map_artifact = path_map.build_path_map(
            samples,
            world,
            param_doc,
            resolved_limits,
            steps,
            wall_contacts=wall_contacts,
            filename=map_filename,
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
            extra_files.append((map_artifact.filename, svg_bytes))
        documents.append(
            (
                f"{ident}.json",
                _document(
                    ident,
                    steps,
                    inputs,
                    started_at,
                    completed_at,
                ),
            )
        )
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / THRESHOLDS_URI).parent.mkdir(parents=True, exist_ok=True)
    (out_dir / THRESHOLDS_URI).write_bytes(bound)
    for name, raw_bytes in extra_files:
        (out_dir / name).write_bytes(raw_bytes)
    written = []
    for name, document in documents:
        path = out_dir / name
        path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
        written.append(path)
    return written


def _document(
    ident: str,
    steps: list[dict],
    inputs: list[dict],
    started: str,
    completed: str,
    findings: list[dict] | None = None,
) -> dict:
    result._timestamp(started, "started_at")
    result._timestamp(completed, "completed_at")
    version = result.package_version()
    resolved_findings = (
        result.step_findings(steps, trial_id=ident) if findings is None else list(findings)
    )
    return {
        "format": "livingproof-evaluator-result/1.1.0",
        "evaluator": {
            "id": result.EVALUATOR_ID,
            "version": version,
            "kind": "scenario",
            "execution": "deterministic",
            "display_name": result.DISPLAY_NAME,
            "publisher": result.PUBLISHER,
            "icon": result.ICON,
        },
        "inputs": inputs,
        "timestamps": {"started_at": started, "completed_at": completed},
        "scenario": {"trial_id": ident, "steps": steps},
        "descriptor": {
            "title": result.DISPLAY_NAME,
            "short_title": result.SHORT_TITLE,
            "icon": result.ICON,
            "icon_accessible_name": result.DISPLAY_NAME,
            "purpose": result.PURPOSE,
            "version": version,
            "tier": result.TIER,
            "findings": resolved_findings,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("manifest", type=Path)
    parser.add_argument("media", type=Path, help="the media directory (media.json and mcap/)")
    parser.add_argument("out", type=Path)
    parser.add_argument(
        "--world",
        type=Path,
        help="a world.json file. Use it, or --specs-root with --worlds-root, not both",
    )
    parser.add_argument(
        "--specs-root",
        type=Path,
        help=(
            "A robot-capability-specs checkout (the directory that holds specs/). The scenario's "
            "parameters.json is read from it for the scenario the manifest's lock names; when "
            "omitted, parameters are read from the installed livingproof-scenario-parameters "
            "package"
        ),
    )
    parser.add_argument(
        "--worlds-root",
        type=Path,
        help=(
            "A livingproof-worlds checkout (the directory that holds worlds/). The world the "
            "manifest's lock names is read from it, and its sha256 must match the lock's; when "
            "omitted, worlds are read from the installed livingproof-worlds package when available"
        ),
    )
    parser.add_argument("--identity", required=True, help="the evaluator's commit or image digest")
    parser.add_argument("--started-at", default=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
    args = parser.parse_args(argv)
    rooted = args.specs_root is not None or args.worlds_root is not None
    if args.world is not None and rooted:
        parser.error("--world cannot be combined with --specs-root or --worlds-root")
    try:
        parameters = None
        if args.world is not None:
            world = json.loads(args.world.read_text(encoding="utf-8"))
        else:
            manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
            world, parameters = catalog_inputs(manifest, args.specs_root, args.worlds_root)
            if world is None:
                raise EvaluationError(
                    "ERROR: the scenario has no world document, so a recording has no route."
                )
        written = write_media_run(
            args.manifest,
            args.media,
            args.out,
            started_at=args.started_at,
            completed_at=args.started_at,
            world=world,
            identity=args.identity,
            parameters=parameters,
        )
    except EvaluationError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    for path in written:
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
