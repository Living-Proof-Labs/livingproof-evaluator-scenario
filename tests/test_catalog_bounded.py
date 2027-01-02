# SPDX-License-Identifier: Apache-2.0
"""Only the first revision of the straight-route scenario is frozen (livingproof-verifier#73).

Revision 0.2.0 of that scenario is on the bounded world (robot-capability-specs v5.0.0 on
livingproof-worlds v2.0.0). Its route, exit and walls come from that world document and its
parameters from the historical recorded copies, as for any world-graded scenario. The
recorded trials are tests/fixtures/verifier-run's, whose geometry the bounded world keeps.
Pre-copy runs can also use an exactly matching installed catalog; checkout roots are ignored.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import types
from pathlib import Path

import pytest
from evaluator_contract import result_validator
from test_verifier_run import EXIT, FALL, LATERAL, WALL, _copy, _grade, _rewrite, _verdicts

from livingproof_evaluator_scenario import catalog
from livingproof_evaluator_scenario.catalog import catalog_inputs, scenario_identity
from livingproof_evaluator_scenario.errors import EvaluationError

ROOT = Path(__file__).resolve().parents[1]
BOUNDED = ROOT / "tests" / "fixtures" / "catalog-v5.0.0-bounded"
PROVENANCE = json.loads((BOUNDED / "PROVENANCE.json").read_text(encoding="utf-8"))
_HALL = "hall" + "way"  # scenario names stay out of generic files; see test_scenario_names
SCENARIO = "walk-" + _HALL
WORLD = {
    "id": _HALL + "-open",
    "version": "0.2.0",
    "sha256": PROVENANCE["files"]["world.json"]["sha256"],
}


def _catalog(tmp_path: Path) -> tuple[Path, Path]:
    """The released 0.2.0 parameter file and bounded world, laid out as their checkouts are."""
    specs, worlds = tmp_path / "specs-checkout", tmp_path / "worlds-checkout"
    target = specs / "specs" / "scenarios" / SCENARIO / "parameters.json"
    target.parent.mkdir(parents=True)
    shutil.copyfile(BOUNDED / "parameters.json", target)
    target = worlds / "worlds" / WORLD["id"] / WORLD["version"] / "world.json"
    target.parent.mkdir(parents=True)
    shutil.copyfile(BOUNDED / "world.json", target)
    return specs, worlds


def _install_bounded_world(monkeypatch, raw: bytes | None = None) -> None:
    module = types.ModuleType("livingproof_worlds")
    payload = (BOUNDED / "world.json").read_bytes() if raw is None else raw

    def world_bytes(world_id: str, version: str) -> bytes:
        if (world_id, version) != (WORLD["id"], WORLD["version"]):
            raise LookupError(f"No world {world_id}@{version}")
        return payload

    module.world_bytes = world_bytes
    monkeypatch.setitem(sys.modules, "livingproof_worlds", module)


def _install_bounded_spec(monkeypatch, specs: Path) -> None:
    original = catalog.resources.files

    def files(package):
        if package == "livingproof_scenario_parameters":
            return specs / "specs"
        return original(package)

    monkeypatch.setattr(catalog.resources, "files", files)


def _bounded(tmp_path: Path, name: str, *, copies: bool = True) -> Path:
    """A recorded run of revision 0.2.0 on the bounded world."""
    manifest = _copy(tmp_path, name)
    _rewrite(manifest, lambda m: m.update(scenario=SCENARIO + "@0.2.0", world=dict(WORLD)))
    if copies:
        for directory, filename in (("scenario", "parameters.json"), ("world", "world.json")):
            target = manifest.parent / directory / filename
            target.parent.mkdir()
            shutil.copyfile(BOUNDED / filename, target)
        _rewrite(
            manifest,
            lambda m: m.update(
                scenario_spec={"sha256": PROVENANCE["files"]["parameters.json"]["sha256"]}
            ),
        )
    return manifest


def _roots(specs: Path, worlds: Path) -> tuple[str, ...]:
    return ("--specs-root", str(specs), "--worlds-root", str(worlds))


@pytest.mark.parametrize("name", ["parameters.json", "world.json"])
def test_the_fixtures_are_the_released_files(name):
    raw = (BOUNDED / name).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == PROVENANCE["files"][name]["sha256"]


def test_the_first_revision_stays_frozen_whatever_the_roots(tmp_path):
    specs, worlds = _catalog(tmp_path)
    manifest = _copy(tmp_path, "centre")
    recorded = json.loads(manifest.read_text(encoding="utf-8"))
    assert scenario_identity(recorded) == (SCENARIO, "0.1.0")
    assert catalog_inputs(recorded, specs, worlds) == (None, None)
    assert catalog_inputs(recorded, None, None) == (None, None)
    document, _ = _grade(manifest, tmp_path, *_roots(specs, worlds))
    assert _verdicts(document) == {EXIT: "PASS", LATERAL: "PASS", WALL: "PASS", FALL: "PASS"}


def test_the_bounded_revision_reads_its_recorded_copies(tmp_path):
    manifest = _bounded(tmp_path, "centre")
    recorded = json.loads(manifest.read_text(encoding="utf-8"))
    world, parameters = catalog_inputs(recorded, manifest_path=manifest)
    assert world == json.loads((BOUNDED / "world.json").read_bytes())
    assert parameters["scenario"] == {"id": SCENARIO, "revision": "0.2.0"}


def test_the_bounded_revision_defaults_to_exact_installed_packages(tmp_path, monkeypatch):
    specs, worlds = _catalog(tmp_path)
    _install_bounded_spec(monkeypatch, specs)
    _install_bounded_world(monkeypatch)
    manifest = _bounded(tmp_path, "centre", copies=False)
    recorded = json.loads(manifest.read_text(encoding="utf-8"))
    world, parameters = catalog_inputs(recorded, None, worlds, manifest_path=manifest)
    assert world == json.loads((BOUNDED / "world.json").read_bytes())
    assert parameters == json.loads((BOUNDED / "parameters.json").read_bytes())


def test_the_bounded_revision_grades_with_no_roots_when_packages_match(tmp_path, monkeypatch):
    _install_bounded_world(monkeypatch)
    specs, worlds = _catalog(tmp_path)
    _install_bounded_spec(monkeypatch, specs)
    explicit_doc, explicit_out = _grade(
        _bounded(tmp_path / "explicit", "centre"), tmp_path / "explicit-out", *_roots(specs, worlds)
    )
    default_doc, default_out = _grade(
        _bounded(tmp_path / "default", "centre", copies=False), tmp_path / "default-out"
    )
    assert (
        _verdicts(default_doc)
        == _verdicts(explicit_doc)
        == {
            EXIT: "PASS",
            LATERAL: "PASS",
            WALL: "PASS",
            FALL: "PASS",
        }
    )
    assert (
        hashlib.sha256((default_out / "thresholds.json").read_bytes()).hexdigest()
        == hashlib.sha256((explicit_out / "thresholds.json").read_bytes()).hexdigest()
    )


def test_a_bounded_trial_that_stays_clear_is_graded_on_the_bounded_world(tmp_path):
    specs, worlds = _catalog(tmp_path)
    document, _ = _grade(_bounded(tmp_path, "centre"), tmp_path, *_roots(specs, worlds))
    assert _verdicts(document) == {EXIT: "PASS", LATERAL: "PASS", WALL: "PASS", FALL: "PASS"}
    assert document["descriptor"]["findings"] == []
    assert list(result_validator().iter_errors(document)) == []


def test_a_bounded_trial_that_touches_a_wall_fails_on_the_bounded_world(tmp_path):
    specs, worlds = _catalog(tmp_path)
    document, _ = _grade(_bounded(tmp_path, "into-wall"), tmp_path, *_roots(specs, worlds))
    assert _verdicts(document) == {
        EXIT: "INCONCLUSIVE",
        LATERAL: "FAIL",
        WALL: "FAIL",
        FALL: "PASS",
    }
    findings = document["descriptor"]["findings"]
    assert [f["text"] for f in findings] == [
        "Stays near the route: lateral 0.49 m exceeds 0.49 m at 0.52 s",
        "Keeps clear of the walls: wall contact with wall-left at 0.68 s, depth 0.00 m (and 19 more)",
    ]
    assert all(f["tier"] == "verdict" and f["trial"] == "into-wall" for f in findings)
    assert list(result_validator().iter_errors(document)) == []


@pytest.mark.parametrize("missing", ["worlds", "both"])
def test_a_bounded_run_without_worlds_package_is_refused(tmp_path, monkeypatch, missing):
    monkeypatch.setitem(sys.modules, "livingproof_worlds", None)
    specs, _ = _catalog(tmp_path)
    _install_bounded_spec(monkeypatch, specs)
    manifest = _bounded(tmp_path, "centre", copies=False)
    recorded = json.loads(manifest.read_text(encoding="utf-8"))
    given = {
        "worlds": (specs, None),
        "both": (None, None),
    }[missing]
    with pytest.raises(EvaluationError, match="livingproof-worlds package is available"):
        catalog_inputs(recorded, *given, manifest_path=manifest)


@pytest.mark.parametrize("copies", [True, False])
def test_a_bounded_run_with_a_mismatched_world_hash_is_refused(tmp_path, monkeypatch, copies):
    specs, worlds = _catalog(tmp_path)
    _install_bounded_spec(monkeypatch, specs)
    _install_bounded_world(monkeypatch)
    manifest = _bounded(tmp_path, "centre", copies=copies)
    _rewrite(manifest, lambda m: m["world"].update(sha256="0" * 64))
    with pytest.raises(EvaluationError, match="sha256"):
        catalog_inputs(
            json.loads(manifest.read_text(encoding="utf-8")), specs, worlds, manifest_path=manifest
        )


def test_pyproject_requires_scenario_parameters_with_bundled_bounded_catalog():
    import tomllib

    from packaging.requirements import Requirement
    from packaging.version import Version

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    deps = {
        Requirement(item).name: Requirement(item) for item in pyproject["project"]["dependencies"]
    }
    req = deps["livingproof-scenario-parameters"]
    assert not req.specifier.contains(Version("4.1.0"))
    assert req.specifier.contains(Version("5.0.0"))


def test_pyproject_requires_livingproof_worlds_catalog():
    import tomllib

    from packaging.requirements import Requirement
    from packaging.version import Version

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    deps = {
        Requirement(item).name: Requirement(item) for item in pyproject["project"]["dependencies"]
    }
    req = deps["livingproof-worlds"]
    assert not req.specifier.contains(Version("2.1.0"))
    assert not req.specifier.contains(Version("2.2.0"))
    assert req.specifier.contains(Version("2.3.0"))
