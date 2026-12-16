# Verification

`task test` runs the existing pytest suite. It includes stored G1 fixture parity,
result serialization tests, and a check that each result `write_run` emits
validates against the result schema of the installed `livingproof-evaluator`
package. A passing test can confirm detection of a failed capability; test
success and robot capability verdicts are separate.

`task test` also validates `livingproof-evaluator.json` against the implementation
schema of that package. A test runs the descriptor's trial command on the stored
walk-hallway fixture and checks the result against the result schema.

The schemas are not copied into this repository and nothing fetches them. They
come from `livingproof-evaluator`, a development dependency in `pyproject.toml`
that is locked in `uv.lock`; its `livingproof_evaluator_schema.SCHEMA_ROOT` is the
directory the tests read, offline. A contract upgrade is a Renovate update of that
dependency, and the tests then run against the new schemas.

The scenario request and result schemas are the exception. This package owns
them: they ship in the wheel as `livingproof_evaluator_scenario/schema/`, read
through `importlib.resources` (`livingproof_evaluator_scenario.schemas`), under
this repository's identifiers
(`https://github.com/Living-Proof-Labs/livingproof-evaluator-scenario/schema/`).
The shared schema of `livingproof-evaluator` checks the result envelope, and
this package's schema checks the `scenario` payload inside it. The locked
contract package still names the payload by its old `livingproof-evaluator`
scenario identifiers; the tests resolve those to an open object, the shape
livingproof-evaluator#185 gives the payload, and never to the contract
package's scenario files or to this package's copies. A test removes the
scenario schemas from the installed contract package, and the written results
still pass both checks.

The result schema requires `evaluator.version` to be semantic versioning.
A commit that is a release tag produces a version such as `1.2.0`, and the
written document validates. Any other commit produces a hatch-vcs development
version such as `1.2.1.dev1`. `descriptor.version` is plain text and accepts
that string. The schema rejects it in `evaluator.version`. The test treats
that single mismatch as this known development-version case, and checks that
the same document validates when the version is a semantic version. The
thresholds input does not change the version. Stored G1 and real-run result
files are not rewritten. Parity compares assessments and step verdicts, which
do not include `inputs`, and those verdicts stay the same. Adding the
thresholds reference to those historical files would make them different
documents from the run that stored them.

[Verify workflow and results](https://github.com/Living-Proof-Labs/livingproof-evaluator-scenario/actions/workflows/verify.yml)
publishes JUnit evidence for amd64 and arm64, and runs the shared livingproof
system test against the exact candidate wheel. Consult the exact run and revision; this manual does not assert that an
unobserved run passed. No software line coverage is measured or claimed here.

`task docs:build` generates command help, public function signatures/docstrings,
Task summaries and source identity, then builds the manual with the pinned shared
brand. `task docs:verify` checks local rendered links/fragments and brand inclusion.
These checks do not establish external link availability or live site usability.

## Publication

The manual is release-first. On `main`, verification (the tests) gates the `release` job, which tags `main` first. A
main push runs no version forecast before it; only pull requests and the
workflow_dispatch retry plan a version. Only
when that push published `v<version>` at the exact commit does `manual-release`
(which calls `.github/workflows/docs.yml`) build the manual from the release's
version and commit, with the package installed at that version. The build refuses a
package whose version differs, records `version` and `release_tag` in `build.json`,
and shows "Docs: v<version>" on the Version and source page. Failed verification
blocks the release, and so the manual. The `deploy` job then deploys that sealed
tar. Inside the `github-pages` deployment lock it checks
that the release tag is a published stable release at the exact commit and that
the commit is still current main, and refuses otherwise. Pull requests build and
retain the manual for 14 days with read-only permissions and never deploy. A
manual dispatch of Verify with an existing `release_tag` retries the Pages
deployment for current main.
Repository Pages must use GitHub Actions and the `github-pages` environment must
allow main. Setting or changing these controls requires the owner's action-time
authorization. This change does not enable Pages or change security settings.

The intended route is
`https://docs.livingprooflabs.com/livingproof-evaluator-scenario/`.
A ready workflow is not proof of a live site. After an authorized merge and
successful deployment, verify its actual URL, `build.json` source revision,
README journey, navigation, deep links, search and desktop/mobile/keyboard use
before advertising a live manual or adding it to the organization directory.

## System test report

Each verification run executes the shared end-to-end mock system test
(`Living-Proof-Labs/livingproof/.github/workflows/system-test.yml`) against the
candidate wheel, plus an installed-catalog defaults system test that exercises
`verify-action` and `report-action` on `walk-hallway@0.2.0` in
`hallway-open@0.2.0` without `--specs-root` or `--worlds-root` (against
`livingproof-scenario-parameters` and `livingproof-worlds` `v2.1.0`) and checks
that explicit roots override installed catalogs. When built in continuous
integration, the published manual and pull request previews include the passing
[system test report](system-test/index.html) under `system-test/`.
