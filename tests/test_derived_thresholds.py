# SPDX-License-Identifier: Apache-2.0
"""The trial command resolves its limits from the evidence manifest when none are given.

An explicit file is used as it is. A limit the manifest cannot give refuses the run and
nothing is defaulted. Either way the limits graded are written to ``thresholds.json`` and
cited by digest. Each test fails when the change it covers is reverted.
"""

import copy
import json
import shutil
from pathlib import Path

from livingproof_evaluator_scenario.__main__ import main
from livingproof_evaluator_scenario.media import thresholds_from_manifest
from livingproof_evaluator_scenario.result import THRESHOLDS_FILENAME

FIXTURES = Path(__file__).parent / "fixtures" / "run-43159586597"
MANIFEST = FIXTURES / "playground" / "manifest.json"
WHEN = "2026-11-12T05:11:41Z"
TIMES = ["--started-at", WHEN, "--completed-at", WHEN]


def _run(out: Path, *args: str, manifest: Path = MANIFEST) -> int:
    return main([str(manifest), "--out", str(out), *TIMES, *args])


def _results(out: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted(out.glob("*.json"))}


def _explicit_file(tmp_path: Path, limits: dict) -> Path:
    path = tmp_path / "explicit.json"
    path.write_text(json.dumps(limits), encoding="utf-8")
    return path


def test_no_file_derives_the_limits_an_explicit_file_from_the_same_manifest_gives(tmp_path):
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    limits, missing = thresholds_from_manifest(manifest)
    assert missing == {}
    explicit = _explicit_file(tmp_path, limits)
    assert _run(tmp_path / "derived") == 0
    assert _run(tmp_path / "explicit", "--thresholds", str(explicit)) == 0
    derived, given = _results(tmp_path / "derived"), _results(tmp_path / "explicit")
    assert THRESHOLDS_FILENAME in derived and len(derived) > 1
    assert derived == given


def test_an_explicit_file_wins_over_the_manifest(tmp_path):
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    limits, _ = thresholds_from_manifest(manifest)
    other = {**limits, "time_limit": limits["time_limit"] + 1.0}
    assert _run(tmp_path / "derived") == 0
    assert _run(tmp_path / "other", "--thresholds", str(_explicit_file(tmp_path, other))) == 0
    recorded = json.loads((tmp_path / "other" / THRESHOLDS_FILENAME).read_text(encoding="utf-8"))
    assert recorded["limits"]["time_limit"] == other["time_limit"]
    assert _results(tmp_path / "other") != _results(tmp_path / "derived")


def _manifest_without_speed(tmp_path: Path) -> Path:
    run = tmp_path / "run"
    shutil.copytree(MANIFEST.parent, run)
    path = run / MANIFEST.name
    document = copy.deepcopy(json.loads(path.read_text(encoding="utf-8")))
    del document["plan"]["command_speed"]
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def test_a_limit_the_manifest_cannot_give_refuses_and_is_never_defaulted(tmp_path, capsys):
    path = _manifest_without_speed(tmp_path)
    assert _run(tmp_path / "out", manifest=path) == 1
    error = capsys.readouterr().err
    assert "ERROR" in error and "time_limit" in error and "--thresholds" in error
    assert not (tmp_path / "out").exists()


def test_an_explicit_file_still_grades_a_manifest_that_cannot_give_a_limit(tmp_path):
    path = _manifest_without_speed(tmp_path)
    limits = {"time_limit": 27.0, "lateral_limit": 0.49, "half_width": 0.75, "fall_height": 0.5}
    code = _run(
        tmp_path / "out", "--thresholds", str(_explicit_file(tmp_path, limits)), manifest=path
    )
    assert code == 0
    assert (tmp_path / "out" / THRESHOLDS_FILENAME).is_file()
