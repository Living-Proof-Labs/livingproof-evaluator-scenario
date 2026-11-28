# SPDX-License-Identifier: Apache-2.0
"""The smoke proof rejects false successes, using tiny synthetic artifact fixtures."""

import hashlib
import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("consumer", ROOT / "tools/assert_consumer.py")
consumer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(consumer)
SHA = "a" * 40
G1 = "Living-Proof-Labs/livingproof-unitree-g1"
G1_COMMIT = "d554c8243a12849dc7fe8acc1921bb3d4e5239a7"
VERSION = "1.6.3.dev2"
RESULT_VERSION = "1.6.3-dev.2"
DEFINITION = "unitree-g1-stock-mujoco-smoke"


def _write(root, uri, data):
    path = root / uri
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def _record(**changes):
    line = f"{consumer.REPOSITORY}@{SHA}/livingproof-evaluator.json"
    record = {
        "line": line,
        "repo": consumer.REPOSITORY,
        "ref": SHA,
        "commit": SHA,
        "descriptor_sha256": "d" * 64,
        "package_name": "livingproof-evaluator-scenario",
        "installed_version": VERSION,
        "exit_code": 0,
        "outcome": "result",
    }
    return {**record, **changes}


@pytest.fixture
def artifacts(tmp_path):
    line = f"{consumer.REPOSITORY}@{SHA}/livingproof-evaluator.json"
    plan = {
        "evaluators": {"lines": [line]},
        "robot": {
            "repository": G1,
            "ref": G1_COMMIT,
            "callerRepository": consumer.REPOSITORY,
            "callerSha": SHA,
        },
        "definitions": [{"execution": "capability-verifier", "configurations": ["stock"]}],
    }
    folder = tmp_path / "report" / DEFINITION / "stock"
    inputs = []
    for role, uri, base in [
        ("observation", "trials/trial-01.json", folder / "evidence"),
        ("manifest", "manifest.json", folder / "evidence"),
        ("thresholds", "thresholds.json", folder),
    ]:
        inputs.append({"role": role, "uri": uri, "sha256": _write(base, uri, role.encode())})
    scenario = {
        "format": "livingproof-evaluator-result/1.1.0",
        "evaluator": {"id": consumer.IDENTITY, "kind": "scenario", "version": RESULT_VERSION},
        "inputs": inputs,
        "scenario": {
            "trial_id": "stock-seed-01",
            "steps": [
                {"id": "step-one", "verdict": "PASS"},
                {"id": "step-two", "verdict": "FAIL"},
            ],
        },
    }
    report = {
        "source_bundle": {
            "assessment": {"advisory_results": {}, "advisory_provenance": {}},
            "results": [{"id": "stock-seed-01", "evaluator_results": [scenario]}],
        }
    }
    (folder / "report.html").write_text(f"<p>{consumer.IDENTITY} step-one step-two</p>")
    provenance = tmp_path / "provenance"
    _write(
        provenance / "scenario",
        "evaluators-provenance.json",
        json.dumps([_record()]).encode(),
    )
    _write(
        provenance / "scenario-media",
        "evaluators-provenance.json",
        json.dumps([_record(installed_version=None, exit_code=None, outcome="skipped")]).encode(),
    )
    return tmp_path, plan, report


def run(fixture):
    root, plan, report = fixture
    (root / "plan.json").write_text(json.dumps(plan))
    (root / "report" / DEFINITION / "stock" / "report.json").write_text(json.dumps(report))
    return consumer.verify(root / "plan.json", root / "report", root / "provenance", SHA)


def scenario(fixture):
    return fixture[2]["source_bundle"]["results"][0]["evaluator_results"][0]


def provenance_file(fixture, name="scenario"):
    return fixture[0] / "provenance" / name / "evaluators-provenance.json"


def rewrite(fixture, **changes):
    path = provenance_file(fixture)
    path.write_text(json.dumps([_record(**changes)]))


def test_accepts_bound_success(artifacts):
    summary = run(artifacts)
    assert summary["commit"] == SHA
    assert summary["version"] == RESULT_VERSION
    assert summary["steps"] == 2


def test_a_robot_fail_is_still_a_successful_scenario_result(artifacts):
    assert scenario(artifacts)["scenario"]["steps"][1]["verdict"] == "FAIL"
    assert run(artifacts)


@pytest.mark.parametrize(
    "line",
    [
        "Living-Proof-Labs/livingproof-evaluator-scenario@v1.6.0/livingproof-evaluator.json",
        f"Living-Proof-Labs/livingproof-evaluator-scenario@{'b' * 40}/livingproof-evaluator.json",
        f"Living-Proof-Labs/livingproof-evaluator-run@{SHA}/livingproof-evaluator.json",
    ],
)
def test_rejects_a_declaration_for_another_commit_or_evaluator(artifacts, line):
    artifacts[1]["evaluators"]["lines"] = [line]
    with pytest.raises(ValueError):
        run(artifacts)


@pytest.mark.parametrize("kind", ["extra", "none", "fixture", "two", "config", "self", "tag"])
def test_rejects_the_wrong_plan(artifacts, kind):
    plan = artifacts[1]
    if kind == "extra":
        plan["evaluators"]["lines"].append("another evaluator")
    elif kind == "none":
        plan["evaluators"]["lines"] = []
    elif kind == "fixture":
        plan["definitions"][0]["execution"] = "fixture"
    elif kind == "two":
        plan["definitions"].append(dict(plan["definitions"][0]))
    elif kind == "self":
        plan["robot"] = {**plan["robot"], "repository": consumer.REPOSITORY, "ref": SHA}
    elif kind == "tag":
        plan["robot"]["ref"] = "v2.3.34"
    else:
        plan["definitions"][0]["configurations"] = ["stock", "playground"]
    with pytest.raises(ValueError):
        run(artifacts)


@pytest.mark.parametrize(
    "changes",
    [
        {"commit": "b" * 40},
        {"ref": "v1.6.0"},
        {"repo": "Living-Proof-Labs/livingproof-evaluator-run"},
        {
            "line": "Living-Proof-Labs/livingproof-evaluator-scenario@v1.6.0/livingproof-evaluator.json"
        },
        {"outcome": "refused", "exit_code": 1},
        {"outcome": "failure", "exit_code": 2},
        {"outcome": "skipped", "exit_code": None, "installed_version": None},
        {"exit_code": 1},
        {"installed_version": ""},
    ],
)
def test_rejects_wrong_or_unsuccessful_provenance(artifacts, changes):
    rewrite(artifacts, **changes)
    with pytest.raises(ValueError):
        run(artifacts)


def test_rejects_a_second_evaluator_in_the_provenance(artifacts):
    other = _record(line="Living-Proof-Labs/livingproof-evaluator-health@v1.4.1/x.json")
    provenance_file(artifacts).write_text(json.dumps([_record(), other]))
    with pytest.raises(ValueError):
        run(artifacts)


def test_rejects_a_refused_media_phase(artifacts):
    path = provenance_file(artifacts, "scenario-media")
    path.write_text(json.dumps([_record(outcome="refused", exit_code=1)]))
    with pytest.raises(ValueError):
        run(artifacts)


@pytest.mark.parametrize("kind", ["none", "unreadable", "not-a-list"])
def test_rejects_missing_provenance(artifacts, kind):
    path = provenance_file(artifacts)
    if kind == "none":
        path.unlink()
        provenance_file(artifacts, "scenario-media").unlink()
    elif kind == "unreadable":
        path.write_text("{")
    else:
        path.write_text("{}")
    with pytest.raises(ValueError):
        run(artifacts)


@pytest.mark.parametrize(
    "kind",
    [
        "no-results",
        "no-scenario-result",
        "extra-result",
        "wrong-id",
        "kind",
        "version",
        "no-steps",
        "inconclusive",
        "integrity",
        "integrity-not-run",
        "advisory",
        "two-trials",
        "tamper",
        "tamper-thresholds",
        "missing-input",
        "unsafe",
        "no-html",
        "two-reports",
    ],
)
def test_rejects_false_proof(artifacts, kind):
    root = artifacts[0]
    folder = root / "report" / DEFINITION / "stock"
    state = artifacts[2]["source_bundle"]
    item = state["results"][0]
    outcome = scenario(artifacts)
    if kind == "no-results":
        state["results"] = []
    elif kind == "no-scenario-result":
        item["evaluator_results"] = []
    elif kind == "extra-result":
        item["evaluator_results"].append(dict(outcome))
    elif kind == "wrong-id":
        outcome["evaluator"]["id"] = "livingproof-health"
    elif kind == "kind":
        outcome["evaluator"]["kind"] = "advisory"
    elif kind == "version":
        outcome["evaluator"]["version"] = VERSION
    elif kind == "no-steps":
        outcome["scenario"]["steps"] = []
    elif kind == "inconclusive":
        outcome["scenario"]["steps"][0]["verdict"] = "INCONCLUSIVE"
    elif kind == "integrity":
        state["assessment"]["integrity_results"] = {"livingproof-run-integrity": {}}
    elif kind == "integrity-not-run":
        state["assessment"]["integrity_not_run"] = {"evaluator": "x"}
    elif kind == "advisory":
        state["assessment"]["advisory_results"] = {"livingproof-health": {}}
    elif kind == "two-trials":
        state["results"].append(dict(item))
    elif kind == "tamper":
        (folder / "evidence/manifest.json").write_bytes(b"x")
    elif kind == "tamper-thresholds":
        (folder / "thresholds.json").write_bytes(b"x")
    elif kind == "missing-input":
        (folder / "evidence/trials/trial-01.json").unlink()
    elif kind == "unsafe":
        outcome["inputs"][0]["uri"] = "../report.html"
    elif kind == "no-html":
        (folder / "report.html").unlink()
    else:
        other = root / "report" / "second"
        other.mkdir()
        (other / "report.json").write_text("{}")
    with pytest.raises((ValueError, OSError)):
        run(artifacts)


def test_rejects_a_report_that_does_not_show_the_scenario_result(artifacts):
    folder = artifacts[0] / "report" / DEFINITION / "stock"
    (folder / "report.html").write_text("<p>nothing</p>")
    with pytest.raises(ValueError):
        run(artifacts)


@pytest.mark.parametrize("commit", ["", "v1.6.2", "a" * 39, "A" * 40])
def test_rejects_a_commit_that_is_not_a_full_sha(artifacts, commit):
    root, plan, report = artifacts
    (root / "plan.json").write_text(json.dumps(plan))
    (root / "report" / DEFINITION / "stock" / "report.json").write_text(json.dumps(report))
    with pytest.raises(ValueError):
        consumer.verify(root / "plan.json", root / "report", root / "provenance", commit)


WORKFLOW = (ROOT / ".github/workflows/verify.yml").read_text()
ACTION_REPO = "Living-Proof-Labs/verification-reports-action"
ACTION_PIN = re.compile(
    rf"^\s+uses:\s*{re.escape(ACTION_REPO)}"
    rf"(?:/(?P<path>[\w./-]+))?@(?P<ref>\S+)(?:[ \t]+#\s*(?P<comment>\S+))?\s*$",
    re.MULTILINE,
)
_RELEASE_REF = re.compile(r"^(?:[0-9a-f]{40}|v(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*))$")


def _workflow_texts():
    return [path.read_text() for path in sorted((ROOT / ".github/workflows").glob("*.yml"))]


def action_pins(text=None):
    """Every verification-reports-action `uses:` pin in the workflow files, or in `text`."""
    if text is None:
        text = "\n".join(_workflow_texts())
    return list(ACTION_PIN.finditer(text))


def released_action_pin(pins):
    """Require one exact release tag or SHA, the same on every use, comments included."""
    assert pins, "expected a verification-reports-action pin"
    refs = {match.group("ref") for match in pins}
    assert len(refs) == 1, f"Action pins disagree: {sorted(refs)}"
    ref = next(iter(refs))
    assert _RELEASE_REF.fullmatch(ref), ref
    comments = {match.group("comment") or "" for match in pins}
    assert len(comments) == 1, f"Action pin comments disagree: {sorted(comments)}"
    comment = comments.pop()
    if re.fullmatch(r"[0-9a-f]{40}", ref):
        if comment:
            assert _RELEASE_REF.fullmatch(comment) and comment.startswith("v"), comment
    elif comment:
        assert comment == ref, (comment, ref)
    return ref, comment


def job(name):
    body = WORKFLOW.split(f"\n  {name}:\n", 1)[1]
    return re.split(r"^  (?=[\w-]+:\s*$)", body, flags=re.MULTILINE)[0]


def test_smoke_job_uses_the_released_workflow_pinned_by_sha():
    ref, comment = released_action_pin(action_pins())
    smoke = job("smoke")
    smoke_pins = action_pins(smoke)
    assert smoke_pins
    assert released_action_pin(smoke_pins) == (ref, comment)
    assert "needs: verify" in smoke
    assert "definitions: tests/consumer/*.toml" in smoke
    assert "artifact-name: scenario-smoke-report" in smoke
    assert "media: true" in smoke
    assert "comment: false" in smoke


def test_action_pins_fail_when_one_copy_differs():
    pins = action_pins()
    ref, comment = released_action_pin(pins)
    other = "0" * 40 if re.fullmatch(r"[0-9a-f]{40}", ref) else "v0.0.0"
    suffix = f" # {comment}" if comment else ""
    drifted = (
        pins[0].group(0)
        + f"\n    uses: {ACTION_REPO}/.github/workflows/report.yml@{other}{suffix}\n"
    )
    with pytest.raises(AssertionError, match="disagree"):
        released_action_pin(action_pins(drifted))


def test_smoke_grades_the_pinned_g1_not_the_evaluator_repository():
    smoke = job("smoke")
    assert "repository: Living-Proof-Labs/livingproof-unitree-g1" in smoke
    assert "ref: d554c8243a12849dc7fe8acc1921bb3d4e5239a7" in smoke


def test_smoke_declares_only_scenario_at_the_commit_under_test():
    smoke = job("smoke")
    declared = re.findall(r"^\s+evaluators: (.*)$", smoke, flags=re.MULTILINE)
    assert declared == [
        "Living-Proof-Labs/livingproof-evaluator-scenario@"
        "${{ github.event.pull_request.head.sha || github.sha }}/livingproof-evaluator.json"
    ]


def test_smoke_runs_on_same_repository_pull_requests_and_never_on_forks():
    smoke = job("smoke")
    assert "github.event.pull_request.head.repo.full_name == github.repository" in smoke
    assert "pull_request_target" not in WORKFLOW
    assert "secrets: inherit" not in WORKFLOW


def test_smoke_permissions_are_job_scoped():
    assert re.search(r"^permissions:\n  contents: read\n", WORKFLOW, flags=re.MULTILINE)
    smoke = job("smoke")
    assert "contents: read\n      pull-requests: write" in smoke
    proof = job("smoke-proof")
    assert "pull-requests" not in proof
    assert "needs: smoke" in proof


def test_smoke_proof_reads_the_commit_under_test_and_the_scenario_provenance():
    proof = job("smoke-proof")
    assert "ref: ${{ github.event.pull_request.head.sha || github.sha }}" in proof
    assert "persist-credentials: false" in proof
    assert "tools/assert_consumer.py" in proof
    assert "GITHUB_STEP_SUMMARY" in proof
    assert "scenario-smoke-report" in proof
    assert "evaluator-results-livingproof-scenario" in proof
    for line in re.findall(r"^\s+- uses: (\S+)(?: #.*)?$", proof, flags=re.MULTILINE):
        assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", line), line


def test_definition_and_lock_are_the_one_trial_smoke():
    folder = ROOT / "tests/consumer"
    (lock_path,) = folder.glob("*.lock.json")
    lock = json.loads(lock_path.read_bytes())
    definition = folder / lock["definition"]["path"]
    assert hashlib.sha256(definition.read_bytes()).hexdigest() == lock["definition"]["sha256"]
    assert "evaluators" not in lock
    assert lock["plan"]["trials"]["count"] == 1
    assert lock["robot"]["configurations"] == ["stock"]


def test_smoke_proof_cannot_be_masked_by_a_pipe():
    """GitHub's default `bash -e` has no pipefail, so `check | tee` would hide a failed check."""
    proof = job("smoke-proof")
    step = proof.split("- name: Require this commit's successful Scenario result")[1]
    assert "set -euo pipefail" in step
    assert not re.search(r"assert_consumer\.py[^\n]*\|", step)
