# SPDX-License-Identifier: Apache-2.0
"""Write one result file per trial of an evidence manifest.

The caller supplies the thresholds. This module does not grade the run and
does not edit a bundle. It also writes thresholds.json in the output directory:
the canonical limits each result cites.

    python -m livingproof_evaluator_scenario evidence/manifest.json \\
        --thresholds thresholds.json --out evaluator-results/livingproof-scenario
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from livingproof_evaluator_scenario.catalog import catalog_inputs
from livingproof_evaluator_scenario.compat import evidence_manifest_help
from livingproof_evaluator_scenario.errors import EvaluationError
from livingproof_evaluator_scenario.result import write_run


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("manifest", type=Path, help=evidence_manifest_help())
    parser.add_argument(
        "--thresholds",
        type=Path,
        required=True,
        help=(
            "JSON object of time_limit, lateral_limit, half_width, and fall_height. "
            'Example: {"time_limit": 27.0, "lateral_limit": 0.49, '
            '"half_width": 0.75, "fall_height": 0.5}. '
            "The limits actually graded are written to thresholds.json in --out"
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
            "graded on its world, such as walk-corner, reads its parameters.json from it. "
            "The frozen straight-route scenario ignores it"
        ),
    )
    parser.add_argument(
        "--worlds-root",
        type=Path,
        help=(
            "A livingproof-worlds checkout (the directory that holds worlds/). A scenario "
            "graded on its world reads its world.json from it, and the file's sha256 must "
            "match the manifest's lock. The frozen straight-route scenario ignores it"
        ),
    )
    parser.add_argument("--started-at", help="UTC timestamp, default the current minute")
    parser.add_argument("--completed-at", help="UTC timestamp, default the current minute")
    args = parser.parse_args(argv)
    started = args.started_at or _now()
    completed = args.completed_at or started
    thresholds = json.loads(args.thresholds.read_text(encoding="utf-8"))
    try:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        world, parameters = catalog_inputs(manifest, args.specs_root, args.worlds_root)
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
