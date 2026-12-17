# SPDX-License-Identifier: Apache-2.0
"""Verify the recorded nominal lock using a byte-identical historical fixture.

PROVENANCE.json retains the original repository, commit, path and SHA-256. The
checked-in copy keeps this verification required without depending on archive
access. It does not identify the robot or runner that produced the recording.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PROVENANCE = ROOT / "tests" / "fixtures" / "sim-v3.8.1-g1-playground" / "PROVENANCE.json"
LOCK_FIXTURE = ROOT / "tests" / "fixtures" / "historical-lock" / "source.lock.json"
COMMIT = "4e23501bb3c7539406ead420e76721d52a444caf"


def _lock() -> dict:
    return json.loads(PROVENANCE.read_text())["generator"]["lock_nominal_pins"]["lock"]


def test_the_recorded_lock_names_the_commit_and_a_sha256():
    lock = _lock()
    assert lock["repository"] == "Living-Proof-Labs/livingproof-verification"
    assert lock["commit"] == COMMIT
    assert re.fullmatch(r"[0-9a-f]{64}", lock["sha256"])
    assert lock["path"].endswith(".lock.json")


def _require_matching_lock(path: Path) -> None:
    lock = _lock()
    source = f"{lock['repository']}@{lock['commit']}:{lock['path']}"
    assert path.is_file(), f"Missing historical lock copy: {path} (source: {source})"
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    assert actual == lock["sha256"], (
        f"sha256 of {path} (source: {source}) is {actual}, "
        f"but PROVENANCE.json records {lock['sha256']}"
    )


def test_the_recorded_lock_sha256_matches_the_offline_copy():
    _require_matching_lock(LOCK_FIXTURE)


def test_a_missing_historical_lock_copy_is_rejected(tmp_path):
    missing = tmp_path / "missing.lock.json"
    with pytest.raises(AssertionError, match="Missing historical lock copy") as caught:
        _require_matching_lock(missing)
    assert str(missing) in str(caught.value)
    assert COMMIT in str(caught.value)


def test_a_corrupt_historical_lock_copy_reports_both_hashes(tmp_path):
    corrupt = tmp_path / "corrupt.lock.json"
    body = b"not the lock"
    corrupt.write_bytes(body)
    with pytest.raises(AssertionError) as caught:
        _require_matching_lock(corrupt)
    message = str(caught.value)
    assert str(corrupt) in message and COMMIT in message
    assert _lock()["sha256"] in message and hashlib.sha256(body).hexdigest() in message
