# SPDX-License-Identifier: Apache-2.0
"""Scenario evaluator report view, path-map SVG, and richer step metadata tests."""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import re
import shutil
import subprocess
import sys
import zipfile
from importlib import resources
from pathlib import Path
from xml.etree import ElementTree

import pytest
from jsonschema import Draft202012Validator

from livingproof_evaluator_scenario import (
    media,
    path_map,
    result,
    schemas,
    step_metadata,
    verifier_run,
)
from test_media_corner import _recording
from test_media_run import IDENTITY, STARTED, make_run
from test_media_run import WORLD as STRAIGHT_WORLD

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
VERIFIER_RUN_FIXTURES = FIXTURES / "verifier-run"
STRAIGHT_FIXTURES = FIXTURES / "run-43159586597"
CORNER_FIXTURES = FIXTURES / "sim-v3.2.0-route"

CSP_CONTENT = (
    "default-src 'none'; script-src 'self'; style-src 'self'; "
    "img-src 'self' blob: data:; media-src 'self' blob:; font-src 'self'; "
    "connect-src 'none'; frame-src 'none'; form-action 'none'; base-uri 'none'"
)
ALLOWED_SVG_TOKENS = {
    "--bg",
    "--surface",
    "--text",
    "--muted",
    "--border",
    "--link",
    "--pass",
    "--fail",
    "--inconclusive",
}
ALLOWED_SVG_TAGS = {
    "svg",
    "title",
    "desc",
    "g",
    "rect",
    "circle",
    "ellipse",
    "line",
    "polyline",
    "polygon",
    "path",
    "text",
    "tspan",
}
REFUSED_VIEW_SUFFIXES = {".svg", ".svgz", ".xht", ".xhtml", ".xml", ".xsl", ".xslt"}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _parse_and_check_svg(svg_text: str) -> ElementTree.Element:
    assert "<!doctype" not in svg_text.lower()
    root = ElementTree.fromstring(svg_text)
    tag = root.tag.split("}", 1)[-1]
    assert tag == "svg"
    for elem in root.iter():
        local = elem.tag.split("}", 1)[-1]
        assert local in ALLOWED_SVG_TAGS, f"disallowed SVG tag {local!r}"
        for attr, value in elem.attrib.items():
            assert not attr.lower().startswith("on"), f"disallowed event attr {attr!r}"
            assert attr != "style", "inline SVG style attributes are forbidden"
            assert "http://" not in value.lower() and "https://" not in value.lower()
            for token in re.findall(r"var\((--[a-z0-9-]+)", value):
                assert token in ALLOWED_SVG_TOKENS, f"unexpected CSS var {token!r}"
    return root


def _validate_result_payload(document: dict) -> None:
    validator = Draft202012Validator(schemas.scenario_schema("result"))
    payload = document["scenario"]
    errors = list(validator.iter_errors(payload))
    assert not errors, errors


def test_step_copy_covers_all_known_rules_and_honors_explicit_overrides() -> None:
    custom = {
        "evaluator": "scenario/custom",
        "title": "Custom step",
        "description": "Custom one-line copy.",
    }
    assert step_metadata.step_copy(custom, "scenario/custom") == (
        "Custom step",
        "Custom one-line copy.",
    )
    limits = {"time_limit": 27.0, "lateral_limit": 0.49, "fall_height": 0.5}
    corner_doc = json.loads((CORNER_FIXTURES / "parameters.json").read_text(encoding="utf-8"))
    for check in corner_doc["checks"]:
        title, desc = step_metadata.step_copy(check, check["evaluator"], corner_doc, limits)
        assert title and not title.endswith(".")
        assert desc.endswith(".")
    assert (
        "corner"
        in step_metadata.step_copy(
            {"evaluator": "c", "fail_when": "not-in-order"},
            "c",
            {"places": {"through": ["corner"]}},
            limits,
        )[0].lower()
    )
    assert step_metadata.step_copy(None, "scenario/unknown")[0] == "scenario/unknown"


def test_verifier_run_passing_writes_clean_steps_and_path_map_svg(tmp_path) -> None:
    out = tmp_path / "out"
    written = verifier_run.write_run(
        VERIFIER_RUN_FIXTURES / "centre" / "manifest.json",
        out,
        started_at=STARTED,
        completed_at=STARTED,
    )
    assert len(written) == 1
    doc = json.loads(written[0].read_text(encoding="utf-8"))
    _validate_result_payload(doc)
    svg_path = out / path_map.PATH_MAP_FILENAME
    assert svg_path.is_file()
    out_inputs = [item for item in doc["inputs"] if item["role"] == "evaluator-output"]
    assert out_inputs == [
        {
            "role": "evaluator-output",
            "uri": path_map.PATH_MAP_FILENAME,
            "sha256": _sha(svg_path),
        }
    ]
    steps = doc["scenario"]["steps"]
    assert all(step["verdict"] == "PASS" for step in steps)
    for step in steps:
        assert step["title"]
        assert step["description"]
        assert " (trial " not in step["summary"]
        assert isinstance(step.get("details"), dict)
    assert any("time" in step["details"] for step in steps)

    svg_text = svg_path.read_text(encoding="utf-8")
    root = _parse_and_check_svg(svg_text)
    title = root.findtext("{http://www.w3.org/2000/svg}title") or ""
    desc = root.findtext("{http://www.w3.org/2000/svg}desc") or ""
    assert title
    assert "passed" in desc.lower()
    assert "Missed checks:" not in desc
    assert 'stroke-dasharray="5 4"' in svg_text  # lateral limits
    assert "2s" in svg_text  # 2-second time ticks
    assert 'fill="var(--pass' in svg_text  # passing exit marker


def test_verifier_run_failing_highlights_wall_and_numbers_missed_markers(tmp_path) -> None:
    out = tmp_path / "out"
    written = verifier_run.write_run(
        VERIFIER_RUN_FIXTURES / "into-wall" / "manifest.json",
        out,
        started_at=STARTED,
        completed_at=STARTED,
    )
    doc = json.loads(written[0].read_text(encoding="utf-8"))
    _validate_result_payload(doc)
    svg_path = out / path_map.PATH_MAP_FILENAME
    assert svg_path.is_file()
    svg_text = svg_path.read_text(encoding="utf-8")
    root = _parse_and_check_svg(svg_text)
    desc = root.findtext("{http://www.w3.org/2000/svg}desc") or ""
    missed = [step for step in doc["scenario"]["steps"] if step["verdict"] == "FAIL"]
    assert missed
    assert "Missed checks:" in desc
    for idx, step in enumerate(missed, start=1):
        assert f"({idx})" in desc
        assert step["title"] in desc
        assert f">{idx}</text>" in svg_text
        if isinstance(step.get("details"), dict) and "time" in step["details"]:
            assert f"{step['details']['time']:.2f} s" in desc
    assert 'stroke="var(--fail' in svg_text
    assert "Ended early (2.60 s)" in svg_text
    assert "1 met · 2 missed · 1 unverified" in svg_text
    # Ensure Entrance label sits well clear of the left viewBox edge (never clipped)
    match = re.search(r'<text x="([0-9.]+)"[^>]*>Entrance</text>', svg_text)
    assert match is not None and float(match.group(1)) >= 58.0


def test_verifier_run_early_refusal_and_empty_observations_emit_no_svg(tmp_path) -> None:
    def _run_case(name: str, mutate_manifest, mutate_trial=None) -> dict:
        run_dir = tmp_path / name / "run"
        shutil.copytree(VERIFIER_RUN_FIXTURES / "centre", run_dir)
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        mutate_manifest(manifest)
        if mutate_trial is not None:
            trial_path = run_dir / manifest["trial"]["path"]
            raw_trial = json.loads(trial_path.read_text(encoding="utf-8"))
            updated_trial = mutate_trial(raw_trial)
            trial_bytes = (json.dumps(updated_trial) + "\n").encode("utf-8")
            trial_path.write_bytes(trial_bytes)
            manifest["trial"]["sha256"] = hashlib.sha256(trial_bytes).hexdigest()
        (run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

        out = tmp_path / name / "out"
        written = verifier_run.write_run(
            run_dir / "manifest.json",
            out,
            started_at=STARTED,
            completed_at=STARTED,
        )
        doc = json.loads(written[0].read_text(encoding="utf-8"))
        _validate_result_payload(doc)
        assert not (out / path_map.PATH_MAP_FILENAME).exists()
        assert not any(item["role"] == "evaluator-output" for item in doc["inputs"])
        assert all(
            step["verdict"] == "INCONCLUSIVE" and step["title"] for step in doc["scenario"]["steps"]
        )
        return doc

    _run_case(
        "fits",
        lambda m: m["parameters"].update({"fits_width": False, "lateral_limit": -0.1}),
    )
    _run_case(
        "error",
        lambda m: m["trial"].update({"outcome": "ERROR"}),
    )
    _run_case(
        "unknown-world",
        lambda m: m["world"].update({"sha256": "0" * 64}),
    )
    _run_case(
        "empty-obs",
        lambda _m: None,
        lambda t: {**t, "observations": []},
    )


def test_result_write_run_corner_and_failing_multi_trial_maps(tmp_path) -> None:
    # Passing multi-segment corner route
    corner_out = tmp_path / "corner"
    corner_world = json.loads((CORNER_FIXTURES / "world.json").read_text(encoding="utf-8"))
    corner_params = json.loads((CORNER_FIXTURES / "parameters.json").read_text(encoding="utf-8"))
    corner_thresholds = {
        "time_limit": 27.0,
        "lateral_limit": 0.49,
        "half_width": 0.75,
        "fall_height": 0.5,
    }
    corner_written = result.write_run(
        CORNER_FIXTURES / "go1-playground" / "manifest.json",
        corner_thresholds,
        corner_out,
        started_at=STARTED,
        completed_at=STARTED,
        world=corner_world,
        parameters=corner_params,
    )
    assert len(corner_written) == 1
    corner_doc = json.loads(corner_written[0].read_text(encoding="utf-8"))
    _validate_result_payload(corner_doc)
    corner_svg = corner_out / path_map.PATH_MAP_FILENAME
    assert corner_svg.is_file()
    corner_text = corner_svg.read_text(encoding="utf-8")
    _parse_and_check_svg(corner_text)
    assert ">corner</text>" in corner_text
    through_step = next(s for s in corner_doc["scenario"]["steps"] if s["id"] == "corner-turned")
    assert through_step["verdict"] == "PASS"
    assert isinstance(through_step.get("details"), dict) and "time" in through_step["details"]

    # Failing 3-trial recorded straight route writes one named SVG per trial
    stock_out = tmp_path / "stock"
    stock_written = result.write_run(
        STRAIGHT_FIXTURES / "stock" / "manifest.json",
        corner_thresholds,
        stock_out,
        started_at=STARTED,
        completed_at=STARTED,
    )
    assert len(stock_written) == 3
    for trial_json in stock_written:
        trial_doc = json.loads(trial_json.read_text(encoding="utf-8"))
        _validate_result_payload(trial_doc)
        svg_name = f"{trial_json.stem}-{path_map.PATH_MAP_FILENAME}"
        svg_file = stock_out / svg_name
        assert svg_file.is_file()
        svg_text = svg_file.read_text(encoding="utf-8")
        _parse_and_check_svg(svg_text)
        assert "Crossed exit (" in svg_text
        assert "Missed checks:" in svg_text
        assert [i for i in trial_doc["inputs"] if i["role"] == "evaluator-output"] == [
            {"role": "evaluator-output", "uri": svg_name, "sha256": _sha(svg_file)}
        ]
        for step in trial_doc["scenario"]["steps"]:
            assert " (trial " not in step["summary"]

    # Departure via boundary fixture produces "Left via ..." callout and time marker
    t1_obs = json.loads(
        (FIXTURES / "lpv-run-43402628666" / "t1-stock-trial-01.json").read_text(encoding="utf-8")
    )
    t1_doc = result.trial_result(
        t1_obs,
        corner_thresholds,
        "t1-stock-seed-01",
        seed=("trial", 1),
        inputs=[{"role": "observation", "uri": "trial-01.json", "sha256": "ab" * 32}],
        started_at=STARTED,
        completed_at=STARTED,
    )
    from livingproof_evaluator_scenario import compat, observation

    t1_map = path_map.build_path_map(
        t1_obs["trace"]["samples"],
        compat.frozen_world(0.75),
        None,
        corner_thresholds,
        t1_doc["scenario"]["steps"],
        end=t1_obs.get("end"),
        departure=observation.departure_state(t1_obs),
        wall_contacts=t1_obs.get("wall_contacts"),
    )
    assert t1_map is not None
    _parse_and_check_svg(t1_map.svg)
    assert "Left via wall-right (8.56 s)" in t1_map.svg


def test_media_write_media_run_emits_svg_for_single_and_multi_trial(tmp_path) -> None:
    manifest, media_dir = make_run(tmp_path / "single", "clear")
    out_single = tmp_path / "out-single"
    # Truncate to 1 trial in index to verify single-trial path-map.svg naming
    index_path = media_dir / "media.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    index["trials"] = index["trials"][:1]
    index_path.write_text(json.dumps(index), encoding="utf-8")
    manifest_data = json.loads(manifest.read_text(encoding="utf-8"))
    manifest_data["plan"]["trials"]["count"] = 1
    manifest.write_text(json.dumps(manifest_data), encoding="utf-8")

    single_files = media.write_media_run(
        manifest,
        media_dir,
        out_single,
        started_at=STARTED,
        completed_at=STARTED,
        world=STRAIGHT_WORLD,
        identity=IDENTITY,
    )
    assert len(single_files) == 1
    doc = json.loads(single_files[0].read_text(encoding="utf-8"))
    _validate_result_payload(doc)
    svg_path = out_single / path_map.PATH_MAP_FILENAME
    assert svg_path.is_file()
    _parse_and_check_svg(svg_path.read_text(encoding="utf-8"))
    assert [i for i in doc["inputs"] if i["role"] == "evaluator-output"] == [
        {"role": "evaluator-output", "uri": path_map.PATH_MAP_FILENAME, "sha256": _sha(svg_path)}
    ]

    # Multi-trial corner media run emits <trial_id>-path-map.svg without colliding
    run_corner = tmp_path / "multi-corner"
    t1_dir = run_corner / "media" / "mcap" / "t1"
    t2_dir = run_corner / "media" / "mcap" / "t2"
    t1_dir.mkdir(parents=True)
    t2_dir.mkdir(parents=True)
    world = json.loads((CORNER_FIXTURES / "world.json").read_text(encoding="utf-8"))
    params = json.loads((CORNER_FIXTURES / "parameters.json").read_text(encoding="utf-8"))
    mcap1, bind1 = _recording(
        t1_dir,
        [(-2.5, 0.0), (0.0, 0.0), (0.0, 3.2)],
    )
    mcap2, bind2 = _recording(
        t2_dir,
        [(-2.5, 0.0), (0.0, 0.0), (0.0, 3.2)],
    )
    corner_manifest = json.loads(
        (CORNER_FIXTURES / "g1-stock" / "manifest.json").read_text(encoding="utf-8")
    )
    corner_manifest["plan"]["trials"] = {"count": 2}
    corner_manifest["trials"]["results"] = [
        {"index": 1, "path": "trials/trial-01.json"},
        {"index": 2, "path": "trials/trial-02.json"},
    ]
    (run_corner / "manifest.json").write_text(json.dumps(corner_manifest), encoding="utf-8")
    (run_corner / "media" / "media.json").write_text(
        json.dumps(
            {
                "format": "livingproof-corner-media/2.1.0",
                "configuration": corner_manifest["configuration"]["name"],
                "run_id": corner_manifest["run_id"],
                "trials": [
                    {
                        "index": 1,
                        "mcap": {
                            "path": f"mcap/t1/{mcap1.name}",
                            "bytes": mcap1.stat().st_size,
                            "sha256": _sha(mcap1),
                        },
                        "binding": {
                            "path": f"mcap/t1/{bind1.name}",
                            "bytes": bind1.stat().st_size,
                            "sha256": _sha(bind1),
                        },
                    },
                    {
                        "index": 2,
                        "mcap": {
                            "path": f"mcap/t2/{mcap2.name}",
                            "bytes": mcap2.stat().st_size,
                            "sha256": _sha(mcap2),
                        },
                        "binding": {
                            "path": f"mcap/t2/{bind2.name}",
                            "bytes": bind2.stat().st_size,
                            "sha256": _sha(bind2),
                        },
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    out_multi = tmp_path / "out-multi"
    written_multi = media.write_media_run(
        run_corner / "manifest.json",
        run_corner / "media",
        out_multi,
        started_at=STARTED,
        completed_at=STARTED,
        world=world,
        parameters=params,
        identity=IDENTITY,
    )
    assert len(written_multi) == 2
    for result_file in written_multi:
        expected_svg = out_multi / f"{result_file.stem}-{path_map.PATH_MAP_FILENAME}"
        assert expected_svg.is_file()
        _parse_and_check_svg(expected_svg.read_text(encoding="utf-8"))


def test_build_path_map_returns_none_without_trajectory_or_world() -> None:
    assert path_map.build_path_map([], STRAIGHT_WORLD, None, {}, []) is None
    assert path_map.build_path_map([[0.0, 0.0, 0.0]], None, None, {}, []) is None


def test_build_path_map_handles_traversal_world_entrance_and_inconclusive_legend() -> None:
    traversal_world = {
        "title": "Corner world",
        "geometry": [
            {"name": "floor", "role": "floor", "centre": [0.0, 0.5, -0.05], "size": [6.0, 4.0, 0.1]}
        ],
        "places": [
            {
                "name": "end-west",
                "type": "segment",
                "points": [[-3.0, -0.75, 0.0], [-3.0, 0.75, 0.0]],
            },
            {
                "name": "end-north",
                "type": "segment",
                "points": [[-0.75, 3.0, 0.0], [0.75, 3.0, 0.0]],
            },
            {
                "name": "route-forward",
                "type": "polyline",
                "points": [[-3.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 3.0, 0.0]],
            },
        ],
        "traversals": [
            {"name": "forward", "from": "end-west", "route": "route-forward", "finish": "end-north"}
        ],
    }
    params = {"places": {"route": "route-forward", "exit": "end-north", "through": []}}
    steps = [
        {
            "id": "exit-reached",
            "title": "Reaches the exit in time",
            "verdict": "INCONCLUSIVE",
            "summary": "too short",
        },
        {"id": "no-fall", "title": "Stays upright", "verdict": "PASS", "summary": "ok"},
    ]
    art = path_map.build_path_map(
        [[0.0, -2.5, 0.0], [1.0, -1.0, 0.0]],
        traversal_world,
        params,
        {"lateral_limit": 0.49, "time_limit": 27.0},
        steps,
    )
    assert art is not None
    _parse_and_check_svg(art.svg)
    assert ">Entrance</text>" in art.svg
    assert ">Exit</text>" in art.svg
    assert ">Unverified</text>" in art.svg
    assert ">Exit pass</text>" not in art.svg


def test_media_failing_emits_missed_markers_and_unbound_base_emits_no_svg(tmp_path) -> None:
    manifest, media_dir = make_run(tmp_path / "fail", "contact")
    out_fail = tmp_path / "out-fail"
    written = media.write_media_run(
        manifest,
        media_dir,
        out_fail,
        started_at=STARTED,
        completed_at=STARTED,
        world=STRAIGHT_WORLD,
        identity=IDENTITY,
    )
    assert len(written) == 2
    fail_docs = [json.loads(p.read_text(encoding="utf-8")) for p in written]
    assert any(step["verdict"] == "FAIL" for doc in fail_docs for step in doc["scenario"]["steps"])
    for result_path in written:
        svg_file = out_fail / f"{result_path.stem}-{path_map.PATH_MAP_FILENAME}"
        assert svg_file.is_file()
        svg_text = svg_file.read_text(encoding="utf-8")
        _parse_and_check_svg(svg_text)
        if any(
            s["verdict"] == "FAIL" for s in json.loads(result_path.read_text())["scenario"]["steps"]
        ):
            assert "Missed checks:" in svg_text

    # Unbound base observable produces NOT_EVALUATED without crashing or emitting SVG
    manifest_u, media_dir_u = make_run(tmp_path / "unbound", "clear")
    index_path = media_dir_u / "media.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    index["trials"] = index["trials"][:1]
    t1 = index["trials"][0]
    bind_path = media_dir_u / t1["binding"]["path"]
    bind_doc = json.loads(bind_path.read_text(encoding="utf-8"))
    bind_doc["observables"].pop("base", None)
    bind_doc["bound_observables"] = list(bind_doc["observables"])
    bind_doc["unbound"].append({"id": "base", "reason": "no pose topic"})
    bind_bytes = (json.dumps(bind_doc) + "\n").encode("utf-8")
    bind_path.write_bytes(bind_bytes)
    t1["binding"]["bytes"] = len(bind_bytes)
    t1["binding"]["sha256"] = hashlib.sha256(bind_bytes).hexdigest()
    index_path.write_text(json.dumps(index), encoding="utf-8")
    manifest_data = json.loads(manifest_u.read_text(encoding="utf-8"))
    manifest_data["plan"]["trials"]["count"] = 1
    manifest_u.write_text(json.dumps(manifest_data), encoding="utf-8")

    out_unbound = tmp_path / "out-unbound"
    written_u = media.write_media_run(
        manifest_u,
        media_dir_u,
        out_unbound,
        started_at=STARTED,
        completed_at=STARTED,
        world=STRAIGHT_WORLD,
        identity=IDENTITY,
    )
    assert len(written_u) == 1
    doc_u = json.loads(written_u[0].read_text(encoding="utf-8"))
    assert not (out_unbound / path_map.PATH_MAP_FILENAME).exists()
    assert not any(i["role"] == "evaluator-output" for i in doc_u["inputs"])
    assert any(s["verdict"] == "NOT_EVALUATED" for s in doc_u["scenario"]["steps"])


def test_view_bundle_meets_reporter_contract_and_entry_point() -> None:
    view_dir = resources.files("livingproof_evaluator_scenario").joinpath("view")
    files = {p.name: p for p in view_dir.iterdir()}
    assert {"index.html", "view.css", "view.js"} <= set(files)
    total_bytes = 0
    for item in view_dir.iterdir():
        if item.is_file():
            suffix = Path(item.name).suffix.lower()
            assert suffix not in REFUSED_VIEW_SUFFIXES
            total_bytes += len(item.read_bytes())
    assert total_bytes < 5 * 1024 * 1024

    html = files["index.html"].read_text(encoding="utf-8")
    exact_csp = f'<meta http-equiv="Content-Security-Policy" content="{CSP_CONTENT}">'
    assert exact_csp in html
    assert html.index(exact_csp) < html.index("<script")

    js_text = files["view.js"].read_text(encoding="utf-8")
    assert "livingproof-view/1" in js_text
    assert "innerHTML" not in js_text
    assert "outerHTML" not in js_text
    assert "eval(" not in js_text
    assert "Function(" not in js_text
    assert "fetch(" not in js_text
    assert "https://docs.livingprooflabs.com/livingproof-evaluator-scenario/" in js_text

    if shutil.which("node"):
        source_js = ROOT / "src" / "livingproof_evaluator_scenario" / "view" / "view.js"
        proc = subprocess.run(["node", "--check", str(source_js)], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr

    eps = importlib.metadata.entry_points(group="livingproof.evaluator_views")
    names = {ep.name: ep.value for ep in eps}
    assert names.get(result.EVALUATOR_ID) == "livingproof_evaluator_scenario"


def test_built_wheel_ships_view_directory_and_entry_point(tmp_path) -> None:
    dist_dir = tmp_path / "dist"
    proc = subprocess.run(
        [sys.executable, "-m", "build", "--wheel", "--no-isolation", "--outdir", str(dist_dir)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0 and "No module named build" in proc.stderr:
        pytest.skip("python -m build not available in this environment")
    assert proc.returncode == 0, proc.stderr
    wheels = list(dist_dir.glob("*.whl"))
    assert len(wheels) == 1
    with zipfile.ZipFile(wheels[0]) as zf:
        members = set(zf.namelist())
        assert "livingproof_evaluator_scenario/view/index.html" in members
        assert "livingproof_evaluator_scenario/view/view.css" in members
        assert "livingproof_evaluator_scenario/view/view.js" in members
        ep_files = [name for name in members if name.endswith(".dist-info/entry_points.txt")]
        assert len(ep_files) == 1
        ep_text = zf.read(ep_files[0]).decode("utf-8")
        assert "[livingproof.evaluator_views]" in ep_text
        assert "livingproof-scenario = livingproof_evaluator_scenario" in ep_text
