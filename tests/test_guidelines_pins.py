# SPDX-License-Identifier: Apache-2.0
"""Check the pinned Release Action workflow interface and caller permissions.

LIVINGPROOF_NETWORK=1 also checks the declared inputs and outputs at the pinned commit.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from github_fetch import fetch

REPO = "Living-Proof-Labs/release-action"
TAG = r"v(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)"
USES = re.compile(
    rf"^\s+uses:\s*{re.escape(REPO)}/\.github/workflows/"
    rf"(?P<file>[\w.-]+\.ya?ml)@(?P<ref>[0-9a-f]{{40}})[ \t]+#[ \t]+{TAG}[ \t]*$",
    re.MULTILINE,
)
# v9.9.x added the optional `expected-version` and `expected-commit` (a delivery that is already
# selected). This repository's call passes neither, and the call test below only needs its own
# inputs to be a subset.
SHARED_RELEASE_INPUTS = {"dry-run", "draft-release", "expected-version", "expected-commit"}
# v9.8.0 added `commit`; the v9.7.9 -> v9.8.1 bump (#43) skipped over it without updating this.
SHARED_RELEASE_OUTPUTS = {
    "draft-created",
    "published",
    "version",
    "git-tag",
    "commit",
    "release-url",
}
# The release-first manual (#63) plans its version with the read-only candidate workflow.
SHARED_CANDIDATE_INPUTS = {"replay-tag"}
SHARED_CANDIDATE_OUTPUTS = {
    "semver-version",
    "pep440-version",
    "debian-version",
    "version",
    "git-tag",
    "commit",
    "run-id",
    "run-attempt",
}
SHARED_INTERFACES = {
    "semantic-release.yml": (SHARED_RELEASE_INPUTS, SHARED_RELEASE_OUTPUTS, "write"),
    "semantic-release-candidate.yml": (SHARED_CANDIDATE_INPUTS, SHARED_CANDIDATE_OUTPUTS, "read"),
}


def _root() -> Path:
    here = Path(__file__).resolve().parent
    for candidate in (here, *here.parents):
        if (candidate / "renovate.json").is_file():
            return candidate
    raise AssertionError("could not find the repository root (renovate.json)")


ROOT = _root()


WORKFLOW = ROOT / ".github" / "workflows" / "verify.yml"


def release_calls(text: str) -> dict[str, re.Match[str]]:
    calls: dict[str, re.Match[str]] = {}
    for match in USES.finditer(text):
        headers = re.findall(r"^  ([A-Za-z0-9_-]+):\s*$", text[: match.start()], re.MULTILINE)
        assert headers, "expected a job name above the release workflow call"
        calls[headers[-1]] = match
    return calls


def _job_block(text: str, job: str) -> str:
    match = re.search(rf"^  {re.escape(job)}:\n", text, re.MULTILINE)
    assert match, f"job {job} not found"
    start = match.start()
    end = len(text)
    for later in re.finditer(r"^  [A-Za-z0-9_-]+:\s*$", text[match.end() :], re.MULTILINE):
        end = match.end() + later.start()
        break
    return text[start:end]


def _mapping(block: str, key: str, indent: int = 4) -> dict[str, str]:
    pad = " " * indent
    inner = " " * (indent + 2)
    found = re.search(rf"^{pad}{re.escape(key)}:\n((?:{inner}.*\n)*)", block, re.MULTILINE)
    if not found:
        return {}
    return dict(re.findall(rf"^{inner}([A-Za-z0-9_-]+):\s*(\S+)", found.group(1), re.MULTILINE))


def _workflow_call_keys(shared: str, section: str) -> set[str]:
    call = re.search(r"^  workflow_call:\n((?:    .*\n)+)", shared, re.MULTILINE)
    assert call, "expected a workflow_call interface"
    body = call.group(1)
    found = re.search(rf"^    {re.escape(section)}:\n((?:      .*\n)+)", body, re.MULTILINE)
    if not found:
        return set()
    return set(re.findall(r"^      ([A-Za-z0-9_-]+):", found.group(1), re.MULTILINE))


def test_release_call_uses_only_the_shared_interface():
    text = WORKFLOW.read_text()
    calls = release_calls(text)
    assert {name: match.group("file") for name, match in calls.items()} == {
        "version": "semantic-release-candidate.yml",
        "release": "semantic-release.yml",
    }
    assert len({match.group("ref") for match in calls.values()}) == 1
    for name, match in calls.items():
        assert match.group("file") in SHARED_INTERFACES, match.group("file")
        inputs, outputs, contents = SHARED_INTERFACES[match.group("file")]
        block = _job_block(text, name)
        assert set(_mapping(block, "with")) <= inputs
        assert _mapping(block, "permissions").get("contents") == contents
        used = set(re.findall(rf"needs\.{re.escape(name)}\.outputs\.([\w-]+)", text))
        assert used <= outputs, sorted(used - outputs)


def test_an_unknown_release_output_is_reported():
    text = WORKFLOW.read_text()
    mutated = (
        text + "\n# needs.release.outputs.tag\n"
        if "needs.release.outputs" in text
        else text.replace(
            "permissions:", "needs.release.outputs.tag: placeholder\n  permissions:", 1
        )
    )
    found = set(re.findall(r"needs\.release\.outputs\.([\w-]+)", mutated))
    assert "tag" in found
    assert found - SHARED_RELEASE_OUTPUTS >= {"tag"}


@pytest.mark.skipif(not os.environ.get("LIVINGPROOF_NETWORK"), reason="set LIVINGPROOF_NETWORK=1")
def test_recorded_interface_matches_the_pinned_shared_workflow():
    calls = release_calls(WORKFLOW.read_text())
    refs = {match.group("ref") for match in calls.values()}
    (ref,) = refs
    for file in {match.group("file") for match in calls.values()}:
        inputs, outputs, _ = SHARED_INTERFACES[file]
        url = f"https://raw.githubusercontent.com/{REPO}/{ref}/.github/workflows/{file}"
        shared = fetch(url).decode()
        assert _workflow_call_keys(shared, "inputs") == inputs, file
        assert _workflow_call_keys(shared, "outputs") == outputs, file


def test_ci_runs_the_network_checks():
    """Drift in the recorded interface was invisible because CI never set LIVINGPROOF_NETWORK (#46):
    the verify job's test step must opt in, with a token so the GitHub fetches are not anonymous."""
    text = (ROOT / ".github" / "workflows" / "verify.yml").read_text()
    block = _job_block(text, "verify")
    assert re.search(r'^\s+LIVINGPROOF_NETWORK:\s*"?1"?\s*$', block, re.MULTILINE)
    assert re.search(r"^\s+GITHUB_TOKEN:\s*\$\{\{\s*github\.token\s*\}\}", block, re.MULTILINE)
