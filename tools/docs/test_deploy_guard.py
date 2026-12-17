# SPDX-License-Identifier: Apache-2.0
"""Exercise the actual deploy guard with isolated git and GitHub API responses.

Release-first (#63): Verify's deploy job publishes the manual only when the release
tag it was built for is a published stable release at the commit, and that commit is
still current main. A stale main, a tag elsewhere, a draft or a version mismatch fails.
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CURRENT = "a" * 40
VERSION = "1.7.0"

GIT = """#!/bin/bash
for arg in "$@"; do
  case "$arg" in
    refs/heads/main) printf '%s\\trefs/heads/main\\n' "$MOCK_MAIN"; exit 0 ;;
    refs/tags/*^{}) ;;
    refs/tags/*) printf '%s\\t%s\\n' "$MOCK_TAG_SHA" "$arg"; exit 0 ;;
  esac
done
exit 2
"""

CURL = """#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
open(args[args.index("-o") + 1], "w").write(os.environ["MOCK_RELEASE"])
open(args[args.index("-D") + 1], "w").write("x-ratelimit-remaining: 99\\n")
sys.stdout.write("200")
"""


class DeployGuardTest(unittest.TestCase):
    def test_deploy_guard(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/verify.yml").read_text())
        deploy = workflow["jobs"]["deploy"]
        guard = deploy["steps"][0]
        self.assertEqual(
            guard["name"],
            "Require a published stable release at current main inside the deployment lock",
        )
        shared_deploy = (
            "Living-Proof-Labs/living-proof-labs.github.io/.github/actions/deploy-pages@"
        )
        self.assertTrue(deploy["steps"][-1]["uses"].startswith(shared_deploy))
        self.assertFalse(deploy["steps"][-1]["uses"].startswith("actions/deploy-pages@"))
        self.assertFalse(deploy["concurrency"]["cancel-in-progress"])
        release = {
            "tag_name": f"v{VERSION}",
            "draft": False,
            "prerelease": False,
            "published_at": "2026-11-29T00:00:00Z",
        }
        for label, changes, expected in (
            ("published release at current main", {}, 0),
            ("stale main", {"MOCK_MAIN": "b" * 40}, 1),
            ("tag at another commit", {"MOCK_TAG_SHA": "c" * 40}, 1),
            ("tag is not the manual version", {"RELEASE_TAG": "v1.6.5"}, 1),
            ("development manual", {"MANUAL_VERSION": "development"}, 1),
            ("draft release", {"MOCK_RELEASE": json.dumps({**release, "draft": True})}, 1),
        ):
            with self.subTest(label=label), tempfile.TemporaryDirectory() as directory:
                bin_dir = Path(directory) / "bin"
                bin_dir.mkdir()
                for name, text in (("git", GIT), ("curl", CURL)):
                    (bin_dir / name).write_text(text)
                    (bin_dir / name).chmod(0o755)
                env = {
                    **os.environ,
                    "PATH": f"{bin_dir}:{os.environ['PATH']}",
                    "GITHUB_SHA": CURRENT,
                    "GITHUB_REPOSITORY": "example/repo",
                    "GITHUB_RUN_ID": "99",
                    "GITHUB_RUN_ATTEMPT": "1",
                    "GH_TOKEN": "test-token",
                    "SOURCE_SHA": CURRENT,
                    "MANUAL_VERSION": VERSION,
                    "RELEASE_TAG": f"v{VERSION}",
                    "PRODUCER_ATTEMPT": "1",
                    "ARTIFACT_NAME": f"github-pages-v{VERSION}-{CURRENT}-99-1",
                    "MOCK_MAIN": CURRENT,
                    "MOCK_TAG_SHA": CURRENT,
                    "MOCK_RELEASE": json.dumps(release),
                    **changes,
                }
                result = subprocess.run(
                    ["bash", "-c", guard["run"]],
                    cwd=directory,
                    env=env,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, expected, result.stderr + result.stdout)


if __name__ == "__main__":
    unittest.main()
