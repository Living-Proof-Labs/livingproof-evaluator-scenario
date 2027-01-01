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
    image_pattern = (
        r"image: ghcr\.io/living-proof-labs/livingproof:"
        r"([0-9]+\.[0-9]+\.[0-9]+@sha256:[0-9a-f]{64})\b"
    )
    for block in (publish, preserve_release):
        assert f"uses: {report_prefix}{pin}" in block
        assert previous_site in block
        assert "output: ${{ runner.temp }}/release-manual/reports" in block
        assert "upload-artifact: 'false'" in block
        assert re.search(image_pattern, block) is not None
        assert "reporter-version:" not in block
        assert "results-version:" not in block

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
    assert "github-pages-v{version}-{sha}-{run_id}-{attempt}" in resolve_st
    assert "source=system-test" in resolve_st
    assert "source=pages-tar" in resolve_st
    assert "run-id={run_id}" in resolve_st
    include_st = _step_block(previews_text, "Include released system-test report")
    assert "steps.system-test.outputs.source == 'system-test'" in include_st
    assert "repository: ${{ github.repository }}" in include_st
    assert "run-id: ${{ steps.system-test.outputs.run-id }}" in include_st
    assert "github-token: ${{ github.token }}" in include_st
    assert "artifact-ids: ${{ steps.system-test.outputs.artifact-id }}" in include_st
    assert "merge-multiple: true" in include_st
    assert "path: artifacts/site/system-test" in include_st
    dl_pages = _step_block(
        previews_text, "Download released Pages archive for system-test fallback"
    )
    assert "steps.system-test.outputs.source == 'pages-tar'" in dl_pages
    assert "path: ${{ runner.temp }}/released-pages-tar" in dl_pages
    extract_st = _step_block(
        previews_text, "Extract released system-test report from Pages archive"
    )
    assert "steps.system-test.outputs.source == 'pages-tar'" in extract_st
    assert "ARCHIVE_PATH: ${{ runner.temp }}/released-pages-tar/artifact.tar" in extract_st
    verify = _step_block(previews_text, "Verify released manual from verified tag")
    assert "task docs:verify" in verify
    assert (
        previews_text.index("- name: Build released manual from verified tag")
        < previews_text.index("- name: Resolve released system-test report artifact")
        < previews_text.index("- name: Include released system-test report")
        < previews_text.index("- name: Download released Pages archive for system-test fallback")
        < previews_text.index("- name: Extract released system-test report from Pages archive")
        < previews_text.index("- name: Verify released manual from verified tag")
        < previews_text.index("- name: Preserve published versioned reports")
    )

    preserve = _step_block(previews_text, "Preserve published versioned reports")
    assert f"uses: {report_prefix}{pin}" in preserve
    assert "preserve-previous: 'true'" in preserve
    assert previous_site in preserve
    assert "output: ${{ github.workspace }}/artifacts/site/reports" in preserve
    assert "upload-artifact: 'false'" in preserve
    assert re.search(image_pattern, preserve) is not None
    assert "reporter-version:" not in preserve
    assert "results-version:" not in preserve

    preview_assemble = _step_block(
        previews_text, "Assemble the released manual and open PR previews"
    )
    assert "main-dir: artifacts/site" in preview_assemble
    assert "overlay-subdir: docs/reports" in preview_assemble
    assert previews_text.index(
        "- name: Preserve published versioned reports"
    ) < previews_text.index("- name: Assemble the released manual and open PR previews")


def test_renovate_tracks_versioned_report_images() -> None:
    """Renovate must extract report-action image pins and exclude -development tags."""
    import json

    renovate = json.loads((ROOT / "renovate.json").read_text(encoding="utf-8"))
    image_re = re.compile(
        r"^[ \t]+image:[ \t]+(ghcr\.io/living-proof-labs/livingproof:"
        r"[0-9]+\.[0-9]+\.[0-9]+@sha256:[0-9a-f]{64})[ \t]*$",
        re.MULTILINE,
    )
    targets = {
        ".github/workflows/verify.yml": 2,
        ".github/workflows/manual-previews.yml": 1,
    }
    for rel_path, expected_count in targets.items():
        text = (ROOT / rel_path).read_text(encoding="utf-8")
        expected_refs = image_re.findall(text)
        assert len(expected_refs) == expected_count
        matched = []
        for manager in renovate.get("customManagers", []):
            file_patterns = [
                re.compile(p.strip("/")) for p in manager.get("managerFilePatterns", [])
            ]
            if not any(p.fullmatch(rel_path) for p in file_patterns):
                continue
            for pattern in manager.get("matchStrings", []):
                py_pattern = pattern.replace("(?<", "(?P<")
                for m in re.finditer(py_pattern, text):
                    matched.append((manager, m.groupdict()))
        assert len(matched) == expected_count
        for (manager, groups), ref in zip(matched, expected_refs, strict=True):
            assert manager["depNameTemplate"] == "ghcr.io/living-proof-labs/livingproof"
            assert manager["datasourceTemplate"] == "docker"
            assert manager["versioningTemplate"] == "docker"
            expected_version, expected_digest = ref.split(":", 1)[1].split("@", 1)
            assert groups["currentValue"] == expected_version
            assert groups["currentDigest"] == expected_digest
            dev_text = text.replace(f"{expected_version}@", f"{expected_version}-development@")
            py_pattern = manager["matchStrings"][0].replace("(?<", "(?P<")
            assert not re.search(py_pattern, dev_text)

    allowed_rules = [
        rule
        for rule in renovate.get("packageRules", [])
        if rule.get("matchManagers") == ["custom.regex"]
        and rule.get("matchDatasources") == ["docker"]
        and rule.get("matchPackageNames") == ["ghcr.io/living-proof-labs/livingproof"]
    ]
    assert len(allowed_rules) == 1
    allowed = re.compile(allowed_rules[0]["allowedVersions"].strip("/"))
    assert allowed.fullmatch("17.9.38")
    assert not allowed.fullmatch("17.9.38-development")


def test_extract_system_test_fallback_script(tmp_path) -> None:
    import io
    import os
    import subprocess
    import sys
    import tarfile
    import textwrap

    previews_text = (WORKFLOWS / "manual-previews.yml").read_text()
    step_text = _step_block(previews_text, "Extract released system-test report from Pages archive")
    script = textwrap.dedent(step_text.split("<<'PY'\n", 1)[1].rsplit("\n          PY", 1)[0])

    def make_tar(path, entries):
        with tarfile.open(path, "w") as tf:
            for name, content, kind in entries:
                info = tarfile.TarInfo(name=name)
                if kind == "symlink":
                    info.type = tarfile.SYMTYPE
                    info.linkname = content
                    tf.addfile(info)
                elif kind == "link":
                    info.type = tarfile.LNKTYPE
                    info.linkname = content
                    tf.addfile(info)
                elif kind == "fifo":
                    info.type = tarfile.FIFOTYPE
                    tf.addfile(info)
                else:
                    data = content.encode()
                    info.size = len(data)
                    tf.addfile(info, io.BytesIO(data))

    def run_case(name, entries):
        archive = tmp_path / f"{name}.tar"
        work = tmp_path / name
        work.mkdir()
        make_tar(archive, entries)
        res = subprocess.run(
            [sys.executable, "-c", script],
            cwd=work,
            env={**os.environ, "ARCHIVE_PATH": str(archive)},
            capture_output=True,
            text=True,
            check=False,
        )
        return work, res

    good_work, res = run_case(
        "good",
        [
            ("./index.html", "<html>manual</html>", "file"),
            ("./system-test/index.html", "<html>st</html>", "file"),
            ("./system-test/nested/data.json", "{}", "file"),
            ("./system-test/../outside.txt", "blocked", "file"),
        ],
    )
    assert res.returncode == 0, res.stderr
    assert (good_work / "artifacts/site/system-test/index.html").read_text() == "<html>st</html>"
    assert (good_work / "artifacts/site/system-test/nested/data.json").read_text() == "{}"
    assert not (good_work / "artifacts/site/index.html").exists()
    assert not (good_work / "artifacts/site/outside.txt").exists()

    for bad_name, bad_entry in (
        ("symlink", ("./system-test/evil", "/etc/passwd", "symlink")),
        ("hardlink", ("./system-test/evil", "./index.html", "link")),
        ("fifo", ("./system-test/pipe", "", "fifo")),
    ):
        _, res = run_case(
            bad_name,
            [("./system-test/index.html", "<html>st</html>", "file"), bad_entry],
        )
        assert res.returncode != 0, bad_name
        assert "Unsupported tar member type" in res.stderr

    _, res = run_case("missing", [("./index.html", "<html>manual</html>", "file")])
    assert res.returncode != 0
    assert "system-test/index.html" in res.stderr
