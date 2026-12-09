# SPDX-License-Identifier: Apache-2.0
"""Pin the release-first wiring that tests/test_manual_release.py leaves to review (#63, #69).

These run the real shell and Python steps from the workflows against stubbed inputs, or pin
a setting the other tests only read through: main runs are never cancelled, the gate skips
only what each event may skip, the Pages retry replays the release tag, the manual job may
call the build's permissions, the reports are built for the source commit, and the plan and
the Pages tar are bound to the exact commit, run, attempt and version.
"""

import hashlib
import json
import os
import re
import subprocess
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
VERIFY = (ROOT / ".github/workflows/verify.yml").read_text()
DOCS = (ROOT / ".github/workflows/docs.yml").read_text()
SHA = "a" * 40
OTHER = "b" * 40
EXPECTED_SKIPS = {
    "push": ["manual", "version"],
    "workflow_dispatch": ["package-candidate", "reports-site", "smoke", "smoke-proof", "verify"],
    "merge_group": ["manual", "version"],
}


def job(text, name):
    body = text.split(f"\n  {name}:\n", 1)[1]
    return re.split(r"^  (?=[\w-]+:\s*$)", body, flags=re.MULTILINE)[0]


def steps(block):
    return re.split(r"^      - ", block.split("\n    steps:\n", 1)[1], flags=re.MULTILINE)[1:]


def step(block, name):
    return next(s for s in steps(block) if s.startswith(f"name: {name}\n"))


def mapping(block, key, indent=4):
    inner = " " * (indent + 2)
    found = re.search(
        rf"^{' ' * indent}{re.escape(key)}:\n((?:{inner}\S.*\n)*)", block, flags=re.MULTILINE
    )
    assert found, key
    return dict(re.findall(rf"^{inner}([\w-]+): (.+)$", found.group(1), flags=re.MULTILINE))


def run_script(block, name):
    """The shell of one step's `run: |` block, dedented."""
    text = step(block, name)
    body = re.search(r"^        run: \|\n((?:          .*\n?|\n)+)", text, flags=re.MULTILINE)
    assert body, name
    return textwrap.dedent(body.group(1))


def bash(script, cwd, env):
    return subprocess.run(
        ["bash", "-c", script],
        cwd=cwd,
        env=dict(os.environ, **env),
        capture_output=True,
        text=True,
        check=False,
    )


def test_main_runs_are_never_cancelled_only_pull_requests_are():
    # A newer push cancelled the release run of the commit before it, so a tag could be
    # published without the smoke proof or the deploy (the #66 and #68 sequence).
    top = VERIFY.split("\nconcurrency:\n", 1)[1].split("\njobs:\n", 1)[0]
    assert re.findall(r"^  cancel-in-progress: (.+)$", top, flags=re.MULTILINE) == [
        "${{ github.event_name == 'pull_request' }}"
    ]


def test_the_pages_retry_replays_the_release_tag_it_is_given():
    on = VERIFY.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert re.search(r"^  workflow_dispatch:\n    inputs:\n      release_tag:\n", on, re.M)
    assert re.search(r"^      release_tag:\n(?:        .*\n)*?        required: true$", on, re.M)
    assert mapping(job(VERIFY, "version"), "with") == {
        "replay-tag": "${{ inputs.release_tag || '' }}"
    }


def test_the_manual_job_grants_what_the_called_build_declares():
    # A called workflow cannot be granted more than its caller; a Pages retry needs actions: read.
    wanted = {"contents": "read", "actions": "read"}
    assert mapping(job(VERIFY, "manual"), "permissions") == wanted
    assert mapping(job(DOCS, "build"), "permissions") == wanted


def test_the_main_manual_is_built_only_for_a_release_published_at_this_commit():
    when = " ".join(
        re.search(r"^    if: >-\n((?:      .*\n)+)", job(VERIFY, "manual-release"), re.M)
        .group(1)
        .split()
    )
    assert "needs.release.outputs.draft-created == 'true'" in when
    assert "needs.publish-release.result == 'success'" in when
    assert "needs.release.outputs.version != ''" in when
    assert "needs.release.outputs.commit == github.sha" in when


def test_the_reports_are_built_for_the_source_commit_not_the_merge_ref():
    # In a pull request github.sha is the merge ref, which is not the commit the report names.
    # Site consumes the already-rendered report selected for the exact source commit.
    selection = next(s for s in steps(job(DOCS, "build")) if "reports_section.py select-run" in s)
    assert "PUBLISH_COMMIT: ${{ inputs.source-commit }}" in selection
    assert "github.sha" not in selection


def gate(results, event):
    block = job(VERIFY, "verification-gate")
    script = re.search(r"python3 - <<'PYTHON'\n(.*?)\n\s*PYTHON", block, flags=re.DOTALL).group(1)
    allowed = re.search(r"ALLOWED_SKIPS: '([^']*)'", block).group(1)
    env = dict(
        os.environ,
        NEEDS_JSON=json.dumps({k: {"result": v} for k, v in results.items()}),
        ALLOWED_SKIPS=allowed,
        GITHUB_EVENT_NAME=event,
    )
    run = subprocess.run(
        ["python3", "-c", textwrap.dedent(script)], env=env, capture_output=True, text=True
    )
    return run.returncode == 0


def test_the_gate_skips_are_exactly_the_documented_ones():
    block = job(VERIFY, "verification-gate")
    declared = json.loads(re.search(r"ALLOWED_SKIPS: '([^']*)'", block).group(1))
    assert {event: sorted(jobs) for event, jobs in declared.items()} == EXPECTED_SKIPS


@pytest.mark.parametrize(
    ("event", "skipped", "passes"),
    [
        ("merge_group", ["version", "manual"], True),
        ("merge_group", ["version", "manual", "smoke-proof"], False),
        ("merge_group", ["smoke"], False),
        ("pull_request", ["manual"], False),
        ("pull_request", ["version"], False),
        ("push", ["version", "manual"], True),
        ("push", ["manual"], True),
        ("push", ["smoke-proof"], False),
        (
            "workflow_dispatch",
            ["verify", "package-candidate", "smoke", "smoke-proof", "reports-site"],
            True,
        ),
        (
            "workflow_dispatch",
            ["verify", "package-candidate", "smoke", "smoke-proof", "reports-site", "manual"],
            False,
        ),
        (
            "workflow_dispatch",
            ["verify", "package-candidate", "smoke", "smoke-proof", "reports-site", "version"],
            False,
        ),
    ],
)
def test_the_gate_lets_each_event_skip_only_its_own_jobs(event, skipped, passes):
    jobs = [
        "verify",
        "version",
        "package-candidate",
        "manual",
        "smoke",
        "smoke-proof",
        "reports-site",
    ]
    results = {j: "skipped" if j in skipped else "success" for j in jobs}
    assert gate(results, event) is passes


def git_repo(path):
    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
        "GIT_CONFIG_GLOBAL": os.devnull,
    }
    subprocess.run(["git", "init", "-q"], cwd=path, env=dict(os.environ, **env), check=True)
    subprocess.run(
        ["git", "commit", "-q", "--allow-empty", "-m", "x"],
        cwd=path,
        env=dict(os.environ, **env),
        check=True,
    )
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=path, text=True).strip()


def plan_env(head, **changes):
    env = {
        "SOURCE_SHA": head,
        "EVENT_SHA": head,
        "PLAN_RUN": "42",
        "PLAN_ATTEMPT": "1",
        "MANUAL_VERSION": "1.7.1",
        "GITHUB_RUN_ID": "42",
        "GITHUB_RUN_ATTEMPT": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
    }
    env.update(changes)
    return env


PLAN_STEP = "Bind the read-only release plan to the exact checkout and attempt"


def test_the_plan_binds_to_the_exact_checkout_run_and_attempt(tmp_path):
    script = run_script(job(DOCS, "build"), PLAN_STEP)
    head = git_repo(tmp_path)
    assert bash(script, tmp_path, plan_env(head)).returncode == 0
    for label, changes in (
        ("source is not the event commit", {"SOURCE_SHA": OTHER}),
        ("event is not the source commit", {"EVENT_SHA": OTHER}),
        ("source and event are not the checkout", {"SOURCE_SHA": OTHER, "EVENT_SHA": OTHER}),
        ("source is not a full commit", {"SOURCE_SHA": head[:12], "EVENT_SHA": head[:12]}),
        ("plan is from another run", {"PLAN_RUN": "41"}),
        ("plan is from another attempt", {"PLAN_ATTEMPT": "2"}),
        ("no version is planned", {"MANUAL_VERSION": ""}),
    ):
        assert bash(script, tmp_path, plan_env(head, **changes)).returncode != 0, label


def test_reset_plan_requires_an_explicit_current_main_retry_at_the_planned_tag(tmp_path):
    script = run_script(job(DOCS, "build"), PLAN_STEP)
    head = git_repo(tmp_path)
    reset = {
        "RESET_REPORT_HISTORY": "true",
        "RESET_RELEASE_TAG": "v1.7.1",
        "GITHUB_REPOSITORY": "Living-Proof-Labs/livingproof-evaluator-scenario",
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_REF": "refs/heads/main",
    }
    assert bash(script, tmp_path, plan_env(head, **reset)).returncode == 0
    for key, wrong in (
        ("RESET_RELEASE_TAG", "v1.7.0"),
        ("GITHUB_REPOSITORY", "someone/fork"),
        ("GITHUB_EVENT_NAME", "push"),
        ("GITHUB_REF", "refs/heads/feature"),
    ):
        assert bash(script, tmp_path, plan_env(head, **{**reset, key: wrong})).returncode != 0


PACKAGE_STEP = "Package Pages from the verified source"


def identity(**changes):
    value = {
        "source_commit": SHA,
        "source_dirty": False,
        "version": "1.7.1",
        "release_tag": "v1.7.1",
        "run_id": "42",
        "run_attempt": "1",
    }
    value.update(changes)
    return value


def package(tmp_path, build):
    site = tmp_path / "artifacts/site"
    site.mkdir(parents=True)
    (site / "index.html").write_text("<p>manual</p>\n")
    (site / "build.json").write_text(json.dumps(build))
    runner = tmp_path / "runner"
    runner.mkdir()
    output = tmp_path / "output"
    output.write_text("")
    env = {
        "SOURCE_SHA": SHA,
        "MANUAL_VERSION": "1.7.1",
        "GITHUB_RUN_ID": "42",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_OUTPUT": str(output),
        "RUNNER_TEMP": str(runner),
    }
    script = run_script(job(DOCS, "build"), PACKAGE_STEP)
    return bash(script, tmp_path, env), output, runner


def test_the_pages_tar_is_sealed_with_the_identity_it_was_built_for(tmp_path):
    run, output, runner = package(tmp_path, identity())
    assert run.returncode == 0, run.stderr
    sealed = dict(line.split("=", 1) for line in output.read_text().splitlines())
    digest = hashlib.sha256((runner / "artifact.tar").read_bytes()).hexdigest()
    assert sealed == {
        "attempt": "1",
        "name": "github-pages-1",
        "commit": SHA,
        "version": "1.7.1",
        "run": "42",
        "sha256": digest,
    }


@pytest.mark.parametrize(
    "changes",
    [
        {"source_commit": OTHER},
        {"version": "1.7.0"},
        {"version": "development"},
        {"run_id": "41"},
        {"run_attempt": "2"},
        {"source_dirty": True},
        {"source_dirty": None},
    ],
)
def test_a_manual_built_for_another_identity_is_not_sealed(tmp_path, changes):
    run, output, runner = package(tmp_path, identity(**changes))
    assert run.returncode != 0
    assert output.read_text() == ""
    assert not (runner / "artifact.tar").exists()


def test_the_inlined_release_read_is_the_tested_script():
    # The deploy job has no contents permission, so it carries a copy of the script that
    # tests/test_read_release.py exercises. The copy must stay the same bytes.
    inlined = re.search(r"<<'READ_RELEASE_SH'\n(.*?)\n {10}READ_RELEASE_SH\n", VERIFY, re.S)
    assert inlined
    script = (ROOT / "scripts/read-release.sh").read_text()
    assert textwrap.dedent(inlined.group(1)).strip() == script.strip()
