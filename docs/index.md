# Scenario evaluator

The deterministic scenario evaluator checks each step of a scenario against
the limits in its spec. Start with the [guide](guide.md) to evaluate a
checked-in evidence fixture, or inspect the generated
[command, API and Task reference](reference.md).

Checks come from the scenario parameter file. The caller passes the resolved
limits. Each result cites those limits with a role, URI, and sha256, and the
cited file is written beside the results. It writes one
`livingproof-evaluator-result/1.1.0` document per trial.
It does not grade a run or edit a bundle. Failing scenario steps populate `descriptor.findings` with the check title and plain-text summary; passing and inconclusive trials leave `descriptor.findings` empty except when the verifier records that the robot does not fit the scenario or its recorded world is not the scenario's.
Already-recorded evidence in the frozen format stays readable, and so does a trial as
livingproof-verifier records it (see the [guide](guide.md)). The generic
Gherkin vocabulary and MCAP runner are not implemented yet.

The implementation descriptor is `livingproof-evaluator.json` at the repository root.
A loader declares `Living-Proof-Labs/livingproof-evaluator-scenario@<vX.Y.Z>/livingproof-evaluator.json`.

The evaluator contract belongs to
[livingproof-evaluator](https://github.com/Living-Proof-Labs/livingproof-evaluator),
capability feature files to
[robot-capability-specs](https://github.com/Living-Proof-Labs/robot-capability-specs),
and world places to
[livingproof-worlds](https://github.com/Living-Proof-Labs/livingproof-worlds).
These are source links; find available rendered manuals through
[Documentation home](https://docs.livingprooflabs.com/).

[Source](https://github.com/Living-Proof-Labs/livingproof-evaluator-scenario) ·
[Help / report an issue](https://github.com/Living-Proof-Labs/livingproof-evaluator-scenario/issues) ·
[License](license.md) · [Version and source](version.md)

## Report view

Evaluated trials emit plain step titles, one-line descriptions, step timing/measurement
details, and a top-down `path-map.svg` diagram rendered inside Living Proof Labs capability
reports. See the [report view guide](evaluator-view.md) for the rendered map, check cards,
and `livingproof-view/1` packaging details.

## Versioned reports

Each release with an available `recorded-copies-report` artifact (the offline
G1 in MuJoCo recorded-copies demo) publishes it at
[Reports by version](https://docs.livingprooflabs.com/livingproof-evaluator-scenario/reports/),
with stable per-version links (while retained) at
`/livingproof-evaluator-scenario/reports/<version>/index.html#run=<uuid>`
alongside the rolling overlay at
`/livingproof-evaluator-scenario/docs/reports/`. Earlier versions are carried
forward from the live site using the default retention limit of 10 unprotected
versions and the 950 MB site size guard. Releases without that artifact and pull
request preview deployments preserve the published versioned reports directory.

Retained versioned release reports:
[v2.9.1](https://docs.livingprooflabs.com/livingproof-evaluator-scenario/reports/2.9.1/index.html)
(published by [Verify run 52978964977](https://github.com/Living-Proof-Labs/livingproof-evaluator-scenario/actions/runs/52978964977),
which replaced the initial `v2.9.0` bootstrap before carry-forward was enabled)
and
[v2.10.0](https://docs.livingprooflabs.com/livingproof-evaluator-scenario/reports/2.10.0/index.html)
(published by [Verify run 52980591248](https://github.com/Living-Proof-Labs/livingproof-evaluator-scenario/actions/runs/52980591248)
with `previous-site` carry-forward enabled).
