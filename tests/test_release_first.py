# SPDX-License-Identifier: Apache-2.0
"""Release-first on main (#91): the Pages manual is built after `release`.

The guidelines' rule: verification gates `release`, `release` tags main first,
and every main job that builds a versioned artifact depends on it and uses its
`version`, `git-tag` and `commit`. Pull requests keep their candidate preview,
and the workflow_dispatch retry keeps rebuilding an existing published tag.
"""

import json
import re

from test_manual_release import VERIFY, condition, job, needs

VERIFICATION = {"verify", "smoke-proof", "reports-site"}
PUBLISHED_AT_THIS_COMMIT = (
    "needs.release.result == 'success'",
    "needs.release.outputs.draft-created == 'true'",
    "needs.release.outputs.version != ''",
    "needs.release.outputs.git-tag == format('v{0}', needs.release.outputs.version)",
    "needs.release.outputs.commit == github.sha",
)


def test_verification_gates_the_release_not_the_manual():
    release = job(VERIFY, "release")
    assert needs(release) == VERIFICATION
    assert "needs.manual" not in release
    assert "semver-version" not in release


def test_the_main_manual_is_built_after_the_release_from_its_outputs():
    manual = job(VERIFY, "manual-release")
    assert "release" in needs(manual)
    assert "uses: ./.github/workflows/docs.yml" in manual
    assert "      version: ${{ needs.release.outputs.version }}" in manual
    assert "      source-commit: ${{ needs.release.outputs.commit }}" in manual
    assert "needs.version" not in manual
    gate = condition(manual)
    assert "github.event_name == 'push' && github.ref == 'refs/heads/main'" in gate
    for check in PUBLISHED_AT_THIS_COMMIT:
        assert check in gate, check


def test_the_candidate_manual_no_longer_runs_on_a_main_push():
    manual = job(VERIFY, "manual")
    gate = condition(manual)
    assert "github.event_name == 'push'" not in gate
    assert "github.event_name == 'pull_request' && github.base_ref == 'main'" in gate
    assert "github.event_name == 'workflow_dispatch'" in gate
    assert "      version: ${{ needs.version.outputs.semver-version }}" in manual


def test_a_main_push_deploys_the_manual_built_after_the_release():
    deploy = job(VERIFY, "deploy")
    assert {"manual-release", "release"} <= needs(deploy)
    push = re.search(r"\(github\.event_name == 'push'.*?\)\s*\|\|", condition(deploy))
    assert push, condition(deploy)
    for check in PUBLISHED_AT_THIS_COMMIT:
        assert check in push[0], check
    assert "needs.manual-release.result == 'success'" in push[0]
    assert "needs.manual." not in push[0]
    for name in ("SOURCE_SHA", "MANUAL_VERSION", "PRODUCER_ATTEMPT", "ARTIFACT_NAME"):
        assert re.search(
            rf"^      {name}: \$\{{\{{ needs\.manual-release\.outputs\.", deploy, re.M
        ), name
    assert re.search(r"artifact_name: \$\{\{ needs\.manual-release\.outputs\.pages-name", deploy)


def test_the_gate_lets_a_main_push_skip_the_candidate_manual():
    gate = job(VERIFY, "verification-gate")
    allowed = json.loads(re.search(r"ALLOWED_SKIPS: '([^']*)'", gate)[1])
    assert allowed["push"] == ["version", "manual"]
    assert "manual-release" not in needs(gate)


def test_no_forecast_runs_on_a_main_push():
    # releases.md L176-180: a normal main push resolves no forecast before `release`.
    assert condition(job(VERIFY, "version")) == (
        "(github.event_name == 'pull_request' && github.base_ref == 'main') || "
        "(github.ref == 'refs/heads/main' && github.event_name == 'workflow_dispatch')"
    )
