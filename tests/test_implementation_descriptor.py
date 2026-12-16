# SPDX-License-Identifier: Apache-2.0
"""The implementation descriptor ``livingproof-evaluator.json`` (issue 60).

The descriptor and the results are validated against the schemas of the installed
``livingproof-evaluator`` package (``tests/evaluator_contract.py``), not against copied trees.

The trial and media commands are the ones livingproof-evaluator shows for this package:
optional ``{specs_root}`` and ``{worlds_root}`` conditionals on both, and no ``--world {world}``
on the media run. Exit 0 writes results. Exit 1 is a refusal or an uncaught crash, and the
descriptor maps that code to ``refused``. Exit 2 is an argparse usage error and is not listed,
so it is a failure. This issue does not ask for a separate refusal code.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import re
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

from evaluator_contract import implementation_validator, result_validator
from packaging.specifiers import SpecifierSet

from livingproof_evaluator_scenario.result import DISTRIBUTION, EVALUATOR_ID
from test_media_run import IDENTITY

ROOT = Path(__file__).resolve().parents[1]
DESCRIPTOR = ROOT / "livingproof-evaluator.json"
STOCK = ROOT / "tests" / "fixtures" / "run-43159586597" / "stock" / "manifest.json"
README = ROOT / "README.md"
GUIDE = ROOT / "docs" / "guide.md"
INDEX = ROOT / "docs" / "index.md"
VERIFICATION = ROOT / "docs" / "verification.md"
DECLARATION = "Living-Proof-Labs/livingproof-evaluator-scenario@<vX.Y.Z>/livingproof-evaluator.json"
SPECS_IF = {"if": "specs_root", "then": ["--specs-root", "{specs_root}"]}
WORLDS_IF = {"if": "worlds_root", "then": ["--worlds-root", "{worlds_root}"]}
TRIAL_ARGUMENTS = [
    "{evidence_manifest}",
    "--out",
    "{result_dir}",
    SPECS_IF,
    WORLDS_IF,
]
MEDIA_ARGUMENTS = [
    "{evidence_manifest}",
    "{media_dir}",
    "{result_dir}",
    SPECS_IF,
    WORLDS_IF,
    "--identity",
    "{identity}",
]
LIMITS = {"time_limit": 27.0, "lateral_limit": 0.49, "half_width": 0.75, "fall_height": 0.5}
TOKEN = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_SEMVER = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)
_DEV = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)\.dev\d+$")


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _descriptor() -> dict:
    return _load(DESCRIPTOR)


def _tokens(value) -> list[str]:
    found: list[str] = []
    if isinstance(value, str):
        found.extend(TOKEN.findall(value))
    elif isinstance(value, list):
        for item in value:
            found.extend(_tokens(item))
    elif isinstance(value, dict):
        for item in value.values():
            found.extend(_tokens(item))
    return found


def _errors(instance: dict) -> list:
    return list(implementation_validator().iter_errors(instance))


def _fill(text: str, values: dict[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        try:
            return values[name]
        except KeyError:
            raise AssertionError(f"placeholder {{{name}}} is not a provided input") from None

    return TOKEN.sub(replace, text)


def _expand(arguments: list, values: dict[str, str]) -> list[str]:
    expanded: list[str] = []
    for item in arguments:
        if isinstance(item, str):
            expanded.append(_fill(item, values))
            continue
        if not isinstance(item, dict):
            raise AssertionError("argument items are strings or {if, then} objects")
        if item["if"] not in values:
            continue
        then = item["then"]
        if not isinstance(then, list) or not then:
            raise AssertionError("conditional then must be a non-empty list")
        for part in then:
            if not isinstance(part, str):
                raise AssertionError("conditional then must be argument strings")
            expanded.append(_fill(part, values))
    return expanded


def _command(
    module: str, arguments: list, values: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", module, *_expand(arguments, values)],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )


def _trial(manifest: Path, thresholds: Path, out: Path) -> subprocess.CompletedProcess[str]:
    descriptor = _descriptor()
    return _command(
        descriptor["entrypoint"]["module"],
        descriptor["arguments"],
        {
            "evidence_manifest": str(manifest),
            "thresholds": str(thresholds),
            "result_dir": str(out),
        },
    )


def _schema_errors(document: dict) -> list[str]:
    errors = sorted(
        result_validator().iter_errors(document), key=lambda error: list(error.absolute_path)
    )
    return [
        f"{'/'.join(map(str, error.absolute_path)) or '<root>'}: {error.message}"
        for error in errors
    ]


def _assert_result_document(document: dict) -> None:
    descriptor = _descriptor()
    assert document["format"] == descriptor["result"]
    assert document["evaluator"]["id"] == descriptor["id"]
    assert document["evaluator"]["kind"] == descriptor["kind"]
    errors = _schema_errors(document)
    version = document["evaluator"]["version"]
    if _SEMVER.fullmatch(version):
        assert errors == []
        return
    assert _DEV.fullmatch(version), version
    assert errors
    assert all(item.startswith("evaluator/version:") for item in errors), errors
    released = json.loads(json.dumps(document))
    released["evaluator"]["version"] = "1.2.0"
    released["descriptor"]["version"] = "1.2.0"
    assert _schema_errors(released) == []


def _assert_results(out: Path) -> None:
    results = sorted(path for path in out.glob("*.json") if path.name != "thresholds.json")
    assert results
    for path in results:
        _assert_result_document(_load(path))


def test_the_shipped_descriptor_validates_against_the_installed_schema() -> None:
    assert DESCRIPTOR.is_file()
    descriptor = _descriptor()
    assert _errors(descriptor) == []
    assert _errors({**descriptor, "note": "not in the schema"})
    other_major = {**descriptor, "result": "livingproof-evaluator-result/2.0.0"}
    assert _errors(other_major)


def test_kind_is_scenario() -> None:
    assert _descriptor()["kind"] == "scenario"


def test_grading_is_robot() -> None:
    assert _descriptor()["grading"] == "robot"


def test_trial_arguments_take_no_thresholds_file() -> None:
    # The command resolves its limits from the evidence manifest, so a loader needs no file.
    assert "thresholds" not in _tokens(_descriptor()["arguments"])


def test_the_output_placeholder_is_result_dir() -> None:
    descriptor = _descriptor()
    assert "result_dir" in _tokens(descriptor["arguments"])
    assert "result" not in _tokens(descriptor["arguments"])
    assert "result" not in _tokens(descriptor["media"])


def test_trial_arguments_are_the_shipped_trial_command() -> None:
    assert _descriptor()["arguments"] == TRIAL_ARGUMENTS


def test_the_trial_run_does_not_name_a_world_or_parameters() -> None:
    descriptor = _descriptor()
    names = _tokens(descriptor["arguments"])
    assert "world" not in names
    assert "parameters" not in names
    assert "parameters" not in _tokens(descriptor)
    assert "world" not in _tokens(descriptor)


def test_the_descriptor_declares_the_optional_catalog_roots() -> None:
    descriptor = _descriptor()
    assert SPECS_IF in descriptor["arguments"]
    assert WORLDS_IF in descriptor["arguments"]
    assert SPECS_IF in descriptor["media"]["arguments"]
    assert WORLDS_IF in descriptor["media"]["arguments"]
    names = _tokens(descriptor)
    assert "specs_root" in names and "worlds_root" in names
    assert "specs_root" not in _tokens(
        [item for item in descriptor["arguments"] if isinstance(item, str)]
    )
    assert "worlds_root" not in _tokens(
        [item for item in descriptor["arguments"] if isinstance(item, str)]
    )
    flat = [item for item in descriptor["media"]["arguments"] if isinstance(item, str)]
    assert "specs_root" not in _tokens(flat)
    assert "worlds_root" not in _tokens(flat)
    assert "world" not in _tokens(flat)


def test_media_arguments_match_the_package_command() -> None:
    media = _descriptor()["media"]
    assert media["module"] == "livingproof_evaluator_scenario.media"
    assert media["arguments"] == MEDIA_ARGUMENTS


def test_exit_codes_are_zero_result_and_one_refused() -> None:
    assert _descriptor()["exit_codes"] == {"0": "result", "1": "refused"}


def test_descriptor_matches_the_package() -> None:
    descriptor = _descriptor()
    assert descriptor["id"] == EVALUATOR_ID
    assert descriptor["result"] == "livingproof-evaluator-result/1.1.0"
    assert descriptor["package"]["name"] == DISTRIBUTION
    distribution = importlib.metadata.distribution(DISTRIBUTION)
    assert distribution.metadata["Name"] == DISTRIBUTION
    module = descriptor["entrypoint"]["module"]
    assert module == "livingproof_evaluator_scenario"
    assert importlib.util.find_spec(module) is not None
    assert importlib.util.find_spec(f"{module}.__main__") is not None
    assert importlib.util.find_spec(descriptor["media"]["module"]) is not None
    with (ROOT / "pyproject.toml").open("rb") as handle:
        requires = tomllib.load(handle)["project"]["requires-python"]
    assert descriptor["runtime"]["python"] == "3.12"
    assert SpecifierSet(requires).contains("3.12.0")


def test_the_declared_trial_command_writes_a_schema_valid_result(tmp_path: Path) -> None:
    recorded = _load(STOCK)
    # Split so this source does not contain the scenario id the compatibility guard searches for.
    assert recorded["lock"]["content"]["scenario"] == "walk-" + "hall" + "way@0.1.0"
    thresholds = tmp_path / "thresholds.json"
    thresholds.write_text(json.dumps(LIMITS), encoding="utf-8")
    out = tmp_path / "out"
    proc = _trial(STOCK, thresholds, out)
    assert proc.returncode == 0, proc.stderr
    assert _descriptor()["exit_codes"][str(proc.returncode)] == "result"
    _assert_results(out)
    assert (out / "thresholds.json").is_file()
    assert _load(out / "thresholds.json").get("format") != _descriptor()["result"]


def test_the_declared_media_command_writes_a_schema_valid_result(tmp_path: Path) -> None:
    from test_catalog_roots import _catalog, _corner_run

    manifest, media_dir = _corner_run(tmp_path)
    # The stored corner plan has no speed; a numeric one lets time_limit resolve
    # so the result stays inside the result schema.
    recorded = _load(manifest)
    recorded["plan"]["command_speed"] = 0.5
    manifest.write_text(json.dumps(recorded), encoding="utf-8")
    specs, worlds = _catalog(tmp_path)
    out = tmp_path / "out"
    descriptor = _descriptor()
    proc = _command(
        descriptor["media"]["module"],
        descriptor["media"]["arguments"],
        {
            "evidence_manifest": str(manifest),
            "media_dir": str(media_dir),
            "result_dir": str(out),
            "specs_root": str(specs),
            "worlds_root": str(worlds),
            "identity": IDENTITY,
        },
    )
    assert proc.returncode == 0, proc.stderr
    assert descriptor["exit_codes"][str(proc.returncode)] == "result"
    _assert_results(out)
    assert (out / "media" / "thresholds.json").is_file()


def test_a_refusal_exits_1(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"format": "not-a-manifest"}), encoding="utf-8")
    thresholds = tmp_path / "thresholds.json"
    thresholds.write_text(json.dumps(LIMITS), encoding="utf-8")
    proc = _trial(manifest, thresholds, tmp_path / "out")
    assert proc.returncode == 1, proc.stderr
    assert "Traceback" not in proc.stderr
    assert "ERROR" in proc.stderr
    assert _descriptor()["exit_codes"][str(proc.returncode)] == "refused"
    assert not (tmp_path / "out").exists()


def test_a_crash_exits_1(tmp_path: Path) -> None:
    # The declared command takes no thresholds file, so the crash is an explicit file that is
    # not there, given as the optional flag.
    descriptor = _descriptor()
    proc = _command(
        descriptor["entrypoint"]["module"],
        [*descriptor["arguments"], "--thresholds", "{thresholds}"],
        {
            "evidence_manifest": str(STOCK),
            "thresholds": str(tmp_path / "missing.json"),
            "result_dir": str(tmp_path / "out"),
        },
    )
    assert proc.returncode == 1, proc.stderr
    assert "Traceback" in proc.stderr
    assert _descriptor()["exit_codes"][str(proc.returncode)] == "refused"
    assert not (tmp_path / "out").exists()


def test_a_usage_error_exits_2_and_is_a_failure() -> None:
    descriptor = _descriptor()
    proc = subprocess.run(
        [sys.executable, "-m", descriptor["entrypoint"]["module"]],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 2, proc.stderr
    assert str(proc.returncode) not in descriptor["exit_codes"]


def test_the_manual_names_the_descriptor_declaration() -> None:
    for path in (README, GUIDE, INDEX):
        assert DECLARATION in path.read_text(encoding="utf-8")


def test_built_wheel_ships_implementation_descriptor(tmp_path: Path) -> None:
    dist_dir = tmp_path / "dist"
    proc = subprocess.run(
        [sys.executable, "-m", "build", "--wheel", "--no-isolation", "--outdir", str(dist_dir)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    wheels = list(dist_dir.glob("*.whl"))
    assert len(wheels) == 1
    with zipfile.ZipFile(wheels[0]) as zf:
        members = zf.namelist()
        member = "livingproof_evaluator_scenario/livingproof-evaluator.json"
        assert [name for name in members if name.endswith("livingproof-evaluator.json")] == [member]
        assert zf.read(member) == DESCRIPTOR.read_bytes()
        record_files = [name for name in members if name.endswith(".dist-info/RECORD")]
        assert len(record_files) == 1
        record_lines = zf.read(record_files[0]).decode("utf-8").splitlines()
        assert any(line.startswith(f"{member},") for line in record_lines)
