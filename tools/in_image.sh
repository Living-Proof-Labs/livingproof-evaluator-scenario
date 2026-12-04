#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Usage: tools/in_image.sh COMMAND [ARGUMENT...]
# Run a command in the released shared Living Proof image (compose service "packaging"), as the
# calling user, with the checkout and the runner's temporary directory mounted at the same
# paths, so absolute paths mean the same thing inside and outside.
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
tmp=$(realpath "${RUNNER_TEMP:-${TMPDIR:-/tmp}}")
cd "$root"
exec docker compose run --rm --no-TTY --user "$(id -u):$(id -g)" \
  -v "$root:$root" -v "$tmp:$tmp" -w "$PWD" packaging "$@"
