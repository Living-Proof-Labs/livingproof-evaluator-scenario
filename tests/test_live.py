# SPDX-License-Identifier: Apache-2.0
"""Live streaming evaluator tests for livingproof-evaluator-live/1 (verifier#138)."""

from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
from evaluator_contract import implementation_validator, result_validator
from test_catalog_roots import CORNER_WORLD, THROUGH, WORLD_BYTES, _catalog
from test_implementation_descriptor import DESCRIPTOR, ROOT, _descriptor, _expand

from livingproof_evaluator_scenario import __main__ as cli
from livingproof_evaluator_scenario.compat import parameters_document
from livingproof_evaluator_scenario.live import LIVE_PROTOCOL

FIX = ROOT / "tests" / "fixtures" / "verifier-run"
WHEN = "2026-12-20T09:00:00Z"
BY_RULE = {c["fail_when"]: c["evaluator"] for c in parameters_document()["checks"]}
EXIT = BY_RULE["absent-or-greater-than-limit"]
LATERAL = BY_RULE["greater-than-limit"]
WALL = BY_RULE["not-empty"]
FALL = BY_RULE["less-than-limit"]
UNKNOWN_WORLD = "0" * 64


def _load_fixture(name: str) -> tuple[dict, dict]:
    manifest = json.loads((FIX / name / "manifest.json").read_text(encoding="utf-8"))
    trial_doc = json.loads((FIX / name / manifest["trial"]["path"]).read_text(encoding="utf-8"))
    return manifest, trial_doc


def _begin_from_manifest(manifest: dict, observations: list[dict], *, dt: float = 0.02) -> dict:
    trial_name = manifest["trial"]["name"]
    duration_s = float(observations[-1]["time_s"]) if observations else 0.0
    return {
        "type": "begin",
        "protocol": LIVE_PROTOCOL,
        "trial": {
            "name": trial_name,
            "duration_s": duration_s,
            "control_dt_s": dt,
            "planned_steps": len(observations),
        },
        "scenario": {
            "scenario": manifest["scenario"],
            "parameters": dict(manifest.get("parameters") or {}),
            "world": dict(manifest["world"]),
        },
        "world": {
            "id": manifest["world"]["id"],
            "version": manifest["world"]["version"],
        },
        "thresholds": None,
        "robot": "g1",
        "simulator": "mujoco",
    }


def _ndjson(messages: list[dict]) -> str:
    return "".join(json.dumps(m, separators=(",", ":")) + "\n" for m in messages)


def _run_live_cli(
    messages: list[dict],
    out_dir: Path,
    *,
    extra_args: list[str] | None = None,
) -> tuple[subprocess.CompletedProcess[str], list[dict]]:
    descriptor = _descriptor()
    live_spec = descriptor["live"]
    argv = _expand(live_spec["arguments"], {"result_dir": str(out_dir)})
    argv += ["--started-at", WHEN, "--completed-at", WHEN]
    if extra_args:
        argv += extra_args
    proc = subprocess.run(
        [sys.executable, "-m", descriptor["entrypoint"]["module"], *argv],
        input=_ndjson(messages),
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    replies = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    return proc, replies


def _run_replay(manifest: dict, trial_doc: dict, tmp_path: Path) -> tuple[dict, Path]:
    run_dir = tmp_path / "replay-run"
    trial_path = run_dir / manifest["trial"]["path"]
    trial_path.parent.mkdir(parents=True, exist_ok=True)
    trial_bytes = json.dumps(trial_doc).encode("utf-8")
    trial_path.write_bytes(trial_bytes)
    manifest_copy = copy.deepcopy(manifest)
    manifest_copy["trial"]["sha256"] = hashlib.sha256(trial_bytes).hexdigest()
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest_copy), encoding="utf-8")
    out_dir = tmp_path / "replay-out"
    code = cli.main(
        [str(manifest_path), "--out", str(out_dir), "--started-at", WHEN, "--completed-at", WHEN]
    )
    assert code == 0
    (path,) = [p for p in out_dir.glob("*.json") if p.name != "thresholds.json"]
    return json.loads(path.read_text(encoding="utf-8")), out_dir


def _live_result(out_dir: Path) -> dict:
    (path,) = [p for p in out_dir.glob("*.json") if p.name != "thresholds.json"]
    return json.loads(path.read_text(encoding="utf-8"))


def _assert_live_replay_parity(
    live_doc: dict, replay_doc: dict, live_out: Path, replay_out: Path
) -> None:
    assert list(result_validator().iter_errors(live_doc)) == []
    assert live_doc["scenario"]["trial_id"] == replay_doc["scenario"]["trial_id"]
    assert live_doc["scenario"]["steps"] == replay_doc["scenario"]["steps"]
    assert live_doc["descriptor"]["findings"] == replay_doc["descriptor"]["findings"]
    assert (live_out / "thresholds.json").read_bytes() == (
        replay_out / "thresholds.json"
    ).read_bytes()


def _step_messages(observations: list[dict]) -> list[dict]:
    return [
        {
            "type": "step",
            "tick": idx,
            "time_s": obs["time_s"],
            "values": obs["values"],
        }
        for idx, obs in enumerate(observations, start=1)
    ]


def test_descriptor_declares_live_protocol_and_validates() -> None:
    assert DESCRIPTOR.is_file()
    descriptor = _descriptor()
    live = descriptor["live"]
    assert live["protocol"] == LIVE_PROTOCOL
    assert live["can_end_trial"] is True
    assert live["arguments"][0] == "live"
    assert "{result_dir}" in live["arguments"]
    assert list(implementation_validator().iter_errors(descriptor)) == []
    bad_protocol = copy.deepcopy(descriptor)
    bad_protocol["live"]["protocol"] = "livingproof-evaluator-live/99"
    assert list(implementation_validator().iter_errors(bad_protocol))
    extra_key = copy.deepcopy(descriptor)
    extra_key["live"]["unexpected"] = True
    assert list(implementation_validator().iter_errors(extra_key))


def test_live_pass_stays_open_and_matches_replay(tmp_path: Path) -> None:
    manifest, trial_doc = _load_fixture("centre")
    observations = trial_doc["observations"]
    messages = [
        _begin_from_manifest(manifest, observations),
        *_step_messages(observations),
        {"type": "end", "reason": "mission-done", "tick": len(observations)},
    ]
    live_out = tmp_path / "live-out"
    proc, replies = _run_live_cli(messages, live_out)
    assert proc.returncode == 0, proc.stderr
    assert len(replies) == len(observations)
    assert all(r["type"] == "status" and r["state"] == "open" for r in replies)
    assert [r["tick"] for r in replies] == list(range(1, len(observations) + 1))

    live_doc = _live_result(live_out)
    replay_doc, replay_out = _run_replay(manifest, trial_doc, tmp_path)
    _assert_live_replay_parity(live_doc, replay_doc, live_out, replay_out)


def test_live_wall_contact_settles_fail_early_and_matches_replay(tmp_path: Path) -> None:
    manifest, trial_doc = _load_fixture("into-wall")
    observations = trial_doc["observations"]
    messages = [
        _begin_from_manifest(manifest, observations),
        *_step_messages(observations),
        {"type": "end", "reason": "verdict-settled", "tick": len(observations)},
    ]
    live_out = tmp_path / "live-out"
    proc, replies = _run_live_cli(messages, live_out)
    assert proc.returncode == 0, proc.stderr
    assert replies
    settled = replies[-1]
    assert settled["type"] == "settled"
    assert settled["verdict"] == "FAIL"
    assert settled["check"] in (WALL, LATERAL)
    assert settled["tick"] < len(observations)
    # Every reply before settled is status=open, and nothing is emitted after settled.
    assert all(r["type"] == "status" and r["state"] == "open" for r in replies[:-1])
    assert len(replies) == settled["tick"]

    live_doc = _live_result(live_out)
    replay_doc, replay_out = _run_replay(manifest, trial_doc, tmp_path)
    _assert_live_replay_parity(live_doc, replay_doc, live_out, replay_out)


def test_live_fall_settles_fail_on_exact_fall_tick_and_matches_replay(tmp_path: Path) -> None:
    manifest, trial_doc = _load_fixture("centre")
    observations = copy.deepcopy(trial_doc["observations"][:30])
    fall_index = 12  # 0-based -> tick 13
    observations[fall_index]["values"]["base_pose"]["position"][2] = 0.01
    trial_doc = {"end": "verdict-settled", "observations": observations}
    messages = [
        _begin_from_manifest(manifest, observations),
        *_step_messages(observations),
        {"type": "end", "reason": "verdict-settled", "tick": len(observations)},
    ]
    live_out = tmp_path / "live-out"
    proc, replies = _run_live_cli(messages, live_out)
    assert proc.returncode == 0, proc.stderr
    assert len(replies) == fall_index + 1
    assert all(r["type"] == "status" and r["state"] == "open" for r in replies[:-1])
    settled = replies[-1]
    assert settled["type"] == "settled"
    assert settled["tick"] == fall_index + 1
    assert settled["verdict"] == "FAIL"
    assert settled["check"] == FALL
    assert "0.01 m" in settled["detail"]

    live_doc = _live_result(live_out)
    replay_doc, replay_out = _run_replay(manifest, trial_doc, tmp_path)
    _assert_live_replay_parity(live_doc, replay_doc, live_out, replay_out)


def test_live_lateral_deviation_settles_fail_early_and_matches_replay(tmp_path: Path) -> None:
    manifest, trial_doc = _load_fixture("centre")
    observations = copy.deepcopy(trial_doc["observations"][:25])
    drift_index = 8  # tick 9
    observations[drift_index]["values"]["base_pose"]["position"][1] = 0.62
    trial_doc = {"end": "verdict-settled", "observations": observations}
    messages = [
        _begin_from_manifest(manifest, observations),
        *_step_messages(observations),
        {"type": "end", "reason": "verdict-settled", "tick": len(observations)},
    ]
    live_out = tmp_path / "live-out"
    proc, replies = _run_live_cli(messages, live_out)
    assert proc.returncode == 0, proc.stderr
    assert len(replies) == drift_index + 1
    settled = replies[-1]
    assert settled["type"] == "settled"
    assert settled["tick"] == drift_index + 1
    assert settled["verdict"] == "FAIL"
    assert settled["check"] == LATERAL

    live_doc = _live_result(live_out)
    replay_doc, replay_out = _run_replay(manifest, trial_doc, tmp_path)
    _assert_live_replay_parity(live_doc, replay_doc, live_out, replay_out)


def test_live_time_limit_exceeded_settles_fail_and_matches_replay(tmp_path: Path) -> None:
    manifest, trial_doc = _load_fixture("centre")
    manifest["parameters"]["time_limit"] = 0.2
    observations = copy.deepcopy(trial_doc["observations"][:20])
    trial_doc = {"end": "time_limit", "observations": observations}
    messages = [
        _begin_from_manifest(manifest, observations),
        *_step_messages(observations),
        {"type": "end", "reason": "time-limit", "tick": len(observations)},
    ]
    live_out = tmp_path / "live-out"
    proc, replies = _run_live_cli(messages, live_out)
    assert proc.returncode == 0, proc.stderr
    settled = replies[-1]
    assert settled["type"] == "settled"
    assert settled["verdict"] == "FAIL"
    assert settled["check"] == EXIT
    assert settled["tick"] < len(observations)

    live_doc = _live_result(live_out)
    replay_doc, replay_out = _run_replay(manifest, trial_doc, tmp_path)
    _assert_live_replay_parity(live_doc, replay_doc, live_out, replay_out)


def test_live_inconclusive_short_trial_stays_open_and_matches_replay(tmp_path: Path) -> None:
    manifest, trial_doc = _load_fixture("centre")
    observations = copy.deepcopy(trial_doc["observations"][:15])
    trial_doc = {"end": "left-world", "observations": observations}
    messages = [
        _begin_from_manifest(manifest, observations),
        *_step_messages(observations),
        {"type": "end", "reason": "left-world", "tick": len(observations)},
    ]
    live_out = tmp_path / "live-out"
    proc, replies = _run_live_cli(messages, live_out)
    assert proc.returncode == 0, proc.stderr
    assert len(replies) == len(observations)
    assert all(r["type"] == "status" and r["state"] == "open" for r in replies)

    live_doc = _live_result(live_out)
    replay_doc, replay_out = _run_replay(manifest, trial_doc, tmp_path)
    _assert_live_replay_parity(live_doc, replay_doc, live_out, replay_out)
    steps = {s["id"]: s["verdict"] for s in live_doc["scenario"]["steps"]}
    assert steps[EXIT] == "INCONCLUSIVE"


def test_live_fits_width_false_stays_open_and_matches_replay(tmp_path: Path) -> None:
    manifest, trial_doc = _load_fixture("into-wall")
    manifest["parameters"].update(
        fits_width=False, robot_width=1.45, lateral_limit=-0.005, exit_segment=0.75
    )
    observations = trial_doc["observations"][:20]
    trial_doc = {"end": "time_limit", "observations": observations}
    messages = [
        _begin_from_manifest(manifest, observations),
        *_step_messages(observations),
        {"type": "end", "reason": "time-limit", "tick": len(observations)},
    ]
    live_out = tmp_path / "live-out"
    proc, replies = _run_live_cli(messages, live_out)
    assert proc.returncode == 0, proc.stderr
    assert len(replies) == len(observations)
    assert all(r["type"] == "status" and r["state"] == "open" for r in replies)

    live_doc = _live_result(live_out)
    replay_doc, replay_out = _run_replay(manifest, trial_doc, tmp_path)
    _assert_live_replay_parity(live_doc, replay_doc, live_out, replay_out)
    assert {s["verdict"] for s in live_doc["scenario"]["steps"]} == {"INCONCLUSIVE"}


def test_live_unknown_world_stays_open_and_matches_replay(tmp_path: Path) -> None:
    manifest, trial_doc = _load_fixture("into-wall")
    manifest["world"]["sha256"] = UNKNOWN_WORLD
    observations = trial_doc["observations"][:20]
    trial_doc = {"end": "time_limit", "observations": observations}
    messages = [
        _begin_from_manifest(manifest, observations),
        *_step_messages(observations),
        {"type": "end", "reason": "time-limit", "tick": len(observations)},
    ]
    live_out = tmp_path / "live-out"
    proc, replies = _run_live_cli(messages, live_out)
    assert proc.returncode == 0, proc.stderr
    assert len(replies) == len(observations)
    assert all(r["type"] == "status" and r["state"] == "open" for r in replies)

    live_doc = _live_result(live_out)
    replay_doc, replay_out = _run_replay(manifest, trial_doc, tmp_path)
    _assert_live_replay_parity(live_doc, replay_doc, live_out, replay_out)
    assert {s["verdict"] for s in live_doc["scenario"]["steps"]} == {"INCONCLUSIVE"}


def test_live_zero_steps_is_inconclusive_and_matches_replay(tmp_path: Path) -> None:
    manifest, _ = _load_fixture("centre")
    trial_doc = {"end": "time_limit", "observations": []}
    messages = [
        _begin_from_manifest(manifest, []),
        {"type": "end", "reason": "time-limit", "tick": 0},
    ]
    live_out = tmp_path / "live-out"
    proc, replies = _run_live_cli(messages, live_out)
    assert proc.returncode == 0, proc.stderr
    assert replies == []

    live_doc = _live_result(live_out)
    replay_doc, replay_out = _run_replay(manifest, trial_doc, tmp_path)
    _assert_live_replay_parity(live_doc, replay_doc, live_out, replay_out)
    assert {s["verdict"] for s in live_doc["scenario"]["steps"]} == {"INCONCLUSIVE"}


def test_live_pure_wall_contact_settles_wall_check_early(tmp_path: Path) -> None:
    manifest, trial_doc = _load_fixture("centre")
    observations = copy.deepcopy(trial_doc["observations"][:20])
    contact_index = 5  # tick 6
    observations[contact_index]["values"]["contacts"] = [
        {"geom_a": "robot_body", "geom_b": "wall-left", "depth": 0.02}
    ]
    trial_doc = {"end": "verdict-settled", "observations": observations}
    messages = [
        _begin_from_manifest(manifest, observations),
        *_step_messages(observations),
        {"type": "end", "reason": "verdict-settled", "tick": len(observations)},
    ]
    live_out = tmp_path / "live-out"
    proc, replies = _run_live_cli(messages, live_out)
    assert proc.returncode == 0, proc.stderr
    assert len(replies) == contact_index + 1
    assert all(r["type"] == "status" and r["state"] == "open" for r in replies[:-1])
    settled = replies[-1]
    assert settled["type"] == "settled"
    assert settled["tick"] == contact_index + 1
    assert settled["verdict"] == "FAIL"
    assert settled["check"] == WALL
    assert "wall-left" in settled["detail"]

    live_doc = _live_result(live_out)
    replay_doc, replay_out = _run_replay(manifest, trial_doc, tmp_path)
    _assert_live_replay_parity(live_doc, replay_doc, live_out, replay_out)


def test_live_descriptor_arguments_expand_with_optional_roots() -> None:
    live_args = _descriptor()["live"]["arguments"]
    assert _expand(live_args, {"result_dir": "/out"}) == ["live", "--out", "/out"]
    assert _expand(
        live_args, {"result_dir": "/out", "specs_root": "/specs", "worlds_root": "/worlds"}
    ) == ["live", "--out", "/out", "--specs-root", "/specs", "--worlds-root", "/worlds"]


def test_live_walk_corner_with_catalog_roots(tmp_path: Path) -> None:
    specs, worlds = _catalog(tmp_path)
    world_doc = json.loads(WORLD_BYTES)
    world_sha = hashlib.sha256(WORLD_BYTES).hexdigest()
    observations = [
        {
            "step": i + 1,
            "time_s": round((i + 1) * 0.5, 3),
            "values": {
                "base_pose": {"position": [x, y, 0.5], "quaternion": [1.0, 0.0, 0.0, 0.0]},
                "contacts": [],
            },
        }
        for i, (x, y) in enumerate(THROUGH)
    ]
    begin = {
        "type": "begin",
        "protocol": LIVE_PROTOCOL,
        "trial": {
            "name": "corner-live",
            "duration_s": float(observations[-1]["time_s"]),
            "control_dt_s": 0.5,
            "planned_steps": len(observations),
        },
        "scenario": {
            "scenario": "walk-corner@0.1.0",
            "parameters": {
                "time_limit": 30.0,
                "lateral_limit": 0.5,
                "fall_height": 0.2,
                "fits_width": True,
            },
            "world": {
                "id": CORNER_WORLD,
                "version": world_doc["content_version"],
                "sha256": world_sha,
            },
        },
        "world": {"id": CORNER_WORLD, "version": world_doc["content_version"]},
    }
    messages = [
        begin,
        *_step_messages(observations),
        {"type": "end", "reason": "mission-done", "tick": len(observations)},
    ]
    descriptor = _descriptor()
    live_out = tmp_path / "corner-live-out"
    argv = _expand(
        descriptor["live"]["arguments"],
        {"result_dir": str(live_out), "specs_root": str(specs), "worlds_root": str(worlds)},
    )
    argv += ["--started-at", WHEN, "--completed-at", WHEN]
    proc = subprocess.run(
        [sys.executable, "-m", descriptor["entrypoint"]["module"], *argv],
        input=_ndjson(messages),
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    replies = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    assert len(replies) == len(observations)
    assert all(r["type"] == "status" and r["state"] == "open" for r in replies)
    live_doc = _live_result(live_out)
    assert list(result_validator().iter_errors(live_doc)) == []
    assert {s["verdict"] for s in live_doc["scenario"]["steps"]} == {"PASS"}


@pytest.mark.parametrize(
    "messages",
    [
        [],
        [{"type": "step", "tick": 1, "time_s": 0.02, "values": {}}],
        [
            {
                "type": "begin",
                "protocol": "livingproof-evaluator-live/99",
                "trial": {"name": "t", "duration_s": 1.0, "control_dt_s": 0.02, "planned_steps": 1},
            }
        ],
        [
            {
                "type": "begin",
                "protocol": LIVE_PROTOCOL,
                "trial": {
                    "name": "../escape",
                    "duration_s": 1.0,
                    "control_dt_s": 0.02,
                    "planned_steps": 1,
                },
            }
        ],
    ],
    ids=["empty-stdin", "step-before-begin", "bad-protocol", "unsafe-trial-name"],
)
def test_live_protocol_errors_refuse_with_exit_1(tmp_path: Path, messages: list[dict]) -> None:
    live_out = tmp_path / "refused-out"
    proc, replies = _run_live_cli(messages, live_out)
    assert proc.returncode == 1
    assert _descriptor()["exit_codes"]["1"] == "refused"
    assert "ERROR" in proc.stderr
    assert replies == []
    assert not live_out.exists()


def test_live_eof_before_end_refuses_with_exit_1(tmp_path: Path) -> None:
    manifest, trial_doc = _load_fixture("centre")
    observations = trial_doc["observations"][:3]
    messages = [_begin_from_manifest(manifest, observations), *_step_messages(observations)]
    live_out = tmp_path / "eof-out"
    proc, _ = _run_live_cli(messages, live_out)
    assert proc.returncode == 1
    assert "ERROR" in proc.stderr
    assert not live_out.exists()


def test_live_non_increasing_tick_refuses_with_exit_1(tmp_path: Path) -> None:
    manifest, trial_doc = _load_fixture("centre")
    observations = trial_doc["observations"][:2]
    messages = [
        _begin_from_manifest(manifest, observations),
        {"type": "step", "tick": 2, "time_s": 0.02, "values": observations[0]["values"]},
        {"type": "step", "tick": 2, "time_s": 0.04, "values": observations[1]["values"]},
        {"type": "end", "reason": "time-limit", "tick": 2},
    ]
    live_out = tmp_path / "tick-out"
    proc, _ = _run_live_cli(messages, live_out)
    assert proc.returncode == 1
    assert "ERROR" in proc.stderr
    assert not live_out.exists()
