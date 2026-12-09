#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Build once from the source. The receiver never rebuilds publication assets.
set -euo pipefail
dist=${1:?Expected a fresh absolute output directory}
version=${2:-}
tag=${3:-}
source=${4:-}
mode=${5:-build}
[[ "$mode" == build || "$mode" == verify-only ]]
if [[ "$mode" == build && -n "$version$tag$source" ]]; then
  [[ "$version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]
  [[ "$version" != 0.0.0 && "$tag" == "v$version" && "$source" =~ ^[a-f0-9]{40}$ ]]
  [[ "$(git rev-parse HEAD)" == "$source" ]]
  [[ "$(git rev-parse --verify "refs/tags/$tag^{commit}")" == "$source" ]]
  [[ -z "$(git status --porcelain --untracked-files=all)" ]]
fi

if [[ "$mode" == build ]]; then
  mkdir "$dist"
  uv --no-config build --no-sources --python 3.12 --no-python-downloads --out-dir "$dist"
else
  [[ -n "$version" && -d "$dist" ]]
  (cd "$dist" && sha256sum --check --strict SHA256SUMS)
fi
shopt -s nullglob
wheels=("$dist/"livingproof_evaluator_scenario-*-py3-none-any.whl)
sdists=("$dist/"livingproof_evaluator_scenario-*.tar.gz)
[[ ${#wheels[@]} == 1 && ${#sdists[@]} == 1 ]]
built_version=${wheels[0]##*/livingproof_evaluator_scenario-}
built_version=${built_version%-py3-none-any.whl}
[[ -n "$built_version" && "${sdists[0]##*/}" == "livingproof_evaluator_scenario-$built_version.tar.gz" ]]
[[ -z "$version" || "$built_version" == "$version" ]]

for archive in "${wheels[0]}" "${sdists[0]}"; do
  env_dir=$(mktemp -d)
  # GitHub packaging uses the repository lock, not PyPI readiness. Test the
  # original archives, even while the lock still uses the pinned Specs Git URL.
  UV_PROJECT_ENVIRONMENT="$env_dir/env" uv --no-config sync --locked --no-dev \
    --no-install-project --python 3.12 --no-python-downloads
  if [[ "$built_version" == *.dev* ]]; then
    # Candidate forecasts may contain a decimal serial wider than uv supports.
    "$env_dir/env/bin/python" -m ensurepip --default-pip
    "$env_dir/env/bin/python" -m pip install --no-deps --force-reinstall "$archive"
    "$env_dir/env/bin/python" -m pip check
  else
    uv --no-config pip install --no-deps --reinstall --python "$env_dir/env/bin/python" "$archive"
    uv --no-config pip check --python "$env_dir/env/bin/python"
  fi
  bash scripts/check-scenario-install.sh "$env_dir/env/bin/python" "$built_version"
  rm -rf -- "$env_dir"
done
if [[ "$mode" == build ]]; then
  (
    cd "$dist"
    sha256sum -- "${wheels[0]##*/}" "${sdists[0]##*/}" > SHA256SUMS
  )
fi
