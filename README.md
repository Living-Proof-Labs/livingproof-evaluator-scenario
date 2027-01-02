# livingproof-evaluator-scenario

**Start here: documentation** — [rendered manual](https://docs.livingprooflabs.com/livingproof-evaluator-scenario/) ([manual source](docs/index.md)).

Deterministic scenario evaluator for Living Proof Labs robot capability specifications.

This repository will hold a generic Gherkin step vocabulary over observables and world places, and a runner that reads MCAP through an observation binding (the runner is here; the Gherkin vocabulary is not). Spec authors write no code. Scenarios are written in Gherkin. Example steps include:

- the base enters place X within N seconds
- the base lateral offset from the centerline stays within N meters
- no body has contact with X
- the base height stays above the fall height

The observable vocabulary, binding format and evaluator contract live in [livingproof-evaluator](https://github.com/Living-Proof-Labs/livingproof-evaluator). Feature files live in [robot-capability-specs](https://github.com/Living-Proof-Labs/robot-capability-specs). World places live in [livingproof-worlds](https://github.com/Living-Proof-Labs/livingproof-worlds).

## What is here

`livingproof_evaluator_scenario.checks` grades each step in the scenario parameter file (`measure`, `fail_when`, and `limit`). The caller passes the resolved limits. Resolving a limit, distance to the route, and an exit crossing use `livingproof-scenario-parameters` from [robot-capability-specs](https://github.com/Living-Proof-Labs/robot-capability-specs) v2.2.0, installed from that tag. `livingproof_evaluator_scenario.result.trial_result` writes one `livingproof-evaluator-result/1.1.0` document per trial, with the descriptor title `Scenario`, the purpose "Checks each step of the scenario against the limits in its spec.", and the subset-legal icon. Each result's inputs cite the graded limits as a `thresholds` reference (role, URI, and sha256). `write_run` writes that canonical file as `thresholds.json` beside the results. When the vendored scenario parameter file was used, the file also names robot-capability-specs v2.2.0, its commit, and that file's sha256. Failing steps record verdict-tier entries in `descriptor.findings` naming the failed check and its plain-text summary; passing and inconclusive trials leave `descriptor.findings` empty unless a pre-check gate refuses grading. Already-recorded evidence in the frozen `livingproof-hallway-evidence/2.0.0` format stays readable. Trials recorded by livingproof-sim-mujoco v3.2.0 for an adapter-driven scenario use `livingproof-route-observation/0.1.0`, which is graded with the scenario's world: the distance check reads `max_route_distance`, an early `left_world` end fails the exit check and names the wall, and passes-through-places reads the trace against the world's regions. A run whose robot does not declare the scenario records no trial, so nothing is graded and its UNSUPPORTED result passes through. Any other observation format is an error. `livingproof_evaluator_scenario.runner` reads a trial's MCAP through its merged `livingproof-observation-binding/1.0.0` binding (the per-trial `trial-NN.binding.json` that livingproof-sim-mujoco writes next to the recording) and returns the contract's scenario payload: one verdict per hallway step. It names no topic or field path itself; the binding does. `base` gives the exit, lateral and not-in-order (corner-turned) steps, `base_height` the fall step and `body_contact` (the `/wall_contacts` channel, `{wall, start, end, depth}`, one message per contact event) the wall step. A step whose observable the binding leaves unbound is `NOT_EVALUATED` (`unbound_observable`, or `unknown_step` for a step it does not know), and a bound channel the recording never declares leaves its step `INCONCLUSIVE`. The fall rule is the absolute `fall_height` (the profile's `fall_base_height`); the nominal base height is reference data only. A trial as livingproof-verifier records it (an evidence manifest that names its one `trial`, with `scenario`, `parameters` and the world's id, version and sha256, and a trial file of per-tick observations) is graded by `livingproof_evaluator_scenario.verifier_run`, through the same step checks, with the limits the verifier recorded. A recorded `fits_width` of false, and for the straight-route scenario a recorded world whose sha256 is missing or is not that scenario's world, leaves every step `INCONCLUSIVE` and adds one verdict-tier descriptor finding that says why. A recorded run on the straight route with no `exit_segment` in its parameters is refused (exit 1, nothing written), because the route cannot be built without it. The Gherkin vocabulary and the pipeline job that calls the runner are still to come. The agreed design is in the [Living Proof Evaluator Skill — Feature Proposal](https://app.notion.com/p/414e1aa44c2981e0b8b2fcb28f47ea40).

`evaluator.version` and `descriptor.version` are the installed package version. hatch-vcs reads it from the git tag. Before the first tag that version is a development version such as `0.1.dev1`. Semantic-release tags `v1.0.0` from the `feat:` commit and does not rewrite a version in this file.

## Icon

The evaluator identifies itself in the report with a one-colour Living Proof Labs mark, kept in [`scenario-evaluator-icon.svg`](src/livingproof_evaluator_scenario/scenario-evaluator-icon.svg). Sizes, rules and rendered previews are in [`design/scenario-evaluator-icon`](design/scenario-evaluator-icon/README.md).

## Implementation descriptor

`livingproof-evaluator.json` at the repository root is this package's implementation descriptor. A loader installs and runs the package from that file. The declaration is `Living-Proof-Labs/livingproof-evaluator-scenario@<vX.Y.Z>/livingproof-evaluator.json`.

It is `livingproof-evaluator-implementation/1`, with `kind` `scenario` and `grading` `robot`, checked against the schemas of the `livingproof-evaluator` package, a locked development dependency. The trial command is the evidence manifest, `--out {result_dir}`, and no catalog roots: the run is graded from the scenario and world copies the verifier recorded in it. It takes no thresholds file: the limits are resolved from the evidence manifest, and the optional `--thresholds FILE` flag, which the descriptor does not pass, replaces them. The file also declares `python -m livingproof_evaluator_scenario.media`, with no catalog roots and no `--world {world}`. Exit 0 writes results. Exit 1 is a refusal or an uncaught crash, and the descriptor maps that code to `refused`. Exit 2 is an argparse usage error. The descriptor does not list it, so exit 2, and any other code it does not list, is a failure.

## Report view

Graded trials emit step `title`, `description`, and `details.time` fields along with a
top-down `path-map.svg` (or `<trial_id>-path-map.svg` for multi-trial runs) referenced in
`inputs` with role `evaluator-output`. The standalone static view under
`src/livingproof_evaluator_scenario/view/` is registered under the
`livingproof.evaluator_views` entry point group for `livingproof-reporter`. See
[the report view guide](docs/evaluator-view.md) for layout and `livingproof-view/1` notes.

## Develop

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/). [Task](https://taskfile.dev) 3.54.0 runs the same commands continuous integration runs. This repository has no published development image yet.

```sh
uv sync --locked
task check
task test
```

## License

[Apache-2.0](LICENSE).

Live streaming evaluation is available through `python -m livingproof_evaluator_scenario live --out OUT` and declared under `live` in `livingproof-evaluator.json` (`livingproof-evaluator-live/1`, `can_end_trial: true`). It evaluates monotonic failure checks (fall height, wall contact, lateral deviation, exit time limit) per tick so a consumer can end a failing trial early with `verdict-settled`, while grading the full observation stream at `end` through the same `verifier_run` logic as replay.
