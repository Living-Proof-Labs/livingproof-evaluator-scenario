# SPDX-License-Identifier: Apache-2.0
"""The declared commands expand the catalog-root conditionals only when a root is given.

livingproof-evaluator v1.13.0 makes {specs_root} and {worlds_root} optional: a consumer with
no checkout leaves the input out and the conditional drops. This checks the expanded argv of
both declared commands for every combination of the two roots, that the media command never
carries --world, and that the declared commands run end to end with and without the roots.
"""

from __future__ import annotations

import itertools
import json
import shutil
from pathlib import Path

import pytest
from test_catalog_roots import CORNER_MANIFEST, _catalog, _corner_run
from test_implementation_descriptor import (
    LIMITS,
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
    values = {"evidence_manifest": "/m.json", "thresholds": "/t.json", "result_dir": "/out"}
    values.update({name: f"/{name}" for name in combo})
    argv = _expand(_descriptor()["arguments"], values)
    assert argv == ["/m.json", "--thresholds", "/t.json", "--out", "/out", *_root_tail(combo)]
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
    # 0.5 m/s lets time_limit resolve inside the v1.0.0 result schema this suite pins.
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


@pytest.mark.parametrize("given", [("specs_root",), ("worlds_root",)], ids=_ids)
def test_the_declared_media_command_with_one_root_refuses_walk_corner(
    tmp_path: Path, given
) -> None:
    proc, out = _corner_media(tmp_path, given)
    assert proc.returncode == 1, proc.stderr
    assert _descriptor()["exit_codes"]["1"] == "refused"
    assert not (out.exists() and any(out.rglob("*.json")))


def test_the_declared_media_command_with_no_roots_is_a_usage_error(tmp_path: Path) -> None:
    # A consumer runs the media command only with a world document, and with --world gone
    # from the descriptor that is the world inside {worlds_root}. Run without any root, the
    # CLI stops at argparse (exit 2), which the descriptor does not map, so it is a failure.
    proc, out = _corner_media(tmp_path, ())
    assert proc.returncode == 2, proc.stderr
    assert "give --worlds-root and --specs-root, or --world" in proc.stderr
    assert "2" not in _descriptor()["exit_codes"]
    assert not (out.exists() and any(out.rglob("*.json")))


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
