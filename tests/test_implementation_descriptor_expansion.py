# SPDX-License-Identifier: Apache-2.0
"""The declared commands expand the catalog-root conditionals only when a root is given.

The livingproof-evaluator contract makes {specs_root} and {worlds_root} optional: a consumer with
no checkout leaves the input out and the conditional drops. This checks the expanded argv of
both declared commands for every combination of the two roots, that the media command never
carries --world, and that the declared commands run end to end with and without the roots.
"""

from __future__ import annotations

import importlib.util
import itertools
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from test_catalog_roots import CORNER_MANIFEST, CORNER_WORLD, WORLD_BYTES, _catalog, _corner_run
from test_implementation_descriptor import (
    LIMITS,
    ROOT,
    _assert_results,
    _command,
    _descriptor,
    _expand,
)
from test_media_run import IDENTITY

ROOTS = ("specs_root", "worlds_root")
FLAGS = {"specs_root": "--specs-root", "worlds_root": "--worlds-root"}
COMBINATIONS = [
    frozenset(combo) for size in range(3) for combo in itertools.combinations(ROOTS, size)
]


def _ids(combo: frozenset) -> str:
    return "+".join(sorted(combo)) or "no-roots"


def _root_tail(combo: frozenset) -> list[str]:
    tail: list[str] = []
    for name in ROOTS:
        if name in combo:
            tail += [FLAGS[name], f"/{name}"]
    return tail


@pytest.mark.parametrize("combo", COMBINATIONS, ids=_ids)
def test_trial_argv_has_a_root_flag_only_when_that_root_is_given(combo) -> None:
    values = {"evidence_manifest": "/m.json", "result_dir": "/out"}
    values.update({name: f"/{name}" for name in combo})
    argv = _expand(_descriptor()["arguments"], values)
    assert argv == ["/m.json", "--out", "/out", *_root_tail(combo)]
    assert not any("{" in part for part in argv)


@pytest.mark.parametrize("combo", COMBINATIONS, ids=_ids)
def test_media_argv_has_a_root_flag_only_when_that_root_is_given(combo) -> None:
    values = {
        "evidence_manifest": "/m.json",
        "media_dir": "/media",
        "result_dir": "/out",
        "identity": IDENTITY,
    }
    values.update({name: f"/{name}" for name in combo})
    argv = _expand(_descriptor()["media"]["arguments"], values)
    assert argv == [
        "/m.json",
        "/media",
        "/out",
        *_root_tail(combo),
        "--identity",
        IDENTITY,
    ]
    assert "--world" not in argv
    assert not any("{" in part for part in argv)


def test_media_expands_without_a_world_input() -> None:
    values = {
        "evidence_manifest": "/m.json",
        "media_dir": "/media",
        "result_dir": "/out",
        "identity": IDENTITY,
    }
    assert "world" not in values
    _expand(_descriptor()["media"]["arguments"], values)


def _corner_with_speed(tmp_path: Path) -> Path:
    # As in the declared media test: the stored corner plan has no speed, and a recorded
    # 0.5 m/s lets time_limit resolve inside the result schema.
    run = tmp_path / "corner-run"
    shutil.copytree(CORNER_MANIFEST.parent, run)
    manifest = run / CORNER_MANIFEST.name
    recorded = json.loads(manifest.read_text(encoding="utf-8"))
    recorded["plan"]["command_speed"] = 0.5
    manifest.write_text(json.dumps(recorded), encoding="utf-8")
    return manifest


def test_the_declared_trial_command_with_both_roots_grades_walk_corner(tmp_path: Path) -> None:
    manifest = _corner_with_speed(tmp_path)
    specs, worlds = _catalog(tmp_path)
    thresholds = tmp_path / "thresholds.json"
    thresholds.write_text(json.dumps(LIMITS), encoding="utf-8")
    out = tmp_path / "out"
    descriptor = _descriptor()
    proc = _command(
        descriptor["entrypoint"]["module"],
        descriptor["arguments"],
        {
            "evidence_manifest": str(manifest),
            "thresholds": str(thresholds),
            "result_dir": str(out),
            "specs_root": str(specs),
            "worlds_root": str(worlds),
        },
    )
    assert proc.returncode == 0, proc.stderr
    _assert_results(out)


def test_the_declared_media_command_with_worlds_root_grades_walk_corner(tmp_path: Path) -> None:
    proc, out = _corner_media(tmp_path, ("worlds_root",))
    assert proc.returncode == 0, proc.stderr
    assert _descriptor()["exit_codes"]["0"] == "result"
    _assert_results(out)


@pytest.mark.parametrize("given", [("specs_root",), ()], ids=_ids)
def test_the_declared_media_command_without_worlds_root_uses_installed_or_refuses(
    tmp_path: Path, given
) -> None:
    proc, out = _corner_media(tmp_path, given)
    if importlib.util.find_spec("livingproof_worlds") is None:
        assert proc.returncode == 1, proc.stderr
        assert "--worlds-root" in proc.stderr
        assert _descriptor()["exit_codes"]["1"] == "refused"
        assert not (out.exists() and any(out.rglob("*.json")))
    else:
        assert proc.returncode == 0, proc.stderr
        assert _descriptor()["exit_codes"]["0"] == "result"
        _assert_results(out)


def test_the_declared_media_command_with_no_roots_grades_with_installed_worlds(
    tmp_path: Path,
) -> None:
    pkg_root = tmp_path / "pkg"
    pkg_dir = pkg_root / "livingproof_worlds"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "__init__.py").write_text(
        "class UnknownWorldError(LookupError):\n"
        "    pass\n\n"
        f"_WORLD = {WORLD_BYTES!r}\n\n"
        "def world_bytes(world_id: str, version: str) -> bytes:\n"
        f"    if (world_id, version) == ({CORNER_WORLD!r}, '0.1.0'):\n"
        "        return _WORLD\n"
        "    raise UnknownWorldError(f'{world_id}@{version}')\n",
        encoding="utf-8",
    )
    manifest, media_dir = _corner_run(tmp_path)
    out = tmp_path / "out"
    descriptor = _descriptor()
    values = {
        "evidence_manifest": str(manifest),
        "media_dir": str(media_dir),
        "result_dir": str(out),
        "identity": IDENTITY,
    }
    argv = _expand(descriptor["media"]["arguments"], values)
    env = os.environ.copy()
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = f"{pkg_root}{os.pathsep}{existing}" if existing else str(pkg_root)
    proc = subprocess.run(
        [sys.executable, "-m", descriptor["media"]["module"], *argv],
        cwd=ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert descriptor["exit_codes"]["0"] == "result"
    _assert_results(out)


def _corner_media(tmp_path: Path, given: tuple[str, ...]):
    manifest, media_dir = _corner_run(tmp_path)
    specs, worlds = _catalog(tmp_path)
    roots = {"specs_root": str(specs), "worlds_root": str(worlds)}
    out = tmp_path / "out"
    values = {
        "evidence_manifest": str(manifest),
        "media_dir": str(media_dir),
        "result_dir": str(out),
        "identity": IDENTITY,
    }
    values.update({name: roots[name] for name in given})
    descriptor = _descriptor()
    return _command(descriptor["media"]["module"], descriptor["media"]["arguments"], values), out
