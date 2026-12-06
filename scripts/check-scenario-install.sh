#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Exercise the installed entry point against the retained Scenario evidence.
set -euo pipefail
python=${1:?Expected an absolute installed Python path}
version=${2:?Expected the distribution version}
repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
cd "$tmp"
# The imported package must be the installed archive, not a copy bundled in the image.
"$python" -I "$repo/tools/installed_archive.py"
printf '%s\n' '{"time_limit":27.0,"lateral_limit":0.49,"half_width":0.75,"fall_height":0.5}' > thresholds.json
"$python" -I -m livingproof_evaluator_scenario \
  "$repo/tests/fixtures/run-43159586597/playground/manifest.json" \
  --thresholds thresholds.json --out results \
  --started-at 2026-11-12T05:11:41Z --completed-at 2026-11-12T05:11:41Z
"$python" -I - "$version" <<'PY'
from importlib.metadata import version
from pathlib import Path
import json
import sys

from livingproof_evaluator_scenario.schemas import scenario_schemas

assert version("livingproof-evaluator-scenario") == sys.argv[1]
# The archive ships the scenario request and result schemas it owns (#166).
assert sorted(scenario_schemas()) == [
    "https://github.com/Living-Proof-Labs/livingproof-evaluator-scenario/schema/request.schema.json",
    "https://github.com/Living-Proof-Labs/livingproof-evaluator-scenario/schema/result.schema.json",
], sorted(scenario_schemas())
results = [json.loads(p.read_text()) for p in Path("results").glob("*.json") if p.name != "thresholds.json"]
assert results and all(
    result["scenario"]["steps"] and
    {step["verdict"] for step in result["scenario"]["steps"]} == {"PASS"}
    for result in results
), results
PY
