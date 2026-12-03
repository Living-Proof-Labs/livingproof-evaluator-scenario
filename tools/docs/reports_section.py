# SPDX-License-Identifier: Apache-2.0
"""Choose the Verify run a manual publishes reports from, and add them to the site.

    python tools/docs/reports_section.py select-run
    python tools/docs/reports_section.py download-reset-report artifacts/smoke-report
    python tools/docs/reports_section.py place-thresholds artifacts/smoke-report
    python tools/docs/reports_section.py add-reports artifacts/site

A published manual includes Scenario's reports at <site>/reports/. They come from
the `scenario-smoke-report` artifact of the `Verify` run for the exact commit,
never from a run chosen by an operator input. A normal retry requires an overall
successful push. A reset can use a failed push only if its release and pre-release
verification succeeded and its only failure was assembly of the manual reports.
`add_reports` copies the section the site step built into the rendered manual
after the page checks, so the published bytes include every report.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import tempfile
import urllib.request
import zipfile
from datetime import datetime

WORKFLOW_PATH = ".github/workflows/verify.yml"
WORKFLOW_NAME = "Verify"
COMMIT = re.compile(r"[0-9a-f]{40}")
RUN_ID = re.compile(r"[1-9][0-9]*")
STABLE_TAG = re.compile(r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
REQUIRED = ("index.html", "site.json")


def _expect(what, found, expected):
    if found != expected:
        raise ValueError(f"Verify run {what}: expected {expected!r}, found {found!r}")


def _check_run(run, repository, commit, conclusion="success"):
    _expect("name", run.get("name"), WORKFLOW_NAME)
    _expect("path", (run.get("path") or "").split("@")[0], WORKFLOW_PATH)
    _expect("head_sha", run.get("head_sha"), commit)
    _expect("repository", (run.get("repository") or {}).get("full_name"), repository)
    _expect("head repository", (run.get("head_repository") or {}).get("full_name"), repository)
    _expect("event", run.get("event"), "push")
    _expect("head_branch", run.get("head_branch"), "main")
    _expect("status", run.get("status"), "completed")
    _expect("conclusion", run.get("conclusion"), conclusion)


def choose_run(api, repository, commit, event_run=""):
    """The id of the Verify run whose smoke-report artifact this manual publishes."""
    if not COMMIT.fullmatch(commit):
        raise ValueError(f"The published commit must be a full SHA, found {commit!r}")
    if event_run:
        if not RUN_ID.fullmatch(event_run):
            raise ValueError(f"The event run id must be a plain number, found {event_run!r}")
        run_id = event_run
    else:
        listed = api(
            f"repos/{repository}/actions/workflows/verify.yml/runs"
            f"?head_sha={commit}&event=push&branch=main&status=success&per_page=1"
        )
        runs = listed.get("workflow_runs") or []
        if not runs:
            raise ValueError(
                f"No successful Verify run for {commit} on main in {repository}. "
                "The manual publishes the reports that run wrote."
            )
        run_id = str(runs[0]["id"])
    run = api(f"repos/{repository}/actions/runs/{run_id}")
    _check_run(run, repository, commit)
    return run_id


def _complete_list(response, key):
    items = response.get(key)
    if not isinstance(items, list) or response.get("total_count") != len(items):
        raise ValueError(f"Incomplete {key} evidence for reset")
    return items


def _only(items, predicate, description):
    matches = [item for item in items if predicate(item)]
    if len(matches) != 1:
        raise ValueError(f"Expected exactly one {description} for reset")
    return matches[0]


def _time(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value
    ):
        raise ValueError("Missing or invalid UTC timestamp for reset")
    return datetime.fromisoformat(value)


def choose_reset_report(api, repository, commit, tag):
    """Bind reset to the current release's original verified push and report."""
    if not COMMIT.fullmatch(commit) or not STABLE_TAG.fullmatch(tag):
        raise ValueError("Reset needs an exact commit and stable release tag")
    base = f"repos/{repository}"
    release = api(f"{base}/releases/latest")
    _expect("latest release tag", release.get("tag_name"), tag)
    _expect("release immutable", release.get("immutable"), True)
    _expect("release draft", release.get("draft"), False)
    _expect("release prerelease", release.get("prerelease"), False)
    published = _time(release.get("published_at"))
    runs = _complete_list(
        api(
            f"{base}/actions/workflows/verify.yml/runs"
            f"?head_sha={commit}&event=push&branch=main&per_page=100"
        ),
        "workflow_runs",
    )
    run = _only(runs, lambda run: run.get("head_sha") == commit, "release push")
    run_id = str(run.get("id"))
    attempt = str(run.get("run_attempt"))
    if not RUN_ID.fullmatch(run_id) or not RUN_ID.fullmatch(attempt):
        raise ValueError("Reset needs a numeric release run and attempt")
    _check_run(run, repository, commit, conclusion="failure")
    run_path = f"{base}/actions/runs/{run_id}"
    jobs = _complete_list(api(f"{run_path}/attempts/{attempt}/jobs?per_page=100"), "jobs")

    def job(name, *, prefix=False, conclusion="success"):
        match = _only(
            jobs,
            lambda item: (
                (item.get("name") or "").startswith(name) if prefix else item.get("name") == name
            ),
            name,
        )
        _expect(f"{name} run", str(match.get("run_id")), run_id)
        _expect(f"{name} status", match.get("status"), "completed")
        _expect(f"{name} conclusion", match.get("conclusion"), conclusion)
        return match

    for name in ("verify (amd64,", "verify (arm64,"):
        job(name, prefix=True)
    job("Repository verification gate")
    job("Reports section")
    package = job("release / release")
    if not _time(package.get("started_at")) <= published <= _time(package.get("completed_at")):
        raise ValueError("The original attempt did not publish the exact stable release")
    collect = job("Released Reports Action / Scenario only / collect")
    provenance = job("Scenario smoke provenance")
    manual = job("manual-release / build", conclusion="failure")
    failures = [
        step.get("name") for step in manual.get("steps", []) if step.get("conclusion") == "failure"
    ]
    _expect("manual failed steps", failures, ["Build the reports section"])
    _expect(
        "failed original jobs",
        [item.get("name") for item in jobs if item.get("conclusion") == "failure"],
        ["manual-release / build"],
    )
    artifacts = _complete_list(api(f"{run_path}/artifacts?per_page=100"), "artifacts")
    report = _only(artifacts, lambda a: a.get("name") == "scenario-smoke-report", "smoke report")
    artifact_id = str(report.get("id"))
    if not RUN_ID.fullmatch(artifact_id):
        raise ValueError("Reset needs a numeric smoke report artifact ID")
    digest = report.get("digest") or ""
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("The exact smoke report has no GitHub SHA-256 integrity record")
    _expect("report expired", report.get("expired"), False)
    producer = report.get("workflow_run") or {}
    _expect("report run", str(producer.get("id")), run_id)
    _expect("report branch", producer.get("head_branch"), "main")
    _expect("report commit", producer.get("head_sha"), commit)
    repo_id = (run.get("repository") or {}).get("id")
    if not isinstance(repo_id, int) or repo_id < 1:
        raise ValueError("Reset needs the exact repository ID")
    _expect("report repository", producer.get("repository_id"), repo_id)
    _expect("report head repository", producer.get("head_repository_id"), repo_id)
    created = _time(report.get("created_at"))
    if not _time(collect.get("started_at")) <= created <= _time(provenance.get("started_at")):
        raise ValueError("The smoke report does not belong to the verified release attempt")
    return run_id, artifact_id, digest


def fetch_reset_report(download, repository, artifact_id, digest, token, destination):
    """Verify original ZIP bytes before staging the Actions archive at its native root."""
    if (
        repository != "Living-Proof-Labs/livingproof-evaluator-scenario"
        or not RUN_ID.fullmatch(artifact_id)
        or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
    ):
        raise ValueError("Invalid artifact identity or expected digest")
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() or destination.is_symlink():
        raise ValueError("Reset report destination must not already exist")
    with tempfile.TemporaryDirectory(
        prefix=".scenario-reset-", dir=destination.parent
    ) as directory:
        temporary = Path(directory)
        compressed = temporary / "original.zip"
        root = temporary / "report"
        root.mkdir()
        url = f"https://api.github.com/repos/{repository}/actions/artifacts/{artifact_id}/zip"
        if "sha256:" + download(url, token, compressed) != digest:
            raise ValueError("Original report ZIP digest mismatch")
        with zipfile.ZipFile(compressed) as archive:
            entries = archive.infolist()
            if not 0 < len(entries) <= 10000 or sum(e.file_size for e in entries) > 128 * 1024**2:
                raise ValueError("Original report ZIP exceeds extraction bounds")
            seen = set()
            for entry in entries:
                name = entry.orig_filename.rstrip("/") if entry.is_dir() else entry.orig_filename
                path = PurePosixPath(name)
                mode = stat.S_IFMT(entry.external_attr >> 16)
                if (
                    path.is_absolute()
                    or ".." in path.parts
                    or "\\" in name
                    or "\0" in name
                    or name in ("", ".")
                    or str(path) != name
                    or path in seen
                    or mode not in (0, stat.S_IFDIR if entry.is_dir() else stat.S_IFREG)
                ):
                    raise ValueError("Unsafe or duplicate original report ZIP path")
                seen.add(path)
                target = root / path
                if entry.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(entry) as source, target.open("xb") as output:
                        shutil.copyfileobj(source, output)
        if not any(root.glob("*/*/report.json")):
            raise ValueError("Original report ZIP has no report at its native root")
        root.rename(destination)


def add_reports(html, reports, required=False):
    """Copy the built reports section to html/reports. Returns the number of files copied."""
    html = Path(html)
    if reports is None or not Path(reports).is_dir():
        if required:
            raise ValueError("A published manual includes the reports section, and none was built")
        return 0
    reports = Path(reports)
    for name in REQUIRED:
        if not (reports / name).is_file():
            raise ValueError(f"The reports section has no {name}")
    if any(path.is_symlink() for path in reports.rglob("*")):
        raise ValueError("The reports section must not contain a symlink")
    target = html / "reports"
    if target.exists():
        raise ValueError("The manual already has a reports path")
    shutil.copytree(reports, target, symlinks=False)
    return sum(1 for path in target.rglob("*") if path.is_file())


def _api(token):
    def call(path):
        request = urllib.request.Request(
            f"https://api.github.com/{path}",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)

    return call


def _cited(node):
    """Every thresholds citation in a report: its uri and the digest it names."""
    if isinstance(node, dict):
        if node.get("role") == "thresholds" and isinstance(node.get("uri"), str):
            yield node["uri"], node.get("sha256")
        for value in node.values():
            yield from _cited(value)
    elif isinstance(node, list):
        for value in node:
            yield from _cited(value)


def place_thresholds(runs):
    """Put the thresholds a report cites under media/ where the cited path expects them.

    One evaluator route cites `media/thresholds.json`. The Action's collect step writes the
    file at the run folder root, where the other route cites it, and the reporter's site
    command refuses a citation it cannot find. The root file is copied
    only when its bytes are the cited digest. Nothing else is moved, an existing file is
    left alone, and a citation that leaves the run folder is ignored.
    """
    placed = []
    for report in sorted(Path(runs).glob("*/*/report.json")):
        folder = report.parent
        for uri, digest in sorted(set(_cited(json.loads(report.read_text())))):
            parts = Path(uri).parts
            if uri == "thresholds.json" or len(parts) != 2 or parts[0] != "media":
                continue
            if parts[1] != "thresholds.json":
                continue
            target = folder / uri
            if target.exists():
                continue
            source = folder / "thresholds.json"
            if not source.is_file():
                raise ValueError(f"{folder}: cites {uri} but has no thresholds.json")
            if hashlib.sha256(source.read_bytes()).hexdigest() != digest:
                raise ValueError(f"{folder}: thresholds.json does not match the digest of {uri}")
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(source, target)
            placed.append(target)
    return placed


def main(argv):
    if len(argv) == 2 and argv[0] == "download-reset-report":
        from reports_backup import download
        from reports_restore import SiteError

        env = os.environ
        try:
            fetch_reset_report(
                download,
                env["GITHUB_REPOSITORY"],
                env["REPORT_ARTIFACT_ID"],
                env["REPORT_ARTIFACT_DIGEST"],
                env["GITHUB_TOKEN"],
                argv[1],
            )
        except (OSError, ValueError, zipfile.BadZipFile, SiteError) as error:
            raise SystemExit(str(error)) from None
        return
    if len(argv) == 2 and argv[0] == "place-thresholds":
        try:
            for target in place_thresholds(argv[1]):
                print(f"Placed {target}")
        except ValueError as error:
            raise SystemExit(str(error)) from None
        return
    if len(argv) == 2 and argv[0] == "add-reports":
        try:
            count = add_reports(
                argv[1],
                os.environ.get("REPORTS_DIR") or None,
                required=True,
            )
        except ValueError as error:
            raise SystemExit(str(error)) from None
        print(f"Reports section: {count} files published under reports/")
        return
    if argv != ["select-run"]:
        raise SystemExit(
            "usage: reports_section.py select-run | download-reset-report RUNS_DIR | "
            "place-thresholds RUNS_DIR | "
            "add-reports SITE_DIR"
        )
    env = os.environ
    try:
        api = _api(env["GITHUB_TOKEN"])
        repository = env["GITHUB_REPOSITORY"]
        commit = env["PUBLISH_COMMIT"]
        tag = env.get("RESET_RELEASE_TAG")
        if tag:
            run_id, artifact_id, digest = choose_reset_report(api, repository, commit, tag)
        else:
            run_id = choose_run(api, repository, commit, env.get("EVENT_RUN", ""))
            artifact_id = None
    except ValueError as error:
        raise SystemExit(str(error)) from None
    with open(env["GITHUB_OUTPUT"], "a") as output:
        output.write(f"id={run_id}\n")
        if artifact_id:
            output.write(f"artifact-id={artifact_id}\nartifact-digest={digest}\n")
    print(f"Publishing the reports of Verify run {run_id}")


if __name__ == "__main__":
    main(sys.argv[1:])
