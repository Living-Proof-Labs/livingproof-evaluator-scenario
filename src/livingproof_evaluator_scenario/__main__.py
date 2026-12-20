# SPDX-License-Identifier: Apache-2.0
"""Write one result file per trial of an evidence manifest, or stream a live trial.

A caller may supply the thresholds. With none, the limits are resolved from the
evidence manifest alone (``media.thresholds_from_manifest``), and a limit the manifest
cannot give refuses the run: nothing is defaulted. This module does not grade the run
and does not edit a bundle. It also writes thresholds.json in the output directory:
the canonical limits each result cites, whichever way they were found.

    python -m livingproof_evaluator_scenario evidence/manifest.json \\
        --out evaluator-results/livingproof-scenario
    python -m livingproof_evaluator_scenario evidence/manifest.json \\
        --thresholds thresholds.json --out evaluator-results/livingproof-scenario
    python -m livingproof_evaluator_scenario live \\
        --out evaluator-results/livingproof-scenario
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from livingproof_evaluator_scenario import live, verifier_run
from livingproof_evaluator_scenario.catalog import catalog_inputs
from livingproof_evaluator_scenario.compat import evidence_manifest_help
from livingproof_evaluator_scenario.errors import EvaluationError
from livingproof_evaluator_scenario.media import thresholds_from_manifest
from livingproof_evaluator_scenario.result import write_run


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] == "live":
        return live.main(raw_argv[1:])

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("manifest", type=Path, help=evidence_manifest_help())
    parser.add_argument(
        "--thresholds",
        type=Path,
        help=(
            "JSON object of time_limit, lateral_limit, half_width, and fall_height. "
            'Example: {"time_limit": 27.0, "lateral_limit": 0.49, '
            '"half_width": 0.75, "fall_height": 0.5}. '
            "Optional: when it is not given the limits are resolved from the evidence "
            "manifest, and the run is refused if it cannot give one. A file that is given "
            "is used as it is. The limits actually graded are written to thresholds.json "
            "in --out"
        ),
    )
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help=(
            "Directory for one JSON file per trial and for thresholds.json, "
            "the limits those results cite. Example: evaluator-results/livingproof-scenario"
        ),
    )
    parser.add_argument(
        "--specs-root",
        type=Path,
        help=(
            "A robot-capability-specs checkout (the directory that holds specs/). A scenario "
            "graded on its world, such as walk-corner, reads its parameters.json from it; "
            "when omitted, parameters are read from the installed livingproof-scenario-parameters "
            "package. The frozen straight-route scenario ignores it"
        ),
    )
    parser.add_argument(
        "--worlds-root",
        type=Path,
        help=(
            "A livingproof-worlds checkout (the directory that holds worlds/). A scenario "
            "graded on its world reads its world.json from it, and the file's sha256 must "
            "match the manifest's lock; when omitted, worlds are read from the installed "
            "livingproof-worlds package when available. The frozen straight-route scenario ignores it"
        ),
    )
    parser.add_argument("--started-at", help="UTC timestamp, default the current minute")
    parser.add_argument("--completed-at", help="UTC timestamp, default the current minute")
    args = parser.parse_args(raw_argv)
    started = args.started_at or _now()
    completed = args.completed_at or started
    try:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        world, parameters = catalog_inputs(manifest, args.specs_root, args.worlds_root)
        if verifier_run.is_recorded_run(manifest):
            # A trial livingproof-verifier recorded: graded with the limits it recorded, unless a
            # thresholds file is given.
            thresholds = None
            if args.thresholds is not None:
                thresholds = json.loads(args.thresholds.read_text(encoding="utf-8"))
            written = verifier_run.write_run(
                args.manifest,
                args.out,
                started_at=started,
                completed_at=completed,
                world=world,
                parameters=parameters,
                thresholds=thresholds,
            )
            for path in written:
                print(path)
            return 0
        if args.thresholds is not None:
            thresholds = json.loads(args.thresholds.read_text(encoding="utf-8"))
        else:
            thresholds, missing = thresholds_from_manifest(manifest, parameters)
            if missing:
                reasons = "; ".join(f"{name}: {why}" for name, why in sorted(missing.items()))
                raise EvaluationError(
                    f"ERROR: the evidence manifest cannot give every limit ({reasons}). "
                    "Pass --thresholds to grade with explicit limits."
                )
        written = write_run(
            args.manifest,
            thresholds,
            args.out,
            started_at=started,
            completed_at=completed,
            world=world,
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
