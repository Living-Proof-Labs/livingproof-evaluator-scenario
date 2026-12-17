# SPDX-License-Identifier: Apache-2.0
"""The per-trial result document: descriptor, icon, and failing-step findings."""

import hashlib
import json
from pathlib import Path

from evaluator_contract import result_validator

from livingproof_evaluator_scenario.checks import INSUFFICIENT
from livingproof_evaluator_scenario.result import (
    DISPLAY_NAME,
    ICON,
    PURPOSE,
    SHORT_TITLE,
    package_version,
    step_findings,
    trial_result,
    write_run,
)

FIXTURES = Path(__file__).parent / "fixtures" / "run-43159586597"
EXPECTED = json.loads((FIXTURES / "expected.json").read_text(encoding="utf-8"))
WHEN = "2026-11-12T05:11:41Z"


def _one(name="playground"):
    recorded = EXPECTED["configurations"][name]
    trial = recorded["trials"][0]
    observation = json.loads((FIXTURES / trial["observation"]).read_text(encoding="utf-8"))
    digest = hashlib.sha256((FIXTURES / trial["observation"]).read_bytes()).hexdigest()
    document = trial_result(
        observation,
        recorded["thresholds"],
        trial["id"],
        seed=("trial", trial["index"]),
        inputs=[{"role": "observation", "uri": "trials/trial-01.json", "sha256": digest}],
        started_at=WHEN,
        completed_at=WHEN,
    )
    return document, trial


def test_descriptor_names_the_scenario_evaluator_and_inlines_the_icon():
    document, _trial = _one()
    assert document["format"] == "livingproof-evaluator-result/1.1.0"
    assert document["evaluator"]["id"] == "livingproof-scenario"
    assert document["evaluator"]["execution"] == "deterministic"
    assert document["evaluator"]["publisher"] == "Living Proof Labs"
    assert document["evaluator"]["display_name"] == DISPLAY_NAME == "Scenario"
    assert document["evaluator"]["version"] == package_version()
    descriptor = document["descriptor"]
    assert descriptor["title"] == "Scenario"
    assert descriptor["title"] == document["evaluator"]["display_name"]
    assert descriptor["short_title"] == SHORT_TITLE == "Scenario"
    assert descriptor["version"] == document["evaluator"]["version"]
    assert descriptor["tier"] == "verdict"
    assert descriptor["findings"] == []
    assert "grade" not in descriptor
    assert descriptor["icon"] == document["evaluator"]["icon"] == ICON
    assert descriptor["icon_accessible_name"] == "Scenario"
    assert "<title" not in ICON
    assert "#0E8785" not in ICON
    assert "currentColor" in ICON
    assert 'd="M7 5.5L10.5 9L16.5 3"' in ICON
    assert descriptor["purpose"] == PURPOSE


def test_purpose_checks_each_step_against_the_limits_in_its_spec():
    assert PURPOSE == "Checks each step of the scenario against the limits in its spec."
    document, _trial = _one()
    assert document["descriptor"]["purpose"] == PURPOSE


def test_versions_come_from_package_metadata_not_a_literal(monkeypatch):
    seen = []

    def fake(name):
        seen.append(name)
        return "9.9.9"

    monkeypatch.setattr("importlib.metadata.version", fake)
    document, _trial = _one()
    assert seen == ["livingproof-evaluator-scenario"]
    assert document["evaluator"]["version"] == "9.9.9"
    assert document["descriptor"]["version"] == "9.9.9"
    monkeypatch.undo()
    installed = package_version()
    assert installed != "9.9.9"
    assert installed != "0.0.0"


def test_playground_steps_pass_and_stock_steps_keep_the_failed_checks():
    playground, trial = _one("playground")
    assert trial["status"] == "PASS"
    assert [step["verdict"] for step in playground["scenario"]["steps"]] == ["PASS"] * 4
    assert playground["scenario"]["trial_id"] == "playground-seed-01"
    assert playground["descriptor"]["findings"] == []
    stock, failed = _one("stock")
    by_id = {step["id"]: step for step in stock["scenario"]["steps"]}
    stored = {item["evaluator"]: item for item in failed["assessments"]}
    assert set(by_id) == set(stored)
    failed_ids = [item["evaluator"] for item in failed["assessments"] if item["status"] == "FAIL"]
    assert failed_ids
    assert [by_id[ident]["verdict"] for ident in failed_ids] == ["FAIL"] * len(failed_ids)
    for ident, step in by_id.items():
        assert step["summary"] == stored[ident]["rationale"].replace(" (trial 1)", "")
        assert step["verdict"] == ("PASS" if stored[ident]["status"] == "PASS" else "FAIL")
        assert isinstance(step.get("title"), str) and step["title"]
        assert isinstance(step.get("description"), str) and step["description"]
    findings = stock["descriptor"]["findings"]
    assert len(findings) == len(failed_ids)
    for ident, finding in zip(failed_ids, findings, strict=True):
        assert by_id[ident]["title"] in finding["text"]
        assert finding["tier"] == "verdict"
        assert finding["reported_by"] == "Scenario"
        assert finding["trial"] == "stock-seed-01"
        assert "<" not in finding["text"] and ">" not in finding["text"]
    # Validate descriptor against the shared contract (version normalized to SemVer if dev).
    released = json.loads(json.dumps(stock))
    released["evaluator"]["version"] = "1.0.0"
    released["descriptor"]["version"] = "1.0.0"
    assert list(result_validator().iter_errors(released)) == []


def test_insufficient_evidence_is_inconclusive_on_the_contract_step():
    document = trial_result(
        {},
        {"time_limit": 27.0, "lateral_limit": 0.49, "half_width": 0.75, "fall_height": 0.5},
        "playground-seed-01",
        seed=("trial", 1),
        inputs=[{"role": "observation", "uri": "trials/trial-01.json", "sha256": "ab" * 32}],
        started_at=WHEN,
        completed_at=WHEN,
    )
    assert [step["verdict"] for step in document["scenario"]["steps"]] == ["INCONCLUSIVE"] * 4
    assert document["descriptor"]["findings"] == []
    assert INSUFFICIENT == "INSUFFICIENT_EVIDENCE"


def test_step_findings_normalizes_angle_brackets_and_truncates_long_text():
    findings = step_findings(
        [
            {"id": "ok", "title": "Passed", "verdict": "PASS", "summary": "all good"},
            {
                "id": "exit",
                "title": "Reaches the exit in time",
                "verdict": "FAIL",
                "summary": "exit at 9.50 s > 8.00 s",
                "details": {"time": 9.5},
            },
            {
                "id": "fall",
                "title": "Stays upright",
                "verdict": "FAIL",
                "summary": "base height 0.30 m < 0.50 m " + ("x" * 300),
            },
        ],
        trial_id="trial<01>",
    )
    assert len(findings) == 2
    assert findings[0]["text"] == "Reaches the exit in time: exit at 9.50 s exceeds 8.00 s"
    assert findings[0]["time"] == "9.50 s"
    assert findings[0]["trial"] == "trial below 01 exceeds"
    assert "<" not in findings[1]["text"] and ">" not in findings[1]["text"]
    assert len(findings[1]["text"]) <= 280
    assert findings[1]["text"].endswith("...")
    assert "x" not in findings[1]["text"]

    # Cf-only prefix before visible character must not emit a Cf-only trial field after slicing.
    cf_only = step_findings(
        [{"verdict": "FAIL", "summary": ""}],
        trial_id=("\u200b" * 45) + "trial",
    )
    assert cf_only == [
        {
            "text": "Scenario check",
            "severity": "Needs attention",
            "tier": "verdict",
            "reported_by": "Scenario",
        }
    ]

    # At most 50 findings are emitted (descriptor schema maxItems=50).
    capped = step_findings([{"id": f"s{i}", "verdict": "FAIL"} for i in range(60)])
    assert len(capped) == 50


def test_write_run_stores_one_file_per_trial(tmp_path):
    recorded = EXPECTED["configurations"]["playground"]
    written = write_run(
        FIXTURES / "playground" / "manifest.json",
        recorded["thresholds"],
        tmp_path,
        started_at=WHEN,
        completed_at=WHEN,
    )
    assert [path.name for path in written] == [
        "playground-seed-01.json",
        "playground-seed-02.json",
        "playground-seed-03.json",
    ]
    for path, trial in zip(written, recorded["trials"], strict=True):
        document = json.loads(path.read_text(encoding="utf-8"))
        assert document["scenario"]["trial_id"] == trial["id"]
        assert document["evaluator"]["id"] == "livingproof-scenario"
        assert document["descriptor"]["findings"] == []
        assert "assessments" not in document
