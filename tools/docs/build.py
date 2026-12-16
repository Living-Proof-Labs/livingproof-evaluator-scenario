# SPDX-License-Identifier: Apache-2.0
"""Stage authored pages and references generated from the installed checkout.

Verify builds the manual for the version the release will tag (#63) and passes it in
as MANUAL_VERSION; the docs workflow installs the package as MANUAL_PACKAGE_VERSION
(the release itself, or <base>.dev<run number> for a preview).
The build refuses an installed package whose version differs, records `version` and,
for a stable release, `release_tag` in build.json, and shows "Docs: v<version>". A
local build has no MANUAL_VERSION, says "development" and is never deployed.
"""

import importlib.metadata
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = "https://github.com/Living-Proof-Labs/livingproof-evaluator-scenario"
STABLE = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
VERSION = re.compile(STABLE.pattern + r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?")
DEVELOPMENT = "development"


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def manual_version(env, installed):
    """The version this manual names, refusing a package installed at another version."""
    version = env.get("MANUAL_VERSION") or DEVELOPMENT
    if version == DEVELOPMENT:
        return version
    if not VERSION.fullmatch(version):
        raise SystemExit(f"Invalid manual build version: {version!r}")
    planned = env.get("MANUAL_PACKAGE_VERSION", "")
    if installed != planned:
        raise SystemExit(
            f"Installed package version {installed!r} is not the planned build version "
            f"{planned!r}; install the package at the release version before building"
        )
    if STABLE.fullmatch(version) and installed != version:
        raise SystemExit(f"Installed package version {installed!r} differs from release {version}")
    return version


def build_identity(version, sha, dirty, package_version, env):
    """The machine-readable build identity published as build.json."""
    edition = (
        "release"
        if STABLE.fullmatch(version)
        else ("development" if version == DEVELOPMENT else "preview")
    )
    identity = {
        "source_commit": sha,
        "source_dirty": dirty,
        "version": version,
        "edition": edition,
        "package_version": package_version,
    }
    if STABLE.fullmatch(version):
        identity["release_tag"] = f"v{version}"
    run_id = env.get("GITHUB_RUN_ID")
    if run_id:
        identity["workflow_run"] = f"{REPO}/actions/runs/{run_id}"
        identity["run_id"] = run_id
        identity["run_attempt"] = env["GITHUB_RUN_ATTEMPT"]
    return identity


def version_page(version, sha, package_version):
    """The manual's Version and source page for one build."""
    source = f"{REPO}/tree/{sha}"
    if STABLE.fullmatch(version):
        label = f"v{version}"
        status = (
            f"This manual is the build of release [v{version}]({REPO}/releases/tag/v{version}). "
            "It is deployed only after that release is published at this commit."
        )
    elif version == DEVELOPMENT:
        label = DEVELOPMENT
        status = (
            "This manual follows the built checkout, not an independently claimed stable release."
        )
    else:
        label = version
        status = "This is a preview build of an unreleased commit; it is not deployed."
    return (
        "# Version and source\n\n"
        f"[Docs: {label}]({source})\n\n"
        f"This manual is from [its source commit]({source}). "
        f"Installed package version: `{package_version}`.\n\n"
        f"{status} Only the current manual is maintained; historical releases remain "
        f"available as [source tags]({REPO}/tags).\n\n"
        "[Machine-readable build identity](build.json). Local uncommitted changes are not "
        "represented by the commit identity; use the CI artifact for review evidence.\n"
    )


def main():
    from livingproof_evaluator_scenario import checks, result

    root = Path("artifacts/docs-source")
    if root.exists():
        shutil.rmtree(root)
    shutil.copytree("docs", root)
    staged = Path(os.environ.get("DOCS_BRAND_CSS") or "artifacts/docs-brand.css")
    if not staged.is_file():
        raise FileNotFoundError(f"Missing staged brand.css at {staged}; set DOCS_BRAND_CSS")
    brand = staged.read_bytes()
    if not brand.strip():
        raise ValueError(f"Staged brand.css at {staged} is empty")
    (root / "assets").mkdir()
    (root / "assets/brand.css").write_bytes(brand)
    sha = output("git", "rev-parse", "HEAD")
    dirty = bool(output("git", "status", "--porcelain"))
    version = manual_version(os.environ, importlib.metadata.version(result.DISTRIBUTION))
    identity = build_identity(version, sha, dirty, result.package_version(), os.environ)
    (root / "build.json").write_text(json.dumps(identity, indent=2) + "\n")
    (root / "version.md").write_text(version_page(version, sha, result.package_version()))
    license_text = Path("LICENSE").read_text()
    (root / "license.md").write_text(
        "# License\n\nRepository content is Apache-2.0. "
        "The fetched shared brand retains its upstream license notice.\n\n```text\n"
        + license_text
        + "\n```\n"
    )
    help_text = output(sys.executable, "-m", "livingproof_evaluator_scenario", "--help")
    reference = "# Reference\n\n## Commands\n\nGenerated from native help.\n\n```text\n"
    reference += help_text + "\n```\n\n## API\n\nGenerated from installed public functions.\n"
    for module in (checks, result):
        reference += f"\n### {module.__name__}\n"
        for name, function in inspect.getmembers(module, inspect.isfunction):
            if not name.startswith("_") and function.__module__ == module.__name__:
                reference += f"\n#### `{name}{inspect.signature(function)}`\n\n"
                reference += (inspect.getdoc(function) or "No function docstring supplied.") + "\n"
    reference += "\n## Tasks\n\nRun from the prepared repository checkout, not a Docker wrapper.\n"
    tasks = json.loads(output("task", "--list", "--json"))["tasks"]
    for task in tasks:
        name = task["name"]
        reference += f"\n### {name}\n\n```text\n" + output("task", name, "--summary") + "\n```\n"
    (root / "reference.md").write_text(reference)


if __name__ == "__main__":
    main()
