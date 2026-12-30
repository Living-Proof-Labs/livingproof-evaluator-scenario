# SPDX-License-Identifier: Apache-2.0
"""The world and parameters a world-graded scenario is graded with.

livingproof-verifier records the scenario spec and the world document it ran as copies in the
run folder: scenario/parameters.json and world/world.json, beside the evidence-manifest/
directory that holds the evidence manifest. A run that has those copies is graded from them
only, for built-in and customer-supplied scenarios alike. The world copy's sha256 must be the
world.sha256 the manifest records, and the scenario copy's sha256 must be the scenario.sha256
recorded in the run's run.json (or scenario_spec.sha256 in the evidence manifest, when a
verifier records it there). A missing, altered or mismatched copy raises EvaluationError; no
other copy is used instead.

A run recorded before the verifier copied those files has no copies. It is graded from the
installed livingproof-scenario-parameters and livingproof-worlds packages, which are delivered
files. The old --specs-root and --worlds-root checkout roots are still accepted on the command
line, so existing callers keep working, but they are ignored.

The frozen straight-route scenario (and evidence that names no scenario) has no world, so
catalog_inputs returns (None, None) and the vendored parameters apply. Only its first revision
is frozen; a later revision of that scenario names its world and takes the catalog path.
"""

from __future__ import annotations

import hashlib
import importlib
import json
from importlib import resources
from pathlib import Path

from livingproof_evaluator_scenario.compat import frozen_scenario_for, is_frozen_revision
from livingproof_evaluator_scenario.errors import EvaluationError


def _dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def scenario_identity(manifest: dict) -> tuple[str, str] | None:
    """``(id, revision)`` from the plan, the lock, the recorded run's ``scenario``, or a frozen format.

    livingproof-verifier records the scenario reference as the manifest's top-level ``scenario``.
    """
    texts: list[str] = []
    plan_scenario = _dict(manifest.get("plan")).get("scenario")
    if isinstance(plan_scenario, str):
        texts.append(plan_scenario)
    lock_scenario = _dict(_dict(manifest.get("lock")).get("content")).get("scenario")
    if isinstance(lock_scenario, str):
        texts.append(lock_scenario)
    recorded_scenario = manifest.get("scenario")
    if isinstance(recorded_scenario, str):
        texts.append(recorded_scenario)
    frozen = frozen_scenario_for(manifest.get("format"))
    if not texts and frozen is not None:
        texts.append(frozen)
    if not texts or "@" not in texts[0]:
        return None
    name, revision = texts[0].split("@", 1)
    if not name or not revision:
        return None
    return name, revision


def _parse_json_object(raw: bytes, what: str, location: str) -> dict:
    try:
        document = json.loads(raw)
    except ValueError as exc:
        raise EvaluationError(f"{what} {location} is not JSON: {exc}.") from None
    if not isinstance(document, dict):
        raise EvaluationError(f"{what} {location} is not a JSON object.")
    return document


def _json(path: Path, what: str) -> tuple[bytes, dict]:
    if not path.is_file():
        raise EvaluationError(f"{what} is not in the checkout: {path} does not exist.")
    raw = path.read_bytes()
    return raw, _parse_json_object(raw, what, str(path))


def _installed_parameters(name: str, revision: str, scenario: str) -> dict:
    if "/" in name or "\\" in name or name in ("", ".", ".."):
        raise EvaluationError(f"invalid scenario name {name!r} for {scenario}.")
    try:
        root = resources.files("livingproof_scenario_parameters")
    except ModuleNotFoundError:
        raise EvaluationError(
            f"{scenario} is graded on its world and parameter files, and neither a recorded "
            "scenario copy nor the livingproof-scenario-parameters package is available."
        ) from None
    resource = root.joinpath("scenarios", name, "parameters.json")
    if not resource.is_file():
        raise EvaluationError(
            f"the parameter file for {scenario} is not in the installed "
            "livingproof-scenario-parameters package, and the run records no scenario copy."
        )
    try:
        raw = resource.read_bytes()
    except OSError as exc:
        raise EvaluationError(
            f"cannot read installed parameter file for {scenario}: {exc}."
        ) from None
    parameters = _parse_json_object(
        raw, f"the parameter file for {scenario}", "in livingproof-scenario-parameters"
    )
    got = _dict(parameters.get("scenario"))
    if (got.get("id"), got.get("revision")) != (name, revision):
        raise EvaluationError(
            f"installed parameter file for {name} names "
            f"{got.get('id')}@{got.get('revision')}, not {scenario}."
        )
    return parameters


def _installed_world(world_id: str, world_version: str, scenario: str) -> tuple[bytes, dict]:
    try:
        worlds_pkg = importlib.import_module("livingproof_worlds")
    except ModuleNotFoundError:
        raise EvaluationError(
            f"{scenario} is graded on its world and parameter files, and neither a recorded "
            "world copy nor the livingproof-worlds package is available."
        ) from None
    try:
        raw = worlds_pkg.world_bytes(world_id, world_version)
    except LookupError as exc:
        raise EvaluationError(
            f"world {world_id} {world_version} is not in the installed livingproof-worlds "
            f"package, and the run records no world copy: {exc}."
        ) from None
    except OSError as exc:
        raise EvaluationError(
            f"cannot read installed world {world_id} {world_version}: {exc}."
        ) from None
    world = _parse_json_object(raw, f"world {world_id} {world_version}", "in livingproof-worlds")
    return raw, world


SCENARIO_COPY = ("scenario", "parameters.json")
WORLD_COPY = ("world", "world.json")


def _run_roots(manifest_path: Path) -> list[Path]:
    """Where the verifier puts a run's recorded copies, relative to its evidence manifest.

    The verifier writes the evidence manifest as ``evidence-manifest/manifest.json`` in the run
    folder, and the copies as ``scenario/parameters.json`` and ``world/world.json`` in that run
    folder. A manifest kept directly in the run folder is also accepted.
    """
    parent = Path(manifest_path).resolve().parent
    roots = []
    if parent.name == "evidence-manifest":
        roots.append(parent.parent)
    roots.append(parent)
    return roots


def _recorded_root(manifest_path: Path | None) -> Path | None:
    """The run folder holding recorded copies, or ``None`` for a run that predates them."""
    if manifest_path is None:
        return None
    for root in _run_roots(manifest_path):
        if (root / SCENARIO_COPY[0]).exists() or (root / WORLD_COPY[0]).exists():
            return root
    return None


def _read_copy(path: Path, what: str) -> tuple[bytes, dict]:
    if not path.is_file():
        raise EvaluationError(
            f"ERROR: the recorded {what} {path} is missing. This run records its scenario and "
            "world copies, so it is not graded from another copy."
        )
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise EvaluationError(f"ERROR: cannot read the recorded {what} {path}: {exc}.") from None
    return raw, _parse_json_object(raw, f"the recorded {what}", str(path))


def _expected_scenario_sha256(manifest: dict, root: Path) -> str | None:
    """The sha256 of the scenario spec the verifier ran, when the run records it.

    ``run.json`` records it as ``scenario.sha256`` once the run is stored. While the verifier is
    grading, ``run.json`` is not written yet, so the same value recorded in the evidence manifest
    (``scenario_spec.sha256``) is honoured too.
    """
    stated = _dict(manifest.get("scenario_spec")).get("sha256")
    if isinstance(stated, str) and stated:
        return stated
    run_json = root / "run.json"
    if run_json.is_file():
        try:
            stored = json.loads(run_json.read_bytes())
        except (OSError, ValueError) as exc:
            raise EvaluationError(f"ERROR: cannot read {run_json}: {exc}.") from None
        stated = _dict(_dict(stored).get("scenario")).get("sha256")
        if isinstance(stated, str) and stated:
            return stated
    return None


def _check_sha256(raw: bytes, expected: str, what: str, path: Path) -> None:
    actual = hashlib.sha256(raw).hexdigest()
    if actual != expected:
        raise EvaluationError(
            f"ERROR: the recorded {what} {path} has sha256 {actual}, not {expected}, the sha256 "
            "the verifier recorded for the file it ran. It is not graded from another copy."
        )


def recorded_inputs(
    manifest: dict,
    *,
    scenario_path: Path,
    world_path: Path,
    scenario_sha256: str | None,
    root: Path | None = None,
) -> tuple[dict | None, dict | None]:
    """``(world, parameters)`` read from the copies the verifier recorded for this run."""
    identity = scenario_identity(manifest)
    if identity is None or is_frozen_revision(*identity):
        return None, None
    name, revision = identity
    scenario = f"{name}@{revision}"

    raw, parameters = _read_copy(scenario_path, "scenario spec")
    got = _dict(parameters.get("scenario"))
    if (got.get("id"), got.get("revision")) != (name, revision):
        raise EvaluationError(
            f"ERROR: the recorded scenario spec {scenario_path} names "
            f"{got.get('id')}@{got.get('revision')}, not {scenario}."
        )
    if scenario_sha256 is None and root is not None:
        scenario_sha256 = _expected_scenario_sha256(manifest, root)
    # A run graded while the verifier writes it has no run.json yet. Its scenario copy is then
    # checked against scenario_spec.sha256 when the evidence manifest records it; a stored run
    # is checked against run.json. Without either, the copy is still the one graded.
    if scenario_sha256 is not None:
        _check_sha256(raw, scenario_sha256, "scenario spec", scenario_path)

    world_raw, world = _read_copy(world_path, "world")
    locked = _dict(_dict(_dict(manifest.get("lock")).get("content")).get("world"))
    digest = locked.get("sha256") or _dict(manifest.get("world")).get("sha256")
    if not isinstance(digest, str) or not digest:
        raise EvaluationError(
            "manifest field 'lock.content.world.sha256' (or 'world.sha256') is missing."
        )
    named = _dict(manifest.get("world"))
    if "id" in named and "version" in named:
        own_id = world.get("id")
        own_version = world.get("content_version")
        if own_id is not None and str(own_id) != str(named["id"]):
            raise EvaluationError(
                f"ERROR: the recorded world {world_path} is {own_id}, not {named['id']}."
            )
        if own_version is not None and str(own_version) != str(named["version"]):
            raise EvaluationError(
                f"ERROR: the recorded world {world_path} is version {own_version}, "
                f"not {named['version']}."
            )
    _check_sha256(world_raw, digest, "world", world_path)
    return world, parameters


def _live_recorded(recorded: object) -> tuple[Path, Path, str | None] | None:
    """The recorded copies a live ``begin`` message names, if the verifier sent them."""
    if not isinstance(recorded, dict):
        return None
    scenario = _dict(recorded.get("scenario"))
    world = _dict(recorded.get("world"))
    scenario_path = scenario.get("path")
    world_path = world.get("path")
    if not isinstance(scenario_path, str) or not isinstance(world_path, str):
        raise EvaluationError(
            "ERROR: live begin recorded_inputs must name the recorded scenario and world copy paths."
        )
    digest = scenario.get("sha256")
    return Path(scenario_path), Path(world_path), digest if isinstance(digest, str) else None


def catalog_inputs(
    manifest: dict,
    specs_root: Path | None = None,
    worlds_root: Path | None = None,
    *,
    manifest_path: Path | None = None,
    recorded: object = None,
) -> tuple[dict | None, dict | None]:
    """``(world, parameters)`` for the evaluator, or ``(None, None)`` for the frozen scenario.

    A run that records its scenario and world copies is graded from those copies only.
    ``specs_root`` and ``worlds_root`` are accepted for callers that still pass the old
    checkout roots, and ignored.
    """
    del specs_root, worlds_root
    identity = scenario_identity(manifest) if isinstance(manifest, dict) else None
    if identity is None or is_frozen_revision(*identity):
        return None, None

    live = _live_recorded(recorded)
    if live is not None:
        scenario_path, world_path, digest = live
        return recorded_inputs(
            manifest,
            scenario_path=scenario_path,
            world_path=world_path,
            scenario_sha256=digest,
        )

    root = _recorded_root(manifest_path)
    if root is not None:
        return recorded_inputs(
            manifest,
            scenario_path=root.joinpath(*SCENARIO_COPY),
            world_path=root.joinpath(*WORLD_COPY),
            scenario_sha256=None,
            root=root,
        )

    return _installed_inputs(manifest, identity)


def _installed_inputs(manifest: dict, identity: tuple[str, str]) -> tuple[dict | None, dict | None]:
    """Compatibility for runs recorded before the verifier copied scenario and world into the run.

    Reads the installed ``livingproof-scenario-parameters`` and ``livingproof-worlds`` packages,
    which are delivered files, never a repository checkout.
    """
    name, revision = identity
    scenario = f"{name}@{revision}"

    locked = _dict(_dict(_dict(manifest.get("lock")).get("content")).get("world"))
    digest = locked.get("sha256") or _dict(manifest.get("world")).get("sha256")
    if not isinstance(digest, str) or not digest:
        raise EvaluationError(
            "manifest field 'lock.content.world.sha256' (or 'world.sha256') is missing."
        )
    named = manifest.get("world")
    if not isinstance(named, dict) or "id" not in named or "version" not in named:
        raise EvaluationError(
            "manifest field 'world' has no id and version to look the world up by."
        )

    parameters = _installed_parameters(name, revision, scenario)
    world_id = str(named["id"])
    world_version = str(named["version"])
    raw, world = _installed_world(world_id, world_version, scenario)
    actual = hashlib.sha256(raw).hexdigest()
    if actual != digest:
        raise EvaluationError(
            f"world {world_id} {world_version} in the run lock has sha256 {digest}, "
            f"not the installed livingproof-worlds package's {actual}."
        )
    return world, parameters
