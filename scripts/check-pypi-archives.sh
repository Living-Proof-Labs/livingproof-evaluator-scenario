#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Usage: scripts/check-pypi-archives.sh DISTRIBUTION_DIR [VERSION]
# Install the original wheel and source archive separately, each in a fresh environment from
# the public index, then check dependencies and exercise the installed package. Runs in the
# released shared Living Proof image. VERSION defaults to the wheel's own version.
set -euo pipefail
shopt -s nullglob
dist=$(realpath "$1")
repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
wheels=("$dist"/livingproof_evaluator_scenario-*-py3-none-any.whl)
[[ ${#wheels[@]} == 1 ]]
version=${2:-}
if [[ -z "$version" ]]; then
  version=${wheels[0]##*/livingproof_evaluator_scenario-}
  version=${version%-py3-none-any.whl}
fi
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
for archive in "$dist"/*.whl "$dist"/*.tar.gz; do
  venv=$(mktemp -d -p "$scratch")
  if [[ "$version" == *.dev* ]]; then
    # Candidate forecasts may contain a decimal serial wider than uv supports.
    python3.12 -m venv "$venv"
    "$venv/bin/python" -m pip install --index-url https://pypi.org/simple/ "$archive"
    "$venv/bin/python" -m pip check
  else
    uv --no-config venv --python 3.12 --no-python-downloads "$venv"
    uv --no-config --no-cache pip install --index-url https://pypi.org/simple/ --python "$venv/bin/python" "$archive"
    uv --no-config pip check --python "$venv/bin/python"
  fi
  bash "$repo/scripts/check-scenario-install.sh" "$venv/bin/python" "$version"
done
