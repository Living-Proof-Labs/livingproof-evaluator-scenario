# SPDX-License-Identifier: Apache-2.0
"""Verify versioned report cutover wiring in verify and PR preview workflows."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


def _step_block(text: str, name: str) -> str:
    match = re.search(
        rf"^      - name: {re.escape(name)}\n(.*?)(?=^      - |\Z)",
        text,
        re.MULTILINE | re.DOTALL,
    )
    assert match is not None, f"missing step: {name}"
    return match.group(1)


def _job_block(text: str, job: str) -> str:
    match = re.search(
        rf"^  {re.escape(job)}:\n(.*?)(?=^  [a-z0-9-]+:|\Z)",
        text,
        re.MULTILINE | re.DOTALL,
    )
    assert match is not None, f"missing job: {job}"
    return match.group(1)


def test_versioned_reports_carry_forward_and_preserve_previous() -> None:
    report_prefix = "Living-Proof-Labs/report-action@"
    previous_site = (
        "previous-site: https://docs.livingprooflabs.com/livingproof-evaluator-scenario/"
    )
    deploy_text = _job_block((WORKFLOWS / "verify.yml").read_text(), "deploy")
    assert "recorded-copies-demo" in deploy_text.splitlines()[1]

    download = _step_block(deploy_text, "Download recorded copies preview report")
    assert "name: recorded-copies-report" in download
    assert "continue-on-error: true" in download
    assert "path: ${{ runner.temp }}/scenario-release-viewer" in download

    publish = _step_block(deploy_text, "Publish versioned release reports")
    preserve_release = _step_block(deploy_text, "Preserve published versioned reports")
    pin_match = re.search(rf"uses:\s+{re.escape(report_prefix)}([0-9a-f]{{40}})\b", publish)
    assert pin_match is not None
    pin = pin_match.group(1)
    assert "if: steps.download-report.outcome == 'success'" in publish
    assert "viewer-dir: ${{ runner.temp }}/scenario-release-viewer" in publish
    assert "report-version: ${{ env.MANUAL_VERSION }}" in publish
    assert "if: steps.download-report.outcome != 'success'" in preserve_release
    assert "preserve-previous: 'true'" in preserve_release
    for block in (publish, preserve_release):
        assert f"uses: {report_prefix}{pin}" in block
        assert previous_site in block
        assert "output: ${{ runner.temp }}/release-manual/reports" in block
        assert "upload-artifact: 'false'" in block
        assert "reporter-version: '5.23.0'" in block
        assert "results-version: '4.11.3'" in block

    assemble = _step_block(deploy_text, "Assemble open PR previews")
    assert "overlay-subdir: docs/reports" in assemble
    assemble_idx = deploy_text.index("- name: Assemble open PR previews")
    assert deploy_text.index("- name: Publish versioned release reports") < assemble_idx
    assert deploy_text.index("- name: Preserve published versioned reports") < assemble_idx

    previews_text = (WORKFLOWS / "manual-previews.yml").read_text()
    assert "build-manual@" not in previews_text
    sync_step = _step_block(previews_text, "Sync project dependencies for released manual")
    assert "SETUPTOOLS_SCM_PRETEND_VERSION: ${{ steps.release.outputs.version }}" in sync_step
    assert "task setup" in sync_step
    build = _step_block(previews_text, "Build released manual from verified tag")
    assert "MANUAL_VERSION: ${{ steps.release.outputs.version }}" in build
    assert "MANUAL_PACKAGE_VERSION: ${{ steps.release.outputs.version }}" in build
    assert "task docs:build" in build
    resolve_st = _step_block(previews_text, "Resolve released system-test report artifact")
    assert "scenario-candidate-report-pass-" in resolve_st
    assert "run-id={run_id}" in resolve_st
    include_st = _step_block(previews_text, "Include released system-test report")
    assert "repository: ${{ github.repository }}" in include_st
    assert "run-id: ${{ steps.system-test.outputs.run-id }}" in include_st
    assert "github-token: ${{ github.token }}" in include_st
    assert "artifact-ids: ${{ steps.system-test.outputs.artifact-id }}" in include_st
    assert "merge-multiple: true" in include_st
    assert "path: artifacts/site/system-test" in include_st
    verify = _step_block(previews_text, "Verify released manual from verified tag")
    assert "task docs:verify" in verify
    assert (
        previews_text.index("- name: Build released manual from verified tag")
        < previews_text.index("- name: Resolve released system-test report artifact")
        < previews_text.index("- name: Include released system-test report")
        < previews_text.index("- name: Verify released manual from verified tag")
        < previews_text.index("- name: Preserve published versioned reports")
    )

    preserve = _step_block(previews_text, "Preserve published versioned reports")
    assert f"uses: {report_prefix}{pin}" in preserve
    assert "preserve-previous: 'true'" in preserve
    assert previous_site in preserve
    assert "output: ${{ github.workspace }}/artifacts/site/reports" in preserve
    assert "upload-artifact: 'false'" in preserve
    assert "reporter-version: '5.23.0'" in preserve
    assert "results-version: '4.11.3'" in preserve

    preview_assemble = _step_block(
        previews_text, "Assemble the released manual and open PR previews"
    )
    assert "main-dir: artifacts/site" in preview_assemble
    assert "overlay-subdir: docs/reports" in preview_assemble
    assert previews_text.index(
        "- name: Preserve published versioned reports"
    ) < previews_text.index("- name: Assemble the released manual and open PR previews")
