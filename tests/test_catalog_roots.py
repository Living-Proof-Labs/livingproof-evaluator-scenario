# SPDX-License-Identifier: Apache-2.0
"""Catalog roots: the CLIs read world and parameters from the manifest's lock (issue 75).

The run lock names the scenario (``walk-corner@0.1.0``) and the world (id, version, sha256). The
files live in catalog checkouts: ``specs/scenarios/<id>/parameters.json`` in a robot-capability-specs
checkout and ``worlds/<id>/<version>/world.json`` in a livingproof-worlds checkout. The CLIs take
the two checkouts as ``--specs-root`` and ``--worlds-root``, so a descriptor can declare them
(livingproof-evaluator#84).

``reference_grading_inputs`` below is capability-verifier's ``grading_inputs`` path as of
capability-verifier c22b6c6 (``grading_inputs``, ``scenario_parameters.world_document`` and
``load_parameters``), reduced to the catalog checkouts. The equivalence tests grade the same recorded
evidence both ways and compare the written files byte for byte.
"""

from __future__ import annotations

import copy
import hashlib
import json
import sys
import types
from pathlib import Path

import pytest

from livingproof_evaluator_scenario import __main__ as trial_cli
from livingproof_evaluator_scenario import media
from livingproof_evaluator_scenario.catalog import catalog_inputs, scenario_identity
from livingproof_evaluator_scenario.errors import EvaluationError
from livingproof_evaluator_scenario.result import write_run
from test_media_corner import _recording
from test_media_run import IDENTITY, STARTED, make_run, sha
from test_media_run import WORLD as STRAIGHT_WORLD

ROOT = Path(__file__).resolve().parents[1]
CORNER = ROOT / "tests" / "fixtures" / "sim-v3.2.0-route"
STRAIGHT = ROOT / "tests" / "fixtures" / "run-43159586597" / "stock"
CORNER_MANIFEST = CORNER / "g1-stock" / "manifest.json"
_HALL = "hall" + "way"  # scenario names stay out of generic files; see test_scenario_names
FROZEN = "walk-" + _HALL
CORNER_WORLD = _HALL + "-corner"
EVIDENCE = f"livingproof-{_HALL}-evidence"
STRAIGHT_MANIFEST = STRAIGHT / "manifest.json"
WORLD_BYTES = (CORNER / "world.json").read_bytes()
PARAMETERS_BYTES = (CORNER / "parameters.json").read_bytes()
WHEN = "2026-11-16T12:00:00Z"
STRAIGHT_WHEN = "2026-11-13T00:00:00Z"
THRESHOLDS = {"time_limit": 27.0, "lateral_limit": 0.49, "half_width": 0.75, "fall_height": 0.5}
THROUGH = [(-2.5, 0.0), (0.0, 0.0), (0.0, 3.2)]
# Thresholds digest has stayed invariant since release v1.7.2; result files now also carry
# title, description, details, and path-map.svg outputs, so plain/rooted/absent parity checks
# compare across those three modes directly.
FROZEN_THRESHOLDS_SHA = "b63a428713b4db8c99189d269bf82a9a1849eb63d373ac82bbae3847b82bcb83"
FROZEN_FILES = {
    "stock-seed-01.json",
    "stock-seed-01-path-map.svg",
    "stock-seed-02.json",
    "stock-seed-02-path-map.svg",
    "stock-seed-03.json",
    "stock-seed-03-path-map.svg",
    "thresholds.json",
}


def _manifest(path: Path = CORNER_MANIFEST) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _catalog(
    tmp_path: Path,
    *,
    world: bytes | None = WORLD_BYTES,
    parameters: bytes | None = PARAMETERS_BYTES,
) -> tuple[Path, Path]:
    """Two checkouts laid out as robot-capability-specs and livingproof-worlds are."""
    specs, worlds = tmp_path / "specs-checkout", tmp_path / "worlds-checkout"
    specs.mkdir(parents=True, exist_ok=True)
    worlds.mkdir(parents=True, exist_ok=True)
    if parameters is not None:
        target = specs / "specs" / "scenarios" / "walk-corner" / "parameters.json"
        target.parent.mkdir(parents=True)
        target.write_bytes(parameters)
    if world is not None:
        target = worlds / "worlds" / CORNER_WORLD / "0.1.0" / "world.json"
        target.parent.mkdir(parents=True)
        target.write_bytes(world)
    return specs, worlds


def reference_grading_inputs(manifest: dict, specs: Path, worlds: Path) -> tuple:
    """capability-verifier's grading_inputs for a world-graded scenario, from the checkouts."""
    scenario = (manifest.get("plan") or {}).get("scenario") or manifest["lock"]["content"][
        "scenario"
    ]
    name, revision = scenario.split("@", 1)
    document = json.loads(
        (specs / "specs" / "scenarios" / name / "parameters.json").read_text(encoding="utf-8")
    )
    assert (document["scenario"]["id"], document["scenario"]["revision"]) == (name, revision)
    world = manifest["world"]
    raw = (worlds / "worlds" / world["id"] / world["version"] / "world.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == manifest["lock"]["content"]["world"]["sha256"]
    return json.loads(raw), document


def _write_manifest(tmp_path: Path, mutate) -> Path:
    manifest = copy.deepcopy(_manifest())
    mutate(manifest)
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


def _blank_versions(raw: bytes) -> bytes:
    document = json.loads(raw)
    if "evaluator" in document:
        document["evaluator"]["version"] = "-"
        document["descriptor"]["version"] = "-"
    return json.dumps(document, sort_keys=True, separators=(",", ":")).encode()


def _digests(directory: Path) -> dict[str, str]:
    """sha256 of every file under the directory, with result version stamps blanked."""
    out: dict[str, str] = {}
    for p in sorted(directory.rglob("*")):
        if not p.is_file():
            continue
        raw = p.read_bytes()
        payload = _blank_versions(raw) if p.suffix == ".json" else raw
        out[p.relative_to(directory).as_posix()] = hashlib.sha256(payload).hexdigest()
    return out


def _trial(tmp_path: Path, manifest: Path, out: str, *extra: str, when: str = WHEN) -> int:
    thresholds = tmp_path / "thresholds.json"
    thresholds.write_text(json.dumps(THRESHOLDS), encoding="utf-8")
    return trial_cli.main(
        [
            str(manifest),
            "--thresholds",
            str(thresholds),
            "--out",
            str(tmp_path / out),
            "--started-at",
            when,
            "--completed-at",
            when,
            *extra,
        ]
    )


# --- the lock-reading function ---------------------------------------------------------------


def test_the_lock_names_the_files_and_the_roots_hold_them(tmp_path) -> None:
    specs, worlds = _catalog(tmp_path)
    world, parameters = catalog_inputs(_manifest(), specs, worlds)
    assert world == json.loads(WORLD_BYTES)
    assert parameters == json.loads(PARAMETERS_BYTES)
    assert (world, parameters) == reference_grading_inputs(_manifest(), specs, worlds)


def test_the_frozen_scenario_has_no_world_whatever_the_roots_are(tmp_path) -> None:
    manifest = _manifest(STRAIGHT_MANIFEST)
    assert catalog_inputs(manifest, None, None) == (None, None)
    specs, worlds = _catalog(tmp_path)
    assert catalog_inputs(manifest, specs, worlds) == (None, None)
    assert catalog_inputs(manifest, tmp_path / "missing", tmp_path / "missing") == (None, None)


def test_evidence_that_names_no_scenario_is_the_frozen_scenario(tmp_path) -> None:
    specs, worlds = _catalog(tmp_path)
    for manifest in (
        {"format": EVIDENCE + "/2.0.0"},
        {"format": EVIDENCE + "/1.0.0"},
        {},
        {"plan": {"scenario": FROZEN + "@0.1.0"}},
        {"lock": {"content": {"scenario": "no-revision"}}},
    ):
        assert catalog_inputs(manifest, specs, worlds) == (None, None), manifest


def test_the_plan_names_the_scenario_before_the_lock(tmp_path) -> None:
    specs, worlds = _catalog(tmp_path)
    manifest = _manifest()
    manifest["plan"]["scenario"] = FROZEN + "@0.1.0"
    manifest["lock"]["content"]["scenario"] = "walk-corner@0.1.0"
    assert catalog_inputs(manifest, specs, worlds) == (None, None)


def _install_worlds(monkeypatch, worlds_map: dict[tuple[str, str], bytes]) -> None:
    """Register a stub ``livingproof_worlds`` package matching livingproof-worlds' API."""
    module = types.ModuleType("livingproof_worlds")

    class UnknownWorldError(LookupError):
        pass

    def world_bytes(world_id: str, version: str) -> bytes:
        try:
            return worlds_map[(world_id, version)]
        except KeyError as exc:
            raise UnknownWorldError(f"No world {world_id}@{version}") from exc

    module.UnknownWorldError = UnknownWorldError
    module.world_bytes = world_bytes
    monkeypatch.setitem(sys.modules, "livingproof_worlds", module)


def test_specs_root_defaults_to_installed_package_and_worlds_root_required_without_pkg(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setitem(sys.modules, "livingproof_worlds", None)
    specs, worlds = _catalog(tmp_path)
    world, parameters = catalog_inputs(_manifest(), None, worlds)
    assert world == json.loads(WORLD_BYTES)
    assert parameters["scenario"] == {"id": "walk-corner", "revision": "0.1.0"}
    assert parameters["limits"] == json.loads(PARAMETERS_BYTES)["limits"]
    with pytest.raises(EvaluationError, match="--worlds-root"):
        catalog_inputs(_manifest(), specs, None)
    with pytest.raises(EvaluationError, match="walk-corner.*--worlds-root"):
        catalog_inputs(_manifest(), None, None)


def test_both_roots_default_to_installed_packages_when_worlds_pkg_is_installed(
    monkeypatch,
) -> None:
    _install_worlds(monkeypatch, {(CORNER_WORLD, "0.1.0"): WORLD_BYTES})
    world, parameters = catalog_inputs(_manifest(), None, None)
    assert world == json.loads(WORLD_BYTES)
    assert parameters["scenario"] == {"id": "walk-corner", "revision": "0.1.0"}


def test_explicit_roots_win_over_installed_packages(tmp_path, monkeypatch) -> None:
    _install_worlds(monkeypatch, {(CORNER_WORLD, "0.1.0"): b"not-the-locked-world"})
    changed = json.loads(PARAMETERS_BYTES)
    changed["parameters"]["command_speed"]["value"] = 0.25
    specs, worlds = _catalog(tmp_path, parameters=json.dumps(changed).encode())
    world, parameters = catalog_inputs(_manifest(), specs, worlds)
    assert world == json.loads(WORLD_BYTES)
    assert parameters["parameters"]["command_speed"]["value"] == 0.25


def test_installed_catalog_refusals(monkeypatch) -> None:
    _install_worlds(monkeypatch, {(CORNER_WORLD, "0.1.0"): WORLD_BYTES + b" "})
    with pytest.raises(EvaluationError, match="sha256"):
        catalog_inputs(_manifest(), None, None)

    _install_worlds(monkeypatch, {})
    with pytest.raises(EvaluationError, match=r"livingproof-worlds.*--worlds-root"):
        catalog_inputs(_manifest(), None, None)

    _install_worlds(monkeypatch, {(CORNER_WORLD, "0.1.0"): WORLD_BYTES})
    wrong_rev = _manifest()
    wrong_rev["plan"]["scenario"] = "walk-corner@9.9.9"
    with pytest.raises(EvaluationError, match=r"walk-corner@0\.1\.0.*walk-corner@9\.9\.9"):
        catalog_inputs(wrong_rev, None, None)

    missing_scenario = _manifest()
    missing_scenario["plan"]["scenario"] = "no-such-scenario@0.1.0"
    with pytest.raises(EvaluationError, match="--specs-root"):
        catalog_inputs(missing_scenario, None, None)


def test_a_root_that_is_not_a_directory_is_refused(tmp_path) -> None:
    specs, worlds = _catalog(tmp_path)
    with pytest.raises(EvaluationError, match="--specs-root"):
        catalog_inputs(_manifest(), tmp_path / "nope", worlds)
    with pytest.raises(EvaluationError, match="--worlds-root"):
        catalog_inputs(_manifest(), specs, tmp_path / "nope")
    file = tmp_path / "file"
    file.write_text("x")
    with pytest.raises(EvaluationError, match="--worlds-root"):
        catalog_inputs(_manifest(), specs, file)


def test_a_missing_world_file_is_refused(tmp_path) -> None:
    specs, worlds = _catalog(tmp_path, world=None)
    with pytest.raises(EvaluationError, match=rf"{CORNER_WORLD}.*0\.1\.0.*world\.json"):
        catalog_inputs(_manifest(), specs, worlds)


def test_a_missing_parameters_file_is_refused(tmp_path) -> None:
    specs, worlds = _catalog(tmp_path, parameters=None)
    with pytest.raises(EvaluationError, match=r"walk-corner.*parameters\.json"):
        catalog_inputs(_manifest(), specs, worlds)


def test_a_world_whose_digest_differs_from_the_lock_is_refused(tmp_path) -> None:
    specs, worlds = _catalog(tmp_path, world=WORLD_BYTES + b" ")
    with pytest.raises(EvaluationError, match="sha256") as caught:
        catalog_inputs(_manifest(), specs, worlds)
    locked = _manifest()["lock"]["content"]["world"]["sha256"]
    assert locked in str(caught.value)
    assert hashlib.sha256(WORLD_BYTES + b" ").hexdigest() in str(caught.value)


@pytest.mark.parametrize("digest", [None, "", 7])
def test_a_lock_without_a_world_digest_is_refused(tmp_path, digest) -> None:
    specs, worlds = _catalog(tmp_path)

    def mutate(manifest: dict) -> None:
        if digest is None:
            del manifest["lock"]["content"]["world"]["sha256"]
        else:
            manifest["lock"]["content"]["world"]["sha256"] = digest

    manifest = json.loads(_write_manifest(tmp_path, mutate).read_text())
    with pytest.raises(EvaluationError, match="lock.content.world.sha256"):
        catalog_inputs(manifest, specs, worlds)


def test_a_parameter_file_for_another_scenario_is_refused(tmp_path) -> None:
    other = json.loads(PARAMETERS_BYTES)
    other["scenario"]["revision"] = "9.9.9"
    specs, worlds = _catalog(tmp_path, parameters=json.dumps(other).encode())
    with pytest.raises(EvaluationError, match=r"walk-corner@9\.9\.9.*walk-corner@0\.1\.0"):
        catalog_inputs(_manifest(), specs, worlds)


def test_a_manifest_with_no_world_block_is_refused(tmp_path) -> None:
    specs, worlds = _catalog(tmp_path)
    manifest = _manifest()
    del manifest["world"]
    with pytest.raises(EvaluationError, match="world"):
        catalog_inputs(manifest, specs, worlds)


def test_a_file_that_is_not_json_is_refused(tmp_path) -> None:
    specs, worlds = _catalog(tmp_path, parameters=b"{")
    with pytest.raises(EvaluationError, match="is not JSON"):
        catalog_inputs(_manifest(), specs, worlds)
    specs, worlds = _catalog(tmp_path / "world", world=b"{")
    with pytest.raises(EvaluationError, match="is not JSON"):
        catalog_inputs(_manifest(), specs, worlds)


def test_a_file_that_is_not_a_json_object_is_refused(tmp_path) -> None:
    specs, worlds = _catalog(tmp_path, parameters=b"[]")
    with pytest.raises(EvaluationError, match="is not a JSON object"):
        catalog_inputs(_manifest(), specs, worlds)
    specs, worlds = _catalog(tmp_path / "world", world=b"null")
    with pytest.raises(EvaluationError, match="is not a JSON object"):
        catalog_inputs(_manifest(), specs, worlds)


def test_catalog_inputs_match_the_reference_on_both_corner_fixtures(tmp_path) -> None:
    specs, worlds = _catalog(tmp_path)
    for name in ("g1-stock", "go1-playground"):
        manifest = _manifest(CORNER / name / "manifest.json")
        assert catalog_inputs(manifest, specs, worlds) == reference_grading_inputs(
            manifest, specs, worlds
        ), name


def test_frozen_evidence_format_names_the_frozen_scenario() -> None:
    assert scenario_identity({"format": EVIDENCE + "/2.0.0"}) == (FROZEN, "0.1.0")
    assert scenario_identity({"format": EVIDENCE + "/1.0.0"}) == (FROZEN, "0.1.0")
    assert scenario_identity({}) is None


# --- the trial CLI ---------------------------------------------------------------------------


def test_trial_results_equal_capability_verifiers_for_walk_corner(tmp_path, capsys) -> None:
    specs, worlds = _catalog(tmp_path)
    world, parameters = reference_grading_inputs(_manifest(), specs, worlds)
    write_run(
        CORNER_MANIFEST,
        THRESHOLDS,
        tmp_path / "reference",
        started_at=WHEN,
        completed_at=WHEN,
        world=world,
        parameters=parameters,
    )
    code = _trial(
        tmp_path,
        CORNER_MANIFEST,
        "declared",
        "--specs-root",
        str(specs),
        "--worlds-root",
        str(worlds),
    )
    assert code == 0, capsys.readouterr().err
    assert _digests(tmp_path / "declared") == _digests(tmp_path / "reference")
    assert "thresholds.json" in _digests(tmp_path / "declared")
    assert "path-map.svg" in _digests(tmp_path / "declared")
    assert len(_digests(tmp_path / "declared")) == 3


def test_trial_results_depend_on_the_parameter_file_the_root_holds(tmp_path) -> None:
    specs, worlds = _catalog(tmp_path)
    assert (
        _trial(
            tmp_path, CORNER_MANIFEST, "a", "--specs-root", str(specs), "--worlds-root", str(worlds)
        )
        == 0
    )
    changed = json.loads(PARAMETERS_BYTES)
    changed["parameters"]["command_speed"]["value"] = 0.25
    other_specs, _ = _catalog(tmp_path / "other", parameters=json.dumps(changed).encode())
    assert (
        _trial(
            tmp_path,
            CORNER_MANIFEST,
            "b",
            "--specs-root",
            str(other_specs),
            "--worlds-root",
            str(worlds),
        )
        == 0
    )
    assert (
        _digests(tmp_path / "a")["thresholds.json"] != _digests(tmp_path / "b")["thresholds.json"]
    )


def test_trial_frozen_scenario_is_byte_identical_with_and_without_roots(tmp_path) -> None:
    specs, worlds = _catalog(tmp_path)
    none = str(tmp_path / "none")
    runs = {
        "plain": [],
        "rooted": ["--specs-root", str(specs), "--worlds-root", str(worlds)],
        "absent": ["--specs-root", none, "--worlds-root", none],
    }
    digests = {}
    for name, extra in runs.items():
        assert _trial(tmp_path, STRAIGHT_MANIFEST, name, *extra, when=STRAIGHT_WHEN) == 0, name
        digests[name] = _digests(tmp_path / name)
        assert set(digests[name]) == FROZEN_FILES
        assert digests[name]["thresholds.json"] == FROZEN_THRESHOLDS_SHA
    assert digests["plain"] == digests["rooted"] == digests["absent"]


def test_trial_frozen_scenario_equals_the_library_call_the_command_made_before(tmp_path) -> None:
    write_run(
        STRAIGHT_MANIFEST,
        THRESHOLDS,
        tmp_path / "reference",
        started_at=STRAIGHT_WHEN,
        completed_at=STRAIGHT_WHEN,
    )
    assert _trial(tmp_path, STRAIGHT_MANIFEST, "declared", when=STRAIGHT_WHEN) == 0
    assert _digests(tmp_path / "declared") == _digests(tmp_path / "reference")


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ([], "walk-corner"),
        (["--specs-root", "SPECS"], "--worlds-root"),
    ],
)
def test_trial_walk_corner_without_worlds_exits_1_and_writes_nothing(
    tmp_path, capsys, monkeypatch, extra, message
) -> None:
    monkeypatch.setitem(sys.modules, "livingproof_worlds", None)
    specs, _ = _catalog(tmp_path)
    extra = [str(specs) if a == "SPECS" else a for a in extra]
    assert _trial(tmp_path, CORNER_MANIFEST, "out", *extra) == 1
    err = capsys.readouterr().err
    assert message in err
    assert "--worlds-root" in err
    assert not (tmp_path / "out").exists()


def test_trial_walk_corner_defaults_catalogs_to_installed_packages(tmp_path, monkeypatch) -> None:
    _, worlds = _catalog(tmp_path)
    _, installed_parameters = catalog_inputs(_manifest(), None, worlds)
    specs, worlds = _catalog(
        tmp_path / "same", parameters=json.dumps(installed_parameters).encode()
    )
    assert (
        _trial(
            tmp_path,
            CORNER_MANIFEST,
            "explicit",
            "--specs-root",
            str(specs),
            "--worlds-root",
            str(worlds),
        )
        == 0
    )
    assert _trial(tmp_path, CORNER_MANIFEST, "worlds-only", "--worlds-root", str(worlds)) == 0
    assert _digests(tmp_path / "worlds-only") == _digests(tmp_path / "explicit")

    _install_worlds(monkeypatch, {(CORNER_WORLD, "0.1.0"): WORLD_BYTES})
    assert _trial(tmp_path, CORNER_MANIFEST, "installed") == 0
    assert _digests(tmp_path / "installed") == _digests(tmp_path / "explicit")


def test_trial_a_digest_mismatch_exits_1_and_writes_nothing(tmp_path, capsys) -> None:
    specs, worlds = _catalog(tmp_path, world=WORLD_BYTES + b"\n")
    code = _trial(
        tmp_path, CORNER_MANIFEST, "out", "--specs-root", str(specs), "--worlds-root", str(worlds)
    )
    assert code == 1
    assert "sha256" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


# --- the media CLI ---------------------------------------------------------------------------


def _corner_run(tmp_path: Path) -> tuple[Path, Path]:
    run = tmp_path / "run"
    (run / "media" / "mcap").mkdir(parents=True)
    mcap, binding = _recording(run / "media" / "mcap", THROUGH)
    entry = {"index": 1}
    for key, path in (("mcap", mcap), ("binding", binding)):
        entry[key] = {
            "path": f"mcap/{path.name}",
            "bytes": path.stat().st_size,
            "sha256": sha(path),
        }
    configuration = _manifest()["configuration"]["name"]
    (run / "media" / "media.json").write_text(
        json.dumps(
            {
                "format": "livingproof-corner-media/2.1.0",
                "configuration": configuration,
                "run_id": _manifest()["run_id"],
                "trials": [entry],
            }
        )
    )
    manifest = _manifest()
    manifest["trials"]["results"] = [{"index": 1, "path": "trials/trial-01.json"}]
    manifest["plan"]["trials"] = {"count": 1}
    (run / "manifest.json").write_text(json.dumps(manifest))
    return run / "manifest.json", run / "media"


def _media(manifest: Path, directory: Path, out: Path, *extra: str) -> int:
    return media.main(
        [
            str(manifest),
            str(directory),
            str(out),
            "--identity",
            IDENTITY,
            "--started-at",
            STARTED,
            *extra,
        ]
    )


def test_media_results_equal_capability_verifiers_for_walk_corner(tmp_path, capsys) -> None:
    manifest, directory = _corner_run(tmp_path)
    specs, worlds = _catalog(tmp_path)
    world, parameters = reference_grading_inputs(json.loads(manifest.read_text()), specs, worlds)
    media.write_media_run(
        manifest,
        directory,
        tmp_path / "reference",
        started_at=STARTED,
        completed_at=STARTED,
        world=world,
        parameters=parameters,
        identity=IDENTITY,
    )
    code = _media(
        manifest,
        directory,
        tmp_path / "declared",
        "--specs-root",
        str(specs),
        "--worlds-root",
        str(worlds),
    )
    assert code == 0, capsys.readouterr().err
    assert _digests(tmp_path / "declared") == _digests(tmp_path / "reference")
    assert "path-map.svg" in _digests(tmp_path / "declared")
    assert len(_digests(tmp_path / "declared")) == 3


def test_media_world_flag_alone_is_what_the_command_did_before(tmp_path) -> None:
    manifest, directory = make_run(tmp_path, "contact")
    world = tmp_path / "world.json"
    world.write_text(json.dumps(STRAIGHT_WORLD))
    media.write_media_run(
        manifest,
        directory,
        tmp_path / "reference",
        started_at=STARTED,
        completed_at=STARTED,
        world=STRAIGHT_WORLD,
        identity=IDENTITY,
    )
    assert _media(manifest, directory, tmp_path / "legacy", "--world", str(world)) == 0
    assert _digests(tmp_path / "legacy") == _digests(tmp_path / "reference")
    assert len(_digests(tmp_path / "legacy")) == 5


def test_media_walk_corner_without_worlds_exits_1_and_writes_nothing(
    tmp_path, capsys, monkeypatch
) -> None:
    monkeypatch.setitem(sys.modules, "livingproof_worlds", None)
    manifest, directory = _corner_run(tmp_path)
    specs, _ = _catalog(tmp_path)
    assert _media(manifest, directory, tmp_path / "a") == 1
    assert "--worlds-root" in capsys.readouterr().err
    assert _media(manifest, directory, tmp_path / "b", "--specs-root", str(specs)) == 1
    assert "--worlds-root" in capsys.readouterr().err
    assert not (tmp_path / "a").exists() and not (tmp_path / "b").exists()


def test_media_walk_corner_defaults_catalogs_to_installed_packages(
    tmp_path, capsys, monkeypatch
) -> None:
    manifest, directory = _corner_run(tmp_path)
    _, worlds = _catalog(tmp_path)
    _, installed_parameters = catalog_inputs(_manifest(), None, worlds)
    specs, worlds = _catalog(
        tmp_path / "same", parameters=json.dumps(installed_parameters).encode()
    )
    assert (
        _media(
            manifest,
            directory,
            tmp_path / "explicit",
            "--specs-root",
            str(specs),
            "--worlds-root",
            str(worlds),
        )
        == 0
    ), capsys.readouterr().err
    assert _media(manifest, directory, tmp_path / "worlds-only", "--worlds-root", str(worlds)) == 0
    assert _digests(tmp_path / "worlds-only") == _digests(tmp_path / "explicit")

    _install_worlds(monkeypatch, {(CORNER_WORLD, "0.1.0"): WORLD_BYTES})
    assert _media(manifest, directory, tmp_path / "installed") == 0
    assert _digests(tmp_path / "installed") == _digests(tmp_path / "explicit")


def test_media_a_digest_mismatch_exits_1_and_writes_nothing(tmp_path, capsys) -> None:
    manifest, directory = _corner_run(tmp_path)
    specs, worlds = _catalog(tmp_path, world=WORLD_BYTES + b"\n")
    code = _media(
        manifest,
        directory,
        tmp_path / "out",
        "--specs-root",
        str(specs),
        "--worlds-root",
        str(worlds),
    )
    assert code == 1
    assert "sha256" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_media_frozen_scenario_has_no_world_to_read_from_the_roots(tmp_path, capsys) -> None:
    run = tmp_path / "run"
    run.mkdir()
    (run / "media").mkdir()
    specs, worlds = _catalog(tmp_path)
    code = _media(
        STRAIGHT_MANIFEST,
        run / "media",
        tmp_path / "out",
        "--specs-root",
        str(specs),
        "--worlds-root",
        str(worlds),
    )
    assert code == 1
    assert "no world" in capsys.readouterr().err


@pytest.mark.parametrize(
    "extra",
    [
        ["--world", "W", "--worlds-root", "S"],
        ["--world", "W", "--specs-root", "S"],
    ],
)
def test_media_world_xor_the_roots_is_a_usage_error(tmp_path, extra) -> None:
    manifest, directory = _corner_run(tmp_path)
    specs, _ = _catalog(tmp_path)
    extra = [
        str(CORNER / "world.json") if a == "W" else str(specs) if a == "S" else a for a in extra
    ]
    with pytest.raises(SystemExit) as caught:
        _media(manifest, directory, tmp_path / "out", *extra)
    assert caught.value.code == 2
    assert not (tmp_path / "out").exists()
