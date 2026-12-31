# SPDX-License-Identifier: Apache-2.0
"""The manual is release-first (#63): built for the release version, deployed after it.

Copied from livingproof-evaluator-run's release-to-manual contract. The live manual
showed a hatch-vcs development version because Docs built on every push before the
release tagged the commit. These tests pin the order version -> manual -> release ->
deploy, the version wiring between them, and the build's refusal of any other version.
"""

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "docs"))
import build  # noqa: E402

WORKFLOWS = ROOT / ".github" / "workflows"
VERIFY = (WORKFLOWS / "verify.yml").read_text()
DOCS = (WORKFLOWS / "docs.yml").read_text()
SHA = "c" * 40
LOCK = {"repository": "r", "commit": "b" * 40, "path": "p", "sha256": "0" * 64}
COMMIT_SHA = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{40}(?![0-9a-fA-F])")


def _visible_markdown(text):
    return re.sub(r"\[([^\]]+)\](\([^)]+\))", r"\1", text)


def test_authored_manual_pages_name_versions_not_commit_shas():
    """Visible manual text names versions; commit SHAs stay in link targets (#85)."""
    for name in ("docs/verification.md", "docs/contribute.md"):
        raw = (ROOT / name).read_text()
        visible = _visible_markdown(raw)
        assert not COMMIT_SHA.findall(visible), name
    # contribute.md links to a pinned commit; verification.md no longer links to any.
    assert COMMIT_SHA.findall((ROOT / "docs/contribute.md").read_text())


def job(text, name):
    body = text.split(f"\n  {name}:\n", 1)[1]
    return re.split(r"^  (?=[\w-]+:\s*$)", body, flags=re.MULTILINE)[0]


def jobs(text):
    return re.findall(r"^  ([\w-]+):\s*$", text.split("\njobs:\n", 1)[1], flags=re.MULTILINE)


def needs(block):
    found = re.search(r"^    needs: (?:\[([^\]]*)\]|(\S+))$", block, flags=re.MULTILINE)
    assert found, block[:200]
    return {n.strip() for n in (found.group(1) or found.group(2)).split(",")}


def scalar(block, key, indent=4):
    found = re.search(rf"^{' ' * indent}{re.escape(key)}: (.+)$", block, flags=re.MULTILINE)
    return found and found.group(1).strip()


def condition(block):
    """A job's folded `if: >-` condition, on one line."""
    found = re.search(r"^    if: >-\n((?:      .*\n)+)", block, flags=re.MULTILINE)
    assert found, block[:200]
    return " ".join(found.group(1).split())


def mapping(block, key, indent=4):
    inner = " " * (indent + 2)
    found = re.search(
        rf"^{' ' * indent}{re.escape(key)}:\n((?:{inner}\S.*\n)*)", block, flags=re.MULTILINE
    )
    assert found, key
    return dict(re.findall(rf"^{inner}([\w-]+): (.+)$", found.group(1), flags=re.MULTILINE))


def steps(block):
    return re.split(r"^      - ", block.split("\n    steps:\n", 1)[1], flags=re.MULTILINE)[1:]


def step(block, name):
    return next(s for s in steps(block) if s.startswith(f"name: {name}\n"))


def test_docs_is_only_called_by_verify_never_on_its_own_push_or_run():
    # A Docs workflow on push or workflow_run deployed before the release tag existed.
    on = DOCS.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert re.findall(r"^  ([\w_]+):", on, flags=re.MULTILINE) == ["workflow_call"]
    assert "\npermissions:\n  contents: read\njobs:\n" in DOCS
    assert jobs(DOCS) == ["build", "verify-pages-artifact"]
    assert "pages: write" not in DOCS
    assert "actions/deploy-pages@" not in DOCS
    assert sorted(p.name for p in WORKFLOWS.glob("*.yml") if "deploy-pages@" in p.read_text()) == [
        "manual-previews.yml",
        "verify.yml",
    ]


def test_manual_is_built_for_the_planned_version():
    version = job(VERIFY, "version")
    assert mapping(version, "permissions") == {"contents": "read"}
    manual = job(VERIFY, "manual")
    assert scalar(manual, "uses") == "./.github/workflows/docs.yml"
    assert needs(manual) == {"version", "system-test"}
    assert mapping(manual, "with") == {
        "source-commit": "${{ needs.version.outputs.commit }}",
        "version": "${{ needs.version.outputs.semver-version }}",
        "plan-run": "${{ needs.version.outputs.run-id }}",
        "plan-attempt": "${{ needs.version.outputs.run-attempt }}",
        "system-test-report": "${{ needs.system-test.result == 'success' && format('scenario-candidate-report-pass-{0}-{1}', github.run_id, github.run_attempt) || '' }}",
    }


def test_release_follows_verification_and_the_manual_follows_the_release():
    # Release-first (#91): the manual is built after the release, from its outputs.
    release = job(VERIFY, "release")
    assert needs(release) == {"verify"}
    assert "github.event_name == 'push' && github.ref == 'refs/heads/main'" in condition(release)
    assert "github.ref_protected" in condition(release)
    assert mapping(release, "with") == {"draft-release": "true"}
    after = job(VERIFY, "manual-release")
    assert needs(after) == {"release", "publish-release", "system-test"}
    assert mapping(after, "with") == {
        "source-commit": "${{ needs.release.outputs.commit }}",
        "version": "${{ needs.release.outputs.version }}",
        "plan-run": "${{ github.run_id }}",
        "plan-attempt": "${{ github.run_attempt }}",
        "system-test-report": "${{ needs.system-test.result == 'success' && format('scenario-candidate-report-pass-{0}-{1}', github.run_id, github.run_attempt) || '' }}",
    }


def test_deploy_is_after_the_published_release_of_the_manual_version():
    deploy = job(VERIFY, "deploy")
    assert needs(deploy) == {
        "manual",
        "manual-release",
        "release",
        "publish-release",
        "recorded-copies-demo",
    }
    when = condition(deploy)
    for binding in (
        "github.ref == 'refs/heads/main'",
        "needs.release.result == 'success'",
        "needs.release.outputs.draft-created == 'true'",
        "needs.publish-release.result == 'success'",
        "needs.manual-release.outputs.pages-version == needs.release.outputs.version",
        "needs.manual-release.outputs.pages-commit == needs.release.outputs.commit",
        "needs.release.result == 'skipped'",
    ):
        assert binding in when, binding
    assert "pull_request" not in when
    assert mapping(deploy, "permissions") == {
        "actions": "read",
        "pages": "write",
        "id-token": "write",
    }
    assert mapping(deploy, "concurrency") == {
        "group": "repository-manual-pages",
        "cancel-in-progress": "false",
    }
    assert mapping(deploy, "environment")["name"] == "github-pages"
    env = mapping(deploy, "env")
    assert env["MANUAL_VERSION"] == (
        "${{ needs.manual-release.outputs.pages-version || needs.manual.outputs.pages-version }}"
    )
    assert env["RELEASE_TAG"] == "${{ needs.release.outputs.git-tag || inputs.release_tag }}"
    last = steps(deploy)[-1]
    assert (
        "uses: Living-Proof-Labs/living-proof-labs.github.io/.github/actions/deploy-pages@" in last
    )
    assert "uses: actions/deploy-pages@" not in last
    preflight = steps(deploy)[0]
    for binding in (
        'test "$RELEASE_TAG" = "v$MANUAL_VERSION"',
        'test "$SOURCE_SHA" = "$GITHUB_SHA"',
        'test "$ARTIFACT_NAME" = "github-pages-${RELEASE_TAG}-${SOURCE_SHA}-${GITHUB_RUN_ID}-${PRODUCER_ATTEMPT}"',
        ".draft == false and .prerelease == false",
        "refs/heads/main",
    ):
        assert binding in preflight, binding


def test_docs_build_installs_and_records_the_planned_version():
    inputs = DOCS.split("\n    inputs:\n", 1)[1].split("\n    outputs:\n", 1)[0]
    assert re.findall(r"^      ([\w-]+):$", inputs, flags=re.MULTILINE) == [
        "source-commit",
        "version",
        "plan-run",
        "plan-attempt",
        "system-test-report",
    ]
    build_job = job(DOCS, "build")
    assert mapping(build_job, "env") == {
        "SOURCE_SHA": "${{ inputs.source-commit }}",
        "MANUAL_VERSION": "${{ inputs.version }}",
    }
    install = step(build_job, "Install the package as the planned release version")
    assert "SETUPTOOLS_SCM_PRETEND_VERSION: ${{ env.MANUAL_PACKAGE_VERSION }}" in install
    choose = step(build_job, "Choose the package version the manual is built for")
    assert build_job.index(choose) < build_job.index(install)
    assert build_job.index("run: task setup") < build_job.index(install)
    assert "--reinstall-package livingproof-evaluator-scenario" in install
    assert build_job.index(install) < build_job.index("run: task docs:build")
    package = step(build_job, "Package Pages from the verified source")
    assert "'version': os.environ['MANUAL_VERSION']" in package
    assert "artifacts/site/build.json" in package


def chosen_package_version(manual_version, run_number="9"):
    block = step(job(DOCS, "build"), "Choose the package version the manual is built for")
    script = re.search(r"run: \|\n((?:          .*\n?)+)", block).group(1)
    script = "\n".join(line[10:] for line in script.splitlines())
    with tempfile.NamedTemporaryFile("r") as env_file:
        subprocess.run(
            ["bash", "-c", script],
            env={
                "PATH": os.environ["PATH"],
                "MANUAL_VERSION": manual_version,
                "GITHUB_RUN_NUMBER": run_number,
                "GITHUB_ENV": env_file.name,
            },
            check=True,
        )
        return env_file.read().strip()


def test_a_release_installs_the_package_as_exactly_the_release():
    assert chosen_package_version("1.7.1") == "MANUAL_PACKAGE_VERSION=1.7.1"


def test_a_preview_installs_a_parseable_dev_version_of_its_base():
    assert chosen_package_version("1.7.1-pr.74.9.1", "9") == "MANUAL_PACKAGE_VERSION=1.7.1.dev9"
    assert chosen_package_version("1.8.0-main.12.1", "12") == "MANUAL_PACKAGE_VERSION=1.8.0.dev12"


class TestManualVersion:
    def test_a_release_build_names_the_release(self):
        env = {"MANUAL_VERSION": "1.7.0", "MANUAL_PACKAGE_VERSION": "1.7.0"}
        assert build.manual_version(env, "1.7.0") == "1.7.0"

    def test_a_development_package_is_refused_for_a_release(self):
        # The #63 failure: v1.6.1 published with package_version 1.6.1.dev2.
        env = {"MANUAL_VERSION": "1.6.1", "MANUAL_PACKAGE_VERSION": "1.6.1"}
        with pytest.raises(SystemExit, match="not the planned build version"):
            build.manual_version(env, "1.6.1.dev2")

    def test_a_planned_package_version_that_is_not_the_release_is_refused(self):
        env = {"MANUAL_VERSION": "1.7.0", "MANUAL_PACKAGE_VERSION": "1.7.0.dev1"}
        with pytest.raises(SystemExit, match="differs from release"):
            build.manual_version(env, "1.7.0.dev1")

    def test_a_preview_build_matches_its_pep440_package_version(self):
        env = {"MANUAL_VERSION": "1.7.1-pr.74.9.1", "MANUAL_PACKAGE_VERSION": "1.7.1.dev9"}
        assert build.manual_version(env, "1.7.1.dev9") == "1.7.1-pr.74.9.1"

    def test_a_missing_package_version_is_refused(self):
        with pytest.raises(SystemExit, match="planned build version"):
            build.manual_version({"MANUAL_VERSION": "1.7.0"}, "1.7.0")

    def test_an_invalid_version_is_refused(self):
        for bad in ("v1.7.0", "1.7", "latest"):
            with pytest.raises(SystemExit, match="Invalid manual build version"):
                build.manual_version({"MANUAL_VERSION": bad}, "1.7.0")

    def test_a_local_build_is_development(self):
        assert build.manual_version({}, "1.7.1.dev3") == "development"


class TestPublishedIdentity:
    def test_a_release_records_release_tag_and_version(self):
        env = {"GITHUB_RUN_ID": "42", "GITHUB_RUN_ATTEMPT": "1"}
        identity = build.build_identity("1.7.0", SHA, False, "1.7.0", env)
        assert identity["release_tag"] == "v1.7.0"
        assert identity["version"] == "1.7.0"
        assert identity["source_commit"] == SHA
        assert identity["source_dirty"] is False
        assert (identity["run_id"], identity["run_attempt"]) == ("42", "1")
        # docs:check:live in Living-Proof-Labs/.github reads release_tag first.
        assert list(identity).index("version") < list(identity).index("package_version")

    def test_a_preview_or_local_build_claims_no_release_tag(self):
        for version in ("1.7.1-pr.74.9.1", "development"):
            identity = build.build_identity(version, SHA, False, "1.7.1-dev.3", {})
            assert "release_tag" not in identity
            assert identity["version"] == version

    def test_the_version_page_shows_the_release_not_development(self):
        page = build.version_page("1.7.0", SHA, "1.7.0")
        visible = _visible_markdown(page)
        assert "Docs: v1.7.0" in page
        assert "Docs: development" not in page
        assert "not an independently claimed stable release" not in page
        assert "/releases/tag/v1.7.0" in page
        assert SHA in page
        assert SHA not in visible
        assert SHA[:12] not in visible

    def test_a_local_version_page_still_says_development(self):
        page = build.version_page("development", SHA, "1.7.1-dev.3")
        visible = _visible_markdown(page)
        assert "Docs: development" in page
        assert SHA in page
        assert SHA not in visible
        assert SHA[:12] not in visible

    def test_edition_matches_version_channel(self):
        assert build.build_identity("1.7.0", SHA, False, "1.7.0", {})["edition"] == "release"
        assert (
            build.build_identity("1.7.1-pr.74.9.1", SHA, False, "1.7.1-dev.3", {})["edition"]
            == "preview"
        )
        assert (
            build.build_identity("development", SHA, False, "1.7.1-dev.3", {})["edition"]
            == "development"
        )


def _assert_pinned_publisher_action(workflow, action):
    source = f"Living-Proof-Labs/living-proof-labs.github.io/.github/actions/{action}"
    pin = rf"^\s*uses:\s*{re.escape(source)}@[0-9a-fA-F]{{40}}[ \t]*(?:#.*)?$"
    assert re.search(pin, workflow, re.MULTILINE), f"{action} must use an immutable publisher SHA"


def test_pr_preview_and_release_bundle_contracts():
    assert "name: pr-preview-site" in DOCS
    assert "retention-days: 90" in DOCS
    assert (
        "github-pages-v${MANUAL_VERSION}-${SOURCE_SHA}-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
        in DOCS
    )
    _assert_pinned_publisher_action(VERIFY, "publish-pr-previews")
    assert "steps.assemble.outputs.published == 'true'" in VERIFY

    previews_yml = (WORKFLOWS / "manual-previews.yml").read_text()
    _assert_pinned_publisher_action(previews_yml, "resolve-latest-release")
    assert "task docs:build" in previews_yml
    assert "task docs:verify" in previews_yml
    assert "build-manual@" not in previews_yml
    _assert_pinned_publisher_action(previews_yml, "publish-pr-previews")
    assert "preview-workflow: verify.yml" in previews_yml
    assert "main-dir: artifacts/site" in previews_yml
    assert "release-workflow:" not in previews_yml
    assert "upload-pages-artifact" not in previews_yml
    assert "steps.assemble.outputs.published == 'true'" in previews_yml
