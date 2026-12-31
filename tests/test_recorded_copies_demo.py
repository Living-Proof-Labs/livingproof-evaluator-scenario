# SPDX-License-Identifier: Apache-2.0
"""Tests for recorded_copies_demo.py and workflow provenance wiring (#283)."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

from livingproof_evaluator_scenario import __main__ as cli
from test_recorded_copies import _recorded_run

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "recorded_copies_demo.py"
FIXTURES = ROOT / "fixtures" / "recorded-copies-demo"
PRIVATE = ROOT / "tests" / "fixtures" / "recorded-copies" / "customer-doorway-80cm"
WORKFLOW = ROOT / ".github" / "workflows" / "verify.yml"


def _cli(*args: str | Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *map(str, args)],
        capture_output=True,
        text=True,
        check=False,
    )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _stage_output(
    tmp_path: Path,
    *,
    commit: str | None = None,
    ci_run_url: str | None = None,
) -> tuple[Path, Path]:
    catalog = tmp_path / "catalog"
    shutil.copytree(FIXTURES / "scenarios", catalog / "scenarios")
    shutil.copytree(FIXTURES / "worlds", catalog / "worlds")

    output = tmp_path / "out"
    builtin_manifest = _recorded_run(tmp_path / "builtin_stage")
    builtin_run = builtin_manifest.parent.parent
    builtin_out = tmp_path / "builtin_eval"
    assert (
        cli.main(
            [
                str(builtin_manifest),
                "--out",
                str(builtin_out),
                "--started-at",
                "2026-12-31T00:00:00Z",
            ]
        )
        == 0
    )
    shutil.copytree(builtin_run, output / "runs" / "builtin")
    shutil.copy(
        builtin_out / "centre.json",
        output / "runs" / "builtin" / "result.json",
    )
    builtin_doc = json.loads((output / "runs" / "builtin" / "run.json").read_text(encoding="utf-8"))
    builtin_doc["provenance"] = {"commit": commit, "ci_run_url": ci_run_url}
    builtin_doc["artifacts"] = [
        {"role": "evaluator-result", "producer": "livingproof-scenario", "path": "result.json"}
    ]
    (output / "runs" / "builtin" / "run.json").write_text(json.dumps(builtin_doc), encoding="utf-8")

    customer_run = output / "runs" / "customer"
    shutil.copytree(PRIVATE, customer_run)
    delivered_spec = catalog / "scenarios" / "customer-doorway-80cm" / "parameters.json"
    (customer_run / "scenario" / "parameters.json").write_bytes(delivered_spec.read_bytes())
    customer_out = tmp_path / "customer_eval"
    assert (
        cli.main(
            [
                str(customer_run / "evidence-manifest" / "manifest.json"),
                "--out",
                str(customer_out),
                "--started-at",
                "2026-12-31T00:00:00Z",
            ]
        )
        == 0
    )
    shutil.copy(customer_out / "private.json", customer_run / "result.json")
    customer_doc = json.loads((customer_run / "run.json").read_text(encoding="utf-8"))
    customer_doc["scenario"]["sha256"] = _sha256(customer_run / "scenario" / "parameters.json")
    customer_doc["provenance"]["commit"] = commit
    customer_doc["provenance"]["ci_run_url"] = ci_run_url
    customer_doc["artifacts"] = [
        a for a in customer_doc["artifacts"] if a["role"] != "evaluator-result"
    ] + [{"role": "evaluator-result", "producer": "livingproof-scenario", "path": "result.json"}]
    (customer_run / "run.json").write_text(json.dumps(customer_doc), encoding="utf-8")

    return output, catalog


def test_write_configs_records_optional_provenance(tmp_path: Path) -> None:
    catalog, work = tmp_path / "catalog", tmp_path / "work"
    done = _cli("write-configs", "--fixtures", FIXTURES, "--catalog", catalog, "--work", work)
    assert done.returncode == 0, done.stderr
    for name in ("builtin", "customer"):
        cfg = json.loads((work / f"{name}-config.json").read_text(encoding="utf-8"))
        assert "provenance" not in cfg

    commit = "0123456789abcdef0123456789abcdef01234567"
    run_url = "https://github.com/Living-Proof-Labs/livingproof-evaluator-scenario/actions/runs/999"
    done = _cli(
        "write-configs",
        "--fixtures",
        FIXTURES,
        "--catalog",
        catalog,
        "--work",
        work,
        "--commit",
        commit,
        "--ci-run-url",
        run_url,
    )
    assert done.returncode == 0, done.stderr
    for name in ("builtin", "customer"):
        cfg = json.loads((work / f"{name}-config.json").read_text(encoding="utf-8"))
        assert cfg["provenance"] == {"commit": commit, "ci_run_url": run_url}


def test_check_verifies_provenance_commit_and_ci_run_url(tmp_path: Path) -> None:
    output, catalog = _stage_output(tmp_path)
    regrade = tmp_path / "regrade"

    done = _cli(
        "check",
        "--output",
        output,
        "--catalog",
        catalog,
        "--regrade-dir",
        regrade,
        "--require-provenance",
    )
    assert done.returncode == 1
    assert "provenance.commit is missing" in done.stderr

    commit = "abcdef0123456789abcdef0123456789abcdef01"
    run_url = "https://github.com/Living-Proof-Labs/livingproof-evaluator-scenario/actions/runs/42"
    output_ok, catalog_ok = _stage_output(tmp_path / "ok", commit=commit, ci_run_url=run_url)
    done = _cli(
        "check",
        "--output",
        output_ok,
        "--catalog",
        catalog_ok,
        "--regrade-dir",
        tmp_path / "regrade_ok",
        "--commit",
        commit,
        "--ci-run-url",
        run_url,
        "--require-provenance",
    )
    assert done.returncode == 0, done.stderr

    done = _cli(
        "check",
        "--output",
        output_ok,
        "--catalog",
        catalog_ok,
        "--regrade-dir",
        tmp_path / "regrade_bad",
        "--commit",
        "0" * 40,
        "--ci-run-url",
        run_url,
    )
    assert done.returncode == 1
    assert "does not match expected" in done.stderr


def test_recorded_copies_demo_workflow_passes_provenance_without_network() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "recorded-copies-demo:" in text
    section = text.split("recorded-copies-demo:", 1)[1].split("\n  verification-gate:", 1)[0]
    assert "--network none" in section
    assert "LIVINGPROOF_VERIFIER_COMMIT" in section
    assert "LIVINGPROOF_VERIFIER_CI_RUN_URL" in section
    assert "--commit" in section
    assert "--ci-run-url" in section
    assert "--require-provenance" in section
