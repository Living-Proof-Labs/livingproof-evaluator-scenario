# SPDX-License-Identifier: Apache-2.0
"""The consumer lock names the verifier and reporter the pinned Reports Action pins (#80).

The Action's plan refuses a lock whose verifier tag does not peel to the commit the Action
release pins ("workflow pin mismatch"). Renovate bumps only the Action's `uses:` lines, so a
bump left alone fails in the smoke's plan job (#77, #79). These tests catch the mismatch here:

- every Reports Action pin in this repository is the same full SHA and `# vX.Y.Z` tag;
- the lock's `releases.verifier` and `releases.reporter` equal the ones in the Action's own
  `tests/smoke/g1` lock of the same name at that SHA, which this lock is copied from, and the
  verifier tag is the Action's `VERIFIER_WORKFLOW_TAG` at that SHA.

The remote half reads raw files at the pinned commit, so it is immutable. It is gated on
LIVINGPROOF_NETWORK=1, which CI sets (test_guidelines_pins.test_ci_runs_the_network_checks).
The lock's file name is read from disk, because scenario names stay out of the tests
(test_scenario_names).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest
from github_fetch import fetch as _fetch

ROOT = Path(__file__).resolve().parents[1]
ACTION = "Living-Proof-Labs/verification-reports-action"
USES = re.compile(
    r"^\s*(?:-\s+)?uses:\s+" + re.escape(ACTION) + r"/(\S+)@(\S+)(?:\s+#\s+(\S+))?\s*$",
    re.MULTILINE,
)
SHA = re.compile(r"[0-9a-f]{40}")
TAG = re.compile(r"v\d+\.\d+\.\d+")
VERIFIER_TAG = re.compile(r"^export const VERIFIER_WORKFLOW_TAG = '([^']+)';$", re.MULTILINE)


def the_lock() -> Path:
    locks = sorted((ROOT / "tests/consumer").glob("*.lock.json"))
    assert len(locks) == 1, locks
    return locks[0]


def action_pins() -> list[tuple[str, str, str]]:
    found = []
    for path in sorted((ROOT / ".github/workflows").glob("*.yml")):
        text = path.read_text(encoding="utf-8")
        found += [(path.name, ref, tag or "") for _path, ref, tag in USES.findall(text)]
    return found


def the_action_pin(pins: list[tuple[str, str, str]]) -> tuple[str, str]:
    """The one (SHA, tag) every Reports Action `uses:` line names, or AssertionError."""
    assert pins, "no Reports Action pin found"
    for name, ref, tag in pins:
        assert SHA.fullmatch(ref), f"{name}: {ref} is not a full commit SHA"
        assert TAG.fullmatch(tag), f"{name}: {ref} has no # vX.Y.Z comment"
    distinct = {(ref, tag) for _name, ref, tag in pins}
    assert len(distinct) == 1, f"Reports Action pins disagree: {sorted(distinct)}"
    return distinct.pop()


def check_lock(lock: dict, action_lock: dict, verifier_tag: str) -> None:
    """Fail unless the lock's verifier and reporter are the pinned Action's."""
    ours, theirs = lock["releases"], action_lock["releases"]
    assert ours["verifier"] == theirs["verifier"], (
        f"consumer lock verifier {ours['verifier']} is not the Action's {theirs['verifier']}"
    )
    assert ours["verifier"]["tag"] == verifier_tag, (
        f"consumer lock verifier tag {ours['verifier']['tag']} is not the Action's "
        f"VERIFIER_WORKFLOW_TAG {verifier_tag}"
    )
    assert ours["reporter"] == theirs["reporter"], (
        f"consumer lock reporter {ours['reporter']} is not the Action's {theirs['reporter']}"
    )


def _raw(sha: str, path: str) -> bytes:
    return _fetch(f"https://raw.githubusercontent.com/{ACTION}/{sha}/{path}")


def test_every_reports_action_pin_is_one_sha_and_tag():
    pins = action_pins()
    assert len(pins) == 3, pins
    the_action_pin(pins)


def readme_names(text: str, action: tuple[str, str], lock: dict) -> None:
    """Fail unless the consumer README names the pinned Action and the lock's releases (#82).

    A bump that leaves the README naming the old Action, verifier or reporter misleads the
    next reader, so the README's every Action tag and SHA, and the verifier and reporter tags,
    must be the pinned ones. A historical "From Reports Action vX" note is left alone.
    """
    sha, tag = action
    text = " ".join(text.split())
    shas = set(SHA.findall(text))
    assert shas == {sha}, f"consumer README names Action SHAs {sorted(shas)}, not {sha}"
    action_tags = set(re.findall(r"calls Reports Action (v\d+\.\d+\.\d+)", text))
    action_tags |= set(re.findall(r"tests/smoke/g1` at (v\d+\.\d+\.\d+)", text))
    assert action_tags == {tag}, f"consumer README names Action tags {sorted(action_tags)}"
    for name, repo in (("verifier", "capability-verifier"), ("reporter", "capability-report")):
        want = lock["releases"][name]["tag"]
        found = set(re.findall(re.escape(repo) + r" (v\d+\.\d+\.\d+)", text))
        assert found == {want}, f"consumer README names {repo} {sorted(found)}, not {want}"


def test_the_consumer_readme_names_the_pinned_action_and_lock_releases():
    lock = json.loads(the_lock().read_text(encoding="utf-8"))
    text = (ROOT / "tests/consumer/README.md").read_text(encoding="utf-8")
    readme_names(text, the_action_pin(action_pins()), lock)


@pytest.mark.skipif(not os.environ.get("LIVINGPROOF_NETWORK"), reason="set LIVINGPROOF_NETWORK=1")
def test_the_lock_matches_the_pinned_reports_action():
    lock = the_lock()
    sha, _tag = the_action_pin(action_pins())
    action_lock = json.loads(_raw(sha, f"tests/smoke/g1/{lock.name}"))
    found = VERIFIER_TAG.findall(_raw(sha, "src/definitions.mjs").decode("utf-8"))
    assert len(found) == 1, found
    check_lock(json.loads(lock.read_text(encoding="utf-8")), action_lock, found[0])


@pytest.mark.skipif(not os.environ.get("LIVINGPROOF_NETWORK"), reason="set LIVINGPROOF_NETWORK=1")
def test_the_pin_comment_tag_peels_to_the_pinned_sha():
    """A `# vX.Y.Z` comment that names another release would mislead the next bump (#80)."""
    sha, tag = the_action_pin(action_pins())
    obj = json.loads(_fetch(f"https://api.github.com/repos/{ACTION}/git/ref/tags/{tag}"))["object"]
    if obj["type"] == "tag":
        obj = json.loads(_fetch(f"https://api.github.com/repos/{ACTION}/git/tags/{obj['sha']}"))[
            "object"
        ]
    assert obj["type"] == "commit", obj
    assert obj["sha"] == sha, f"{tag} peels to {obj['sha']}, not the pinned {sha}"


# The comparison itself, offline, on the case #77 and #79 hit and its neighbours.
ACTION_RELEASES = {
    "verifier": {"repository": "Living-Proof-Labs/capability-verifier", "tag": "v4.2.0"},
    "reporter": {
        "repository": "Living-Proof-Labs/livingproof-capability-report",
        "tag": "v3.26.0",
        "commit": "e06f1084c131bbf15d73636296f6dba356712e1c",
    },
}


def _lock(**releases) -> dict:
    return {"releases": {**json.loads(json.dumps(ACTION_RELEASES)), **releases}}


def test_a_matching_lock_passes():
    check_lock(_lock(), _lock(), "v4.2.0")


@pytest.mark.parametrize(
    ("releases", "verifier_tag"),
    [
        ({"verifier": {**ACTION_RELEASES["verifier"], "tag": "v3.1.5"}}, "v4.2.0"),
        (
            {"verifier": {**ACTION_RELEASES["verifier"], "repository": "Living-Proof-Labs/fork"}},
            "v4.2.0",
        ),
        ({"verifier": {**ACTION_RELEASES["verifier"], "commit": "f" * 40}}, "v4.2.0"),
        ({}, "v4.1.0"),
        ({"reporter": {**ACTION_RELEASES["reporter"], "tag": "v3.22.0"}}, "v4.2.0"),
        ({"reporter": {**ACTION_RELEASES["reporter"], "commit": "e" * 40}}, "v4.2.0"),
    ],
)
def test_a_lock_that_disagrees_with_the_action_fails(releases, verifier_tag):
    with pytest.raises(AssertionError):
        check_lock(_lock(**releases), _lock(), verifier_tag)


@pytest.mark.parametrize(
    "pins",
    [
        [("verify.yml", "a" * 40, "v4.1.0"), ("docs.yml", "b" * 40, "v4.1.0")],
        [("verify.yml", "a" * 40, "v4.1.0"), ("docs.yml", "a" * 40, "v3.13.2")],
        [("verify.yml", "v4.1.0", "v4.1.0")],
        [("verify.yml", "a" * 40, "")],
        [],
    ],
)
def test_pins_that_disagree_or_are_not_sha_and_tag_fail(pins):
    with pytest.raises(AssertionError):
        the_action_pin(pins)


README_SHA = "a" * 40
README_OK = (
    f"Verify calls Reports Action v4.1.0 (`{README_SHA}`) with one caller declaration. "
    "The definition and lock come from the Action's own `tests/smoke/g1` at v4.1.0. "
    "The verifier (capability-verifier v4.2.0) and reporter (capability-report v3.26.0) "
    "pins are the Action's. From Reports Action v4.0.0 a Scenario card appears."
)


def test_a_readme_naming_the_pinned_releases_passes():
    readme_names(README_OK, (README_SHA, "v4.1.0"), _lock())


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (f"`{README_SHA}`", f"`{'b' * 40}`"),
        ("Verify calls Reports Action v4.1.0", "Verify calls Reports Action v4.0.0"),
        ("`tests/smoke/g1` at v4.1.0", "`tests/smoke/g1` at v4.0.0"),
        ("capability-verifier v4.2.0", "capability-verifier v4.1.0"),
        ("capability-report v3.26.0", "capability-report v3.25.0"),
        ("capability-verifier v4.2.0", "capability-verifier"),
    ],
)
def test_a_readme_naming_another_release_fails(old, new):
    assert old in README_OK
    with pytest.raises(AssertionError):
        readme_names(README_OK.replace(old, new), (README_SHA, "v4.1.0"), _lock())
