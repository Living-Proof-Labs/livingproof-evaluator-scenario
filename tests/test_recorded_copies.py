# SPDX-License-Identifier: Apache-2.0
"""Grading from the scenario and world copies livingproof-verifier records in the run (#276)."""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import socket
import subprocess
from importlib import resources
from pathlib import Path

import pytest
from test_catalog_bounded import BOUNDED, SCENARIO, WORLD
from test_verifier_run import _copy, _rewrite

from livingproof_evaluator_scenario import __main__ as cli
from livingproof_evaluator_scenario import live
from livingproof_evaluator_scenario.catalog import catalog_inputs
from livingproof_evaluator_scenario.errors import EvaluationError

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT / "tests" / "fixtures" / "recorded-copies"
WHEN = "2026-12-31T00:00:00Z"


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _recorded_run(
    tmp_path: Path,
    *,
    scenario: str = SCENARIO + "@0.2.0",
    world: dict = WORLD,
    parameters: bytes | None = None,
    world_bytes: bytes | None = None,
    layout: str = "evidence-manifest",
) -> Path:
    """A verifier run folder with recorded copies, laid out as the verifier writes it."""
    manifest = _copy(tmp_path / "src", "centre")
    _rewrite(manifest, lambda m: m.update(scenario=scenario, world=dict(world)))
    run = tmp_path / "run"
    if layout == "evidence-manifest":
        (run / "evidence-manifest").mkdir(parents=True)
        target = run / "evidence-manifest" / "manifest.json"
        shutil.move(str(manifest), target)
        shutil.move(str(manifest.parent / "trials"), run / "evidence-manifest" / "trials")
    else:
        run.mkdir()
        target = run / "manifest.json"
        shutil.move(str(manifest), target)
        shutil.move(str(manifest.parent / "trials"), run / "trials")
    (run / "scenario").mkdir()
    (run / "world").mkdir()
    spec = (BOUNDED / "parameters.json").read_bytes() if parameters is None else parameters
    doc = (BOUNDED / "world.json").read_bytes() if world_bytes is None else world_bytes
    (run / "scenario" / "parameters.json").write_bytes(spec)
    (run / "world" / "world.json").write_bytes(doc)
    (run / "run.json").write_text(
        json.dumps(
            {
                "scenario": {
                    "id": scenario.split("@")[0],
                    "version": scenario.split("@")[1],
                    "sha256": _sha(spec),
                },
                "world": dict(world),
            }
        )
    )
    return target


def _grade(manifest: Path, out: Path, *extra: str) -> tuple[int, str]:
    import contextlib

    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        code = cli.main([str(manifest), "--out", str(out), "--started-at", WHEN])
    return code, err.getvalue()


def _private(tmp_path: Path) -> Path:
    run = tmp_path / "private"
    shutil.copytree(PRIVATE / "customer-doorway-80cm", run)
    return run / "evidence-manifest" / "manifest.json"


def test_recorded_builtin_run_is_graded_from_its_copies(tmp_path):
    manifest = _recorded_run(tmp_path)
    world, parameters = catalog_inputs(json.loads(manifest.read_text()), manifest_path=manifest)
    assert parameters == json.loads((BOUNDED / "parameters.json").read_bytes())
    assert world == json.loads((BOUNDED / "world.json").read_bytes())
    code, err = _grade(manifest, tmp_path / "out")
    assert code == 0, err
    assert (tmp_path / "out" / "centre.json").is_file()


def test_manifest_directly_in_the_run_folder_finds_the_copies(tmp_path):
    manifest = _recorded_run(tmp_path, layout="flat")
    world, parameters = catalog_inputs(json.loads(manifest.read_text()), manifest_path=manifest)
    assert parameters is not None and world is not None


def test_recorded_private_run_is_graded_without_any_installed_catalog(tmp_path, monkeypatch):
    manifest = _private(tmp_path)
    code, err = _grade(manifest, tmp_path / "out")
    assert code == 0, err
    result = json.loads((tmp_path / "out" / "private.json").read_text())
    assert len(result["scenario"]["steps"]) >= 4


def test_mixed_set_grades_each_run_from_its_own_copies(tmp_path):
    builtin = _recorded_run(tmp_path / "a")
    private = _private(tmp_path / "b")
    for manifest in (builtin, private):
        code, err = _grade(manifest, tmp_path / ("out-" + manifest.parent.parent.name))
        assert code == 0, err


def test_checkout_roots_are_ignored_when_the_run_records_copies(tmp_path):
    manifest = _recorded_run(tmp_path)
    assert _grade(manifest, tmp_path / "plain")[0] == 0
    roots = tmp_path / "roots"
    (roots / "specs" / "scenarios" / SCENARIO).mkdir(parents=True)
    changed = json.loads((BOUNDED / "parameters.json").read_bytes())
    changed["parameters"]["command_speed"]["value"] = 0.25
    (roots / "specs" / "scenarios" / SCENARIO / "parameters.json").write_text(json.dumps(changed))
    code = cli.main(
        [
            str(manifest),
            "--out",
            str(tmp_path / "rooted"),
            "--started-at",
            WHEN,
            "--specs-root",
            str(roots),
            "--worlds-root",
            str(tmp_path / "missing-worlds"),
        ]
    )
    assert code == 0
    for name in ("centre.json", "thresholds.json"):
        assert (tmp_path / "plain" / name).read_bytes() == (tmp_path / "rooted" / name).read_bytes()


def test_missing_recorded_scenario_copy_fails_without_fallback(tmp_path):
    manifest = _recorded_run(tmp_path)
    (manifest.parent.parent / "scenario" / "parameters.json").unlink()
    code, err = _grade(manifest, tmp_path / "out")
    assert code == 1
    assert "recorded scenario spec" in err and "missing" in err
    assert not (tmp_path / "out").exists()


def test_missing_recorded_world_copy_fails_without_fallback(tmp_path):
    manifest = _recorded_run(tmp_path)
    (manifest.parent.parent / "world" / "world.json").unlink()
    code, err = _grade(manifest, tmp_path / "out")
    assert code == 1
    assert "recorded world" in err and "missing" in err


def test_altered_recorded_scenario_copy_fails_the_sha256_check(tmp_path):
    manifest = _recorded_run(tmp_path)
    spec = manifest.parent.parent / "scenario" / "parameters.json"
    spec.write_bytes(spec.read_bytes() + b" ")
    code, err = _grade(manifest, tmp_path / "out")
    assert code == 1
    assert "recorded scenario spec" in err and "sha256" in err


def test_different_spec_with_the_same_id_and_revision_fails(tmp_path):
    manifest = _recorded_run(tmp_path)
    spec = manifest.parent.parent / "scenario" / "parameters.json"
    other = json.loads(spec.read_bytes())
    other["parameters"]["command_speed"]["value"] = 0.25
    assert other["scenario"] == {"id": SCENARIO, "revision": "0.2.0"}
    spec.write_text(json.dumps(other, indent=2) + "\n")
    code, err = _grade(manifest, tmp_path / "out")
    assert code == 1
    assert "recorded scenario spec" in err and "sha256" in err


def test_altered_recorded_world_copy_fails_the_sha256_check(tmp_path):
    manifest = _recorded_run(tmp_path)
    world = manifest.parent.parent / "world" / "world.json"
    world.write_bytes(world.read_bytes() + b" ")
    code, err = _grade(manifest, tmp_path / "out")
    assert code == 1
    assert "recorded world" in err and "sha256" in err


def test_recorded_scenario_copy_for_another_scenario_fails(tmp_path):
    manifest = _recorded_run(tmp_path)
    run = manifest.parent.parent
    other = json.loads((BOUNDED / "parameters.json").read_bytes())
    other["scenario"]["revision"] = "9.9.9"
    raw = (json.dumps(other, indent=2) + "\n").encode()
    (run / "scenario" / "parameters.json").write_bytes(raw)
    stored = json.loads((run / "run.json").read_text())
    stored["scenario"]["sha256"] = _sha(raw)
    (run / "run.json").write_text(json.dumps(stored))
    code, err = _grade(manifest, tmp_path / "out")
    assert code == 1
    assert "9.9.9" in err


def test_scenario_hash_in_the_evidence_manifest_is_checked_before_run_json_exists(tmp_path):
    manifest = _recorded_run(tmp_path)
    run = manifest.parent.parent
    (run / "run.json").unlink()
    spec = (run / "scenario" / "parameters.json").read_bytes()
    _rewrite(manifest, lambda m: m.update(scenario_spec={"sha256": _sha(spec)}))
    assert _grade(manifest, tmp_path / "ok")[0] == 0
    (run / "scenario" / "parameters.json").write_bytes(spec + b" ")
    code, err = _grade(manifest, tmp_path / "bad")
    assert code == 1
    assert "sha256" in err


def test_older_run_without_copies_uses_installed_packages_and_ignores_roots(tmp_path):
    import livingproof_worlds

    spec = (
        resources.files("livingproof_scenario_parameters")
        .joinpath("scenarios", SCENARIO, "parameters.json")
        .read_bytes()
    )
    parameters = json.loads(spec)
    identity = parameters["scenario"]
    world_id, world_version = parameters["world"]["id"], parameters["world"]["content_version"]
    world_bytes = livingproof_worlds.world_bytes(world_id, world_version)
    world = {"id": world_id, "version": world_version, "sha256": _sha(world_bytes)}
    manifest = _copy(tmp_path, "centre")
    _rewrite(
        manifest,
        lambda m: m.update(scenario=identity["id"] + "@" + identity["revision"], world=world),
    )
    roots = tmp_path / "roots"
    (roots / "worlds" / world_id / world_version).mkdir(parents=True)
    (roots / "worlds" / world_id / world_version / "world.json").write_bytes(b"{}")
    plain = catalog_inputs(json.loads(manifest.read_text()), manifest_path=manifest)
    rooted = catalog_inputs(
        json.loads(manifest.read_text()), roots, roots / "nope", manifest_path=manifest
    )
    assert plain == rooted == (json.loads(world_bytes), parameters)


def test_older_run_without_copies_refuses_a_different_installed_revision(tmp_path):
    # Historical evidence stays on 0.2.0 even though the installed catalog
    # has advanced. Grading it as the newer revision would be incorrect.
    spec = (
        resources.files("livingproof_scenario_parameters")
        .joinpath("scenarios", SCENARIO, "parameters.json")
        .read_bytes()
    )
    installed = json.loads(spec)["scenario"]["revision"]
    assert installed != "0.2.0"
    manifest = _copy(tmp_path, "centre")
    _rewrite(manifest, lambda m: m.update(scenario=SCENARIO + "@0.2.0", world=dict(WORLD)))
    code, err = _grade(manifest, tmp_path / "out")
    assert code == 1
    assert "not " + SCENARIO + "@0.2.0" in err
    assert not (tmp_path / "out").exists()


def _begin(recorded: dict | None) -> dict:
    begin = {
        "type": "begin",
        "protocol": live.LIVE_PROTOCOL,
        "trial": {"name": "centre", "duration_s": 1.0, "control_dt_s": 0.02, "planned_steps": 50},
        "scenario": SCENARIO + "@0.2.0",
        "world": dict(WORLD),
    }
    if recorded is not None:
        begin["recorded_inputs"] = recorded
    return begin


def test_live_grading_reads_the_recorded_copies_named_in_begin(tmp_path):
    manifest = _recorded_run(tmp_path)
    run = manifest.parent.parent
    spec = run / "scenario" / "parameters.json"
    recorded = {
        "scenario": {"path": str(spec), "sha256": _sha(spec.read_bytes())},
        "world": {"path": str(run / "world" / "world.json")},
    }
    evaluator = live.LiveScenarioEvaluator(_begin(recorded))
    assert evaluator.parameters == json.loads((BOUNDED / "parameters.json").read_bytes())
    assert evaluator.world == json.loads((BOUNDED / "world.json").read_bytes())
    spec.write_bytes(spec.read_bytes() + b" ")
    with pytest.raises(EvaluationError, match="sha256"):
        live.LiveScenarioEvaluator(_begin(recorded))
    spec.unlink()
    with pytest.raises(EvaluationError, match="missing"):
        live.LiveScenarioEvaluator(_begin(recorded))


def test_recorded_copies_are_read_with_no_network_and_no_subprocess(tmp_path, monkeypatch):
    manifest = _private(tmp_path)

    def refuse(*args, **kwargs):
        raise AssertionError("grading must not use the network or start a process")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)
    code, err = _grade(manifest, tmp_path / "out")
    assert code == 0, err
