# SPDX-License-Identifier: Apache-2.0
"""Protect the package action and the identity of the artifact CI exercises."""

import re
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github/workflows"
PIN = r"Living-Proof-Labs/pypi-action/\.github/actions/package-python@([0-9a-f]{40})"


def job(filename, name):
    workflow = (WORKFLOWS / filename).read_text()
    return re.search(rf"(?ms)^  {name}:\n(.*?)(?=^  [\w-]+:|\Z)", workflow)[1]


def test_candidate_and_release_use_the_same_immutable_builder():
    candidate = job("verify.yml", "package-candidate")
    release = job("verify.yml", "package-release")
    pins = [
        re.findall(rf"^\s+-? ?uses: {PIN}(?:\s+#.*)?$", block, re.M)
        for block in (candidate, release)
    ]
    assert len(pins[0]) == 1 and pins[0] == pins[1]
    assert "${{ needs.version.outputs.pep440-version }}" in candidate
    assert "needs.version.result == 'skipped'" in candidate
    assert "version: ${{ needs.version.outputs.pep440-version }}" not in release
    for block in (candidate, release):
        assert "fetch-depth: 0" in block and "fetch-tags: true" in block
        assert "persist-credentials: false" in block
    assert "ref: ${{ needs.release.outputs.git-tag }}" in release


def test_verify_consumes_the_candidate_artifact_by_id_and_digest():
    verify = job("verify.yml", "verify")
    assert "needs: package-candidate" in verify
    assert "artifact-ids: ${{ needs.package-candidate.outputs.artifact-id }}" in verify
    assert "WHEEL_SHA256: ${{ needs.package-candidate.outputs.wheel-sha256 }}" in verify
    assert "sha256sum --strict -c -" in verify
    assert "package-candidate" in job("verify.yml", "verification-gate")
