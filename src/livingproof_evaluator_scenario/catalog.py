# SPDX-License-Identifier: Apache-2.0
"""The world and parameters a world-graded scenario is graded with, read from catalog checkouts.

The run manifest's lock names the scenario (``walk-corner@0.1.0``) and the world (id, version and
sha256). The files are not in the manifest. They live in two checkouts a caller supplies:

* ``--specs-root``: a robot-capability-specs checkout, holding
  ``specs/scenarios/<id>/parameters.json``;
* ``--worlds-root``: a livingproof-worlds checkout, holding ``worlds/<id>/<version>/world.json``.

``catalog_inputs`` is the one place that reads the lock. It does what capability-verifier's
``grading_inputs`` does: the frozen straight-route scenario (and evidence that names no scenario) has
no world, so it returns ``(None, None)`` and the vendored parameters apply. Only its first
revision is frozen; a later revision of that scenario names its world and takes the catalog path. Any other scenario needs both
roots, the parameter file for that scenario and revision, and the world whose sha256 the lock
recorded. Anything else raises ``EvaluationError``, so a lock whose shape changes fails loudly
instead of grading on a default.
"""

from __future__ import annotations

import hashlib
import json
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


def _root(path: Path | None, flag: str, scenario: str) -> Path:
    if path is None:
        raise EvaluationError(
            f"{scenario} is graded on its world and parameter files, so {flag} is required."
        )
    if not Path(path).is_dir():
        raise EvaluationError(f"{flag} {path} is not a directory.")
    return Path(path)


def _json(path: Path, what: str) -> tuple[bytes, dict]:
    if not path.is_file():
        raise EvaluationError(f"{what} is not in the checkout: {path} does not exist.")
    raw = path.read_bytes()
    try:
        document = json.loads(raw)
    except ValueError as exc:
        raise EvaluationError(f"{what} {path} is not JSON: {exc}.") from None
    if not isinstance(document, dict):
        raise EvaluationError(f"{what} {path} is not a JSON object.")
    return raw, document


def catalog_inputs(
    manifest: dict, specs_root: Path | None, worlds_root: Path | None
) -> tuple[dict | None, dict | None]:
    """``(world, parameters)`` for the evaluator, or ``(None, None)`` for the frozen scenario."""
    identity = scenario_identity(manifest) if isinstance(manifest, dict) else None
    if identity is None or is_frozen_revision(*identity):
        return None, None
    name, revision = identity
    scenario = f"{name}@{revision}"
    specs = _root(specs_root, "--specs-root", scenario)
    worlds = _root(worlds_root, "--worlds-root", scenario)

    locked = _dict(_dict(_dict(manifest.get("lock")).get("content")).get("world"))
    # A run the verifier recorded has no lock: its ``world`` carries the id, version and sha256.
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

    path = specs / "specs" / "scenarios" / name / "parameters.json"
    _, parameters = _json(path, f"the parameter file for {scenario}")
    got = _dict(parameters.get("scenario"))
    if (got.get("id"), got.get("revision")) != (name, revision):
        raise EvaluationError(
            f"parameter file {path} names {got.get('id')}@{got.get('revision')}, not {scenario}."
        )

    path = worlds / "worlds" / str(named["id"]) / str(named["version"]) / "world.json"
    raw, world = _json(path, f"world {named['id']} {named['version']}")
    actual = hashlib.sha256(raw).hexdigest()
    if actual != digest:
        raise EvaluationError(
            f"world {named['id']} {named['version']} in the run lock has sha256 {digest}, "
            f"not the worlds checkout's {actual}."
        )
    return world, parameters
