# SPDX-License-Identifier: Apache-2.0
"""The published manual includes the Scenario smoke reports from the Verify run."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "docs"))
from reports_section import add_reports, choose_run, place_thresholds  # noqa: E402

DOCS = (ROOT / ".github/workflows/docs.yml").read_text()
VERIFY = (ROOT / ".github/workflows/verify.yml").read_text()
INDEX = (ROOT / "docs/index.md").read_text()
VERIFICATION = (ROOT / "docs/verification.md").read_text()
MKDOCS = (ROOT / "mkdocs.yml").read_text()
REPORTS_URL = "https://docs.livingprooflabs.com/livingproof-evaluator-scenario/reports/"
ACTION_REPO = "Living-Proof-Labs/verification-reports-action"
REPOSITORY = "Living-Proof-Labs/livingproof-evaluator-scenario"
COMMIT = "a" * 40
ARTIFACT_URL = re.compile(r"actions/runs/|actions/artifacts|githubusercontent.com")


def job(text, name):
    body = text.split(f"\n  {name}:\n", 1)[1]
    return re.split(r"^  (?=[\w-]+:\s*$)", body, flags=re.MULTILINE)[0]


def good_run(**changes):
    run = {
        "id": 4242,
        "name": "Verify",
        "path": ".github/workflows/verify.yml",
        "head_sha": COMMIT,
        "head_branch": "main",
        "event": "push",
        "status": "completed",
        "conclusion": "success",
        "repository": {"full_name": REPOSITORY},
        "head_repository": {"full_name": REPOSITORY},
    }
    run.update(changes)
    return run


def fake_api(run, listed=None):
    calls = []

    def api(path):
        calls.append(path)
        if "/runs?" in path:
            return {"workflow_runs": listed if listed is not None else [{"id": run["id"]}]}
        return run

    api.calls = calls
    return api


def reports_tree(parent):
    reports = parent / "reports-site" / "reports"
    (reports / "example-scenario" / "stock" / "runs" / "1").mkdir(parents=True)
    (reports / "index.html").write_text("<!doctype html><title>Reports</title>")
    (reports / "site.json").write_text("{}")
    (reports / "example-scenario" / "stock" / "runs" / "1" / "report.html").write_text("<p>run</p>")
    return reports


def site_html(parent):
    html = parent / "site"
    html.mkdir(parents=True)
    (html / "index.html").write_text("<h1>manual</h1>")
    return html


class TestChooseRun:
    def test_event_run_is_read_and_checked(self):
        api = fake_api(good_run())
        assert choose_run(api, REPOSITORY, COMMIT, "4242") == "4242"
        assert api.calls == [f"repos/{REPOSITORY}/actions/runs/4242"]

    def test_without_an_event_run_the_push_run_for_the_commit_is_looked_up(self):
        api = fake_api(good_run())
        assert choose_run(api, REPOSITORY, COMMIT, "") == "4242"
        assert api.calls == [
            f"repos/{REPOSITORY}/actions/workflows/verify.yml/runs"
            f"?head_sha={COMMIT}&event=push&branch=main&status=success&per_page=1",
            f"repos/{REPOSITORY}/actions/runs/4242",
        ]

    def test_no_run_found_is_refused(self):
        with pytest.raises(ValueError, match="No successful Verify run"):
            choose_run(fake_api(good_run(), listed=[]), REPOSITORY, COMMIT, "")

    def test_a_run_that_is_not_the_published_push_to_main_is_refused(self):
        wrong = {
            "name": "Docs",
            "path": ".github/workflows/docs.yml",
            "head_sha": "b" * 40,
            "head_branch": "feature",
            "event": "pull_request",
            "status": "in_progress",
            "conclusion": "failure",
            "repository": {"full_name": "someone/else"},
            "head_repository": {"full_name": "someone/fork"},
        }
        for key, value in wrong.items():
            with pytest.raises(ValueError, match="expected"):
                choose_run(fake_api(good_run(**{key: value})), REPOSITORY, COMMIT, "4242")

    def test_a_missing_field_is_refused_not_ignored(self):
        for key in ("name", "path", "head_sha", "head_branch", "event", "status", "conclusion"):
            run = good_run()
            del run[key]
            with pytest.raises(ValueError, match="expected"):
                choose_run(fake_api(run), REPOSITORY, COMMIT, "4242")

    @pytest.mark.parametrize("bad", ["0", "01", "4242/../1", "4242?x=1", "abc", "-1", " 4242"])
    def test_the_event_run_must_be_a_plain_number(self, bad):
        with pytest.raises(ValueError, match="run id"):
            choose_run(fake_api(good_run()), REPOSITORY, COMMIT, bad)

    def test_the_commit_must_be_a_full_sha(self):
        with pytest.raises(ValueError, match="commit"):
            choose_run(fake_api(good_run()), REPOSITORY, "main", "")


class TestAddReports:
    def test_the_tree_is_copied_into_the_manual_under_reports(self, tmp_path):
        html = site_html(tmp_path)
        count = add_reports(html, reports_tree(tmp_path), required=True)
        assert count == 3
        assert (
            html / "reports/example-scenario/stock/runs/1/report.html"
        ).read_text() == "<p>run</p>"
        assert (html / "reports/index.html").is_file()

    def test_a_published_build_without_reports_is_refused(self, tmp_path):
        html = site_html(tmp_path)
        for reports in (None, tmp_path / "absent"):
            with pytest.raises(ValueError, match="published"):
                add_reports(html, reports, required=True)
        assert not (html / "reports").exists()

    def test_a_preview_build_may_leave_the_reports_out(self, tmp_path):
        html = site_html(tmp_path)
        assert add_reports(html, None, required=False) == 0
        assert not (html / "reports").exists()

    def test_a_tree_without_its_index_or_marker_is_refused(self, tmp_path):
        html = site_html(tmp_path)
        for name in ("index.html", "site.json"):
            reports = reports_tree(tmp_path)
            (reports / name).unlink()
            with pytest.raises(ValueError, match=name):
                add_reports(html, reports, required=True)
            assert not (html / "reports").exists()
            for path in sorted(reports.rglob("*"), reverse=True):
                path.unlink() if path.is_file() else path.rmdir()

    def test_a_symlink_in_the_tree_is_refused(self, tmp_path):
        html = site_html(tmp_path)
        reports = reports_tree(tmp_path)
        os.symlink("/etc/passwd", reports / "link.html")
        with pytest.raises(ValueError, match="symlink"):
            add_reports(html, reports, required=True)
        assert not (html / "reports").exists()

    def test_a_manual_page_cannot_be_overwritten(self, tmp_path):
        html = site_html(tmp_path)
        (html / "reports").mkdir()
        with pytest.raises(ValueError, match="already"):
            add_reports(html, reports_tree(tmp_path), required=True)

    def test_reverting_add_reports_from_a_required_publish_fails(self, tmp_path):
        html = site_html(tmp_path)
        reports = reports_tree(tmp_path)
        assert add_reports(html, reports, required=True) > 0
        # Dropping the copy leaves a published build without its reports page.
        import shutil

        shutil.rmtree(html / "reports")
        with pytest.raises(ValueError, match="published"):
            add_reports(html, None, required=True)


THRESHOLDS = b'{"limits": {"time_limit": 27.0}}\n'


def run_folder(parent, uri, thresholds=THRESHOLDS, cited=None):
    run = parent / "first" / "stock"
    run.mkdir(parents=True)
    if thresholds is not None:
        (run / "thresholds.json").write_bytes(thresholds)
    digest = cited or hashlib.sha256(THRESHOLDS).hexdigest()
    cites = [
        {"role": "manifest", "uri": "manifest.json", "sha256": "0" * 64},
        {"role": "thresholds", "uri": uri, "sha256": digest},
    ]
    (run / "report.json").write_text(json.dumps({"groups": [{"evaluator": {"files": cites}}]}))
    return run


class TestPlaceThresholds:
    def test_the_media_citation_is_met_with_the_checked_file(self, tmp_path):
        run = run_folder(tmp_path, "media/thresholds.json")
        assert place_thresholds(tmp_path) == [run / "media/thresholds.json"]
        assert (run / "media/thresholds.json").read_bytes() == THRESHOLDS
        assert (run / "thresholds.json").read_bytes() == THRESHOLDS

    def test_a_root_citation_changes_nothing(self, tmp_path):
        run = run_folder(tmp_path, "thresholds.json")
        assert place_thresholds(tmp_path) == []
        assert not (run / "media").exists()

    def test_a_file_that_is_not_the_cited_bytes_is_refused(self, tmp_path):
        run_folder(tmp_path, "media/thresholds.json", cited="f" * 64)
        with pytest.raises(ValueError, match="does not match"):
            place_thresholds(tmp_path)

    def test_a_missing_file_is_refused(self, tmp_path):
        run_folder(tmp_path, "media/thresholds.json", thresholds=None)
        with pytest.raises(ValueError, match="has no thresholds.json"):
            place_thresholds(tmp_path)

    def test_a_cited_file_that_is_already_there_is_left_alone(self, tmp_path):
        run = run_folder(tmp_path, "media/thresholds.json")
        (run / "media").mkdir()
        (run / "media/thresholds.json").write_bytes(b"other")
        assert place_thresholds(tmp_path) == []
        assert (run / "media/thresholds.json").read_bytes() == b"other"

    def test_a_citation_that_leaves_the_run_folder_is_ignored(self, tmp_path):
        run = run_folder(tmp_path, "../thresholds.json")
        assert place_thresholds(tmp_path) == []
        assert not (run.parent / "thresholds.json").exists()


def test_home_page_and_nav_link_to_the_live_reports_not_an_artifact():
    assert "## Latest reports" in INDEX
    assert f"]({REPORTS_URL})" in INDEX
    assert REPORTS_URL in MKDOCS
    assert REPORTS_URL in VERIFICATION
    for text in (INDEX, MKDOCS, VERIFICATION):
        assert not ARTIFACT_URL.search(text)


def test_reports_url_is_the_manual_site_url_plus_reports():
    site_url = re.search(r"^site_url:\s+(\S+)", MKDOCS, flags=re.MULTILINE).group(1)
    assert REPORTS_URL == site_url.rstrip("/") + "/reports/"


def test_docs_deploys_after_successful_verify_on_main_not_on_a_bare_push():
    assert "workflows: [Verify]" in DOCS
    assert "types: [completed]" in DOCS
    assert "branches: [main]" in DOCS
    assert re.search(r"^  push:", DOCS, flags=re.MULTILINE) is None
    deploy = re.sub(r"\s+", " ", job(DOCS, "deploy"))
    for token in (
        "github.event_name == 'workflow_run'",
        "github.event.workflow_run.conclusion == 'success'",
        "github.event.workflow_run.event == 'push'",
        "github.event.workflow_run.head_branch == 'main'",
        "github.event.workflow_run.head_repository.full_name == github.repository",
        "github.event.workflow_run.head_sha == github.sha",
        "github.event_name == 'workflow_dispatch'",
        "github.ref == 'refs/heads/main'",
    ):
        assert token in deploy, token
    # A bare push must not be enough to deploy, or the smoke artifact is missing.
    assert "github.event_name != 'pull_request'" not in job(DOCS, "deploy")
    assert "github.event_name == 'push'" not in job(DOCS, "deploy")


def test_docs_build_reads_actions_only_to_download_the_chosen_verify_run():
    build = job(DOCS, "build")
    assert "contents: read" in build
    assert "actions: read" in build
    assert "pages: write" not in build
    assert "Choose the Verify run that wrote the reports" in build
    assert "python3 tools/docs/reports_section.py select-run" in build
    assert "EVENT_RUN: ${{ github.event.workflow_run.id }}" in build
    assert "PUBLISH_COMMIT: ${{ github.event.workflow_run.head_sha || github.sha }}" in build
    assert "name: scenario-smoke-report" in build
    assert "run-id: ${{ steps.report-run.outputs.id }}" in build
    assert "github-token: ${{ github.token }}" in build


def test_the_site_step_keeps_history_and_lands_outside_the_wiped_site_directory():
    build = job(DOCS, "build")
    assert "python3 tools/docs/reports_section.py add-reports artifacts/site" in build
    assert "task docs:verify" in build
    verify_at = build.index("task docs:verify")
    add_at = build.index("python3 tools/docs/reports_section.py add-reports artifacts/site")
    upload_at = build.index("actions/upload-pages-artifact@")
    assert verify_at < add_at < upload_at
    match = re.search(
        rf"uses: {re.escape(ACTION_REPO)}/site@([0-9a-f]{{40}}) # (v\d+\.\d+\.\d+)",
        build,
    )
    assert match, "docs.yml must pin verification-reports-action/site by SHA and tag"
    assert "restore-history: 'false'" not in build
    assert "restore-history: false" not in build
    assert "output-dir: artifacts/reports-site/reports" in build
    assert "site-url: https://docs.livingprooflabs.com/livingproof-evaluator-scenario/" in build
    assert "upload-artifact: 'false'" in build
    assert "REPORTS_DIR: ${{ steps.reports.outputs.reports-dir }}" in build


def test_docs_and_verify_use_the_same_action_release():
    smoke = job(VERIFY, "smoke")
    site_job = job(VERIFY, "reports-site")
    docs_build = job(DOCS, "build")
    pins = re.findall(
        rf"{re.escape(ACTION_REPO)}(?:/[\w./-]+)?@([0-9a-f]{{40}}) # (v\d+\.\d+\.\d+)",
        "\n".join((smoke, site_job, docs_build)),
    )
    assert pins
    assert len({pin[0] for pin in pins}) == 1
    assert len({pin[1] for pin in pins}) == 1


def test_reports_site_job_proves_the_smoke_can_be_published():
    site_job = job(VERIFY, "reports-site")
    assert "needs: smoke-proof" in site_job
    assert "name: scenario-smoke-report" in site_job
    assert (
        "python3 tools/docs/reports_section.py place-thresholds artifacts/smoke-report" in site_job
    )
    assert "restore-history: 'false'" in site_job or "restore-history: false" in site_job
    assert f"{ACTION_REPO}/site@" in site_job
    assert "site-url: https://docs.livingprooflabs.com/livingproof-evaluator-scenario/" in site_job


def test_both_site_steps_place_the_thresholds_just_before_building():
    for text, name in ((DOCS, "build"), (VERIFY, "reports-site")):
        block = job(text, name)
        placed = "python3 tools/docs/reports_section.py place-thresholds "
        assert placed in block
        # The place step is immediately before the site action, after the download.
        place_at = block.index(placed)
        site_at = block.index(f"{ACTION_REPO}/site@")
        assert place_at < site_at
        assert "download-artifact@" in block[:place_at]
