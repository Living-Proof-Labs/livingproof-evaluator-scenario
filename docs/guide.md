# Guides

## Install from source

Use Python 3.12 and uv, then run `uv sync --locked` in the checkout.
This is a development source installation. No released development image is
provided; no container quickstart or published package availability is claimed.
Task 3.54.0 exposes the contributor commands.

## Evaluate the stored fixture

From the repository root, run the command with no thresholds. The limits are resolved from
the evidence manifest alone, and a limit the manifest cannot give refuses the run:

```sh
uv run --locked python -m livingproof_evaluator_scenario \
  tests/fixtures/run-43159586597/stock/manifest.json --out artifacts/derived-results \
  --started-at 2026-11-13T00:00:00Z --completed-at 2026-11-13T00:00:00Z
```

To grade with limits of your own instead, create a thresholds file and pass it. An explicit
file is used as it is:

```sh
printf '%s\n' '{"time_limit":30,"lateral_limit":0.5,"half_width":1,"fall_height":0.3}' > artifacts-thresholds.json
uv run --locked python -m livingproof_evaluator_scenario \
  tests/fixtures/run-43159586597/stock/manifest.json \
  --thresholds artifacts-thresholds.json --out artifacts/example-results \
  --started-at 2026-11-13T00:00:00Z --completed-at 2026-11-13T00:00:00Z
```

Expected output is three paths, `artifacts/example-results/stock-seed-01.json`
through `stock-seed-03.json`. Each JSON document contains four scenario steps.
The same directory also contains `thresholds.json`. These illustrative
thresholds demonstrate the interface, not a capability contract or a claim
that the robot passes. Use thresholds from the contract appropriate to your
own evidence.

## Limits recorded on each result

Each result's `inputs` list cites the observation, the manifest, and the
limits that were graded. The limits citation is the evaluator contract's
input reference: `role`, `uri`, and `sha256`, and no other fields. The role
is `thresholds`. The URI is `thresholds.json`. The sha256 is the digest of
that file.

`thresholds.json` is written in the output directory, next to the trial
results. Copying that directory keeps the bytes the digest names. A later
step that appends each result document onto a bundle keeps the `thresholds`
reference, because the reference is inside the result.

The file is canonical JSON: object keys sorted, no insignificant whitespace,
UTF-8, and one trailing newline. It holds the exact limits that were graded,
under the parameter file's names (`half_width` is stored as `exit_segment`).
Keys the grader ignores are left out, so the same limits produce the same
bytes whatever order or extra keys the caller used. Two different limits
produce two different digests.

When the parameter document is the vendored copy of
`robot-capability-specs` `v2.2.0`
`specs/scenarios/walk-hallway/parameters.json`, the file also records that
repository, tag, commit, path, and the parameter file's sha256. A different
parameter document has no known tag or commit, so the file records only the
sha256 of that document's canonical JSON.

The result format stays `livingproof-evaluator-result/1.1.0`. The contract
allows any slug as an input role, so a `thresholds` entry is a valid result.
Results written before this entry remain valid. A reader that does not use
the role can ignore it. Step verdicts are unchanged. Stored results from
earlier runs are left as they were recorded: their step verdicts do not
include this input, and re-grading those observations does not change the
verdicts.

A release tag sets `evaluator.version` to a semantic version such as
`1.2.0`, which the result schema accepts. On any other commit the installed
version is a development string such as `1.2.1.dev1`. `descriptor.version`
is plain text and accepts that string. The schema's rule for
`evaluator.version` does not. That development string is what the package
version already was before the thresholds input. The check is described in
[Verification](verification.md).

Successful writing exits zero even when a step verdict is `FAIL` or
`INCONCLUSIVE`. Argument errors exit 2. An unknown evidence or observation
format prints `ERROR` and exits 1. Malformed JSON or a missing file can raise
an exception and exit nonzero. Use `--help` to inspect the actual required
inputs. The input is a `livingproof-hallway-evidence/2.0.0` manifest, or a manifest
livingproof-verifier recorded (below), not an MCAP file or a Gherkin feature.

## Grading a trial the verifier recorded

The same command grades the evidence manifest `livingproof-verifier` records for the one trial a
run drives. That manifest names the trial (`trial.name`, `path`, `sha256`, `outcome`) and gains `scenario`,
`parameters` and the world's id, version and sha256. The trial file it names, beside the manifest, is
`{"end", "observations"}` (or just the list of observations for an open-loop trial). Each observation
is `{step, time_s, values}`, and `values` carry `base_pose.position` and `contacts`.

```sh
uv run --locked python -m livingproof_evaluator_scenario \
  tests/fixtures/verifier-run/into-wall/manifest.json --out artifacts/verifier-results \
  --started-at 2026-12-12T07:00:00Z
```

- The limits are the recorded `parameters` (`time_limit`, `lateral_limit`, `exit_segment`, `fall_height`).
  Nothing is derived again. A missing `time_limit`, `lateral_limit` or `fall_height` (or one that is not a
  number) leaves the step that needs it `NOT_EVALUATED` with reason `missing_threshold`. A missing
  `exit_segment` on the straight-route scenario is different: the route and its exit cannot be built, so the
  run is refused with `ERROR` (exit 1) and nothing is written. A `--thresholds` file replaces the recorded
  limits, as for any other manifest.
- The result is one document, named for the trial (`<trial.name>.json`), with `thresholds.json` beside it.
  Its `observation` input is the trial file, and the file's sha256 must be the one the manifest records.
- A wall contact is a contact whose geometry has the `wall` role in the scenario's world, with a depth of
  zero or more. A run of consecutive observations touching one wall is one contact. Floor contacts are
  not wall contacts. The world comes from the roots, as below.
- The straight-route scenario has no world file. Its world is recognised by the sha256 the verifier recorded
  for it. When that sha256 is missing, or is another world's, the route, the exit and the walls cannot be
  trusted: every step is `INCONCLUSIVE`, and `descriptor.findings` holds one finding with tier `verdict`
  that says so.
- A recording that ends before the time limit without crossing the exit is `INCONCLUSIVE` for the exit step.
  The recording covers the limit when it reaches it, or when its next observation (one sample interval, the
  time between its last two observations, later) would come after it. A limit that falls between two
  observations therefore grades `FAIL`, not `INCONCLUSIVE`.
- A recorded `fits_width` of false is read before anything else. The robot does not fit the scenario, so
  its limits mean nothing (the lateral limit is negative). Every step is `INCONCLUSIVE`, and the result's
  `descriptor.findings` holds one finding with tier `verdict` that says why. It is not reported as a
  failed step, and the contract gains no outcome.
- A trial recorded as `ERROR`, or with no observations, is `INCONCLUSIVE` throughout. That adds no finding
  of its own; a finding is still added when the robot does not fit or the world is unknown, because those
  are read first.
- An observation with no numeric `time_s` leaves every step `INCONCLUSIVE`, the wall step included, because
  contacts are timed too. One with no finite `base_pose.position` leaves the exit, lateral and fall steps
  `INCONCLUSIVE`, and unreadable `contacts` leave the wall step `INCONCLUSIVE`.
- A summary prints a limit with two decimals only when that is its exact value; otherwise it prints every
  digit (`2.605 s`, not `2.60 s`).
- Failing scenario steps add one verdict-tier entry per failed check to `descriptor.findings`
  (naming the check and its plain-text summary). Beside those failed-step findings, the two pre-check
  gates (the robot does not fit, the world is unknown) are the only findings this evaluator writes;
  passing and other inconclusive results leave `descriptor.findings` empty.

## Grading a run's media

`python -m livingproof_evaluator_scenario.media MANIFEST MEDIA OUT --identity ID` reads
each trial's MCAP through its merged observation binding (`media.json` 2.1.0 lists both files) and
writes one result per trial, with `media/thresholds.json`.

- Limits come from the run manifest only: its world, robot profile, configuration profile and
  `plan.command_speed`, through the scenario parameter file's formulas. A limit the manifest cannot
  give is missing, and the step that needs it is `NOT_EVALUATED` with reason `missing_threshold`.
  No default and no verifier value stands in.
- Each result carries `evaluator.id` and `evaluator.version`, and an input with role `evaluator`:
  its `uri` is `ID` (a delivered artifact identity such as an image digest, or a commit) and its `sha256` is the digest of this package's
  source.
- A recording or binding that is not the file `media.json` lists is refused, and nothing is written.

## Grading a world-graded scenario from the recorded copies

A scenario graded on its world, such as walk-corner, needs its parameter file and its world file.
livingproof-verifier records both in the run folder: the scenario spec as `scenario/parameters.json`
and the world as `world/world.json`, beside the `evidence-manifest/` directory that holds the
evidence manifest. The trial, live and media commands grade from those copies, for built-in and
customer-supplied scenarios alike. The customer's files do not need to be installed as a Python
package, and nothing is read from a repository checkout.

One function, `livingproof_evaluator_scenario.catalog.catalog_inputs`, finds them from the evidence
manifest's path.

- The world copy's sha256 must equal the `world.sha256` the manifest records.
- The scenario copy's sha256 must equal the `scenario.sha256` in the run's `run.json`. `run.json` is
  written after the evaluators, so while the verifier grades a run, the same value is read from
  `scenario_spec.sha256` in the evidence manifest when the verifier records it there (verifier
  versions that do so). A stored run always has `run.json`.
- The scenario copy must name the scenario `id@revision` the manifest names. A different spec with
  the same id and revision is caught by the sha256 check.
- A missing, altered or mismatched copy prints `ERROR` and exits 1. Nothing is written, and no other
  copy is used instead.
- Live grading starts before the run folder exists. The verifier writes the same copies before the
  trial and names them, with the scenario spec's sha256, in the live `begin` message's
  `recorded_inputs`. A live `begin` without `recorded_inputs` (an older verifier) is graded from the
  installed packages, as below.

**Older runs.** A run recorded before the verifier copied these files has no `scenario/` or
`world/` directory. It is graded from the installed `livingproof-scenario-parameters` and
`livingproof-worlds` packages, which are delivered files, and the world's sha256 is still checked
against the manifest. A customer scenario that is not in those packages cannot be graded from such a
run; rerun it with a verifier that records the copies.

**Migration.** `--specs-root` and `--worlds-root` (and `trial.specs_root` / `trial.worlds_root` in a
verifier configuration) used to name robot-capability-specs and livingproof-worlds checkouts. They
are no longer needed and are ignored. The flags are still accepted, so existing callers keep
working. Remove them from configurations when convenient.

- A manifest the verifier recorded names its scenario in `scenario` and its world's sha256 in `world.sha256`.
- walk-hallway@0.1.0, and evidence that names no scenario, has no world. The vendored hallway
  parameters apply.
- walk-hallway@0.2.0 and later revisions are on the bounded hallway-open world (0.2.0), so they are
  graded like any other scenario.
- On the media command, `--world WORLD` (a world file) still works for a run with no catalog. It
  cannot be combined with `--specs-root` or `--worlds-root` (otherwise exit 2).
## Live streaming evaluation (`livingproof-evaluator-live/1`)

`python -m livingproof_evaluator_scenario live --out OUT [--thresholds THRESHOLDS]`
runs the scenario evaluator asynchronously alongside a closed-loop trial over stdin/stdout JSON Lines
(NDJSON) using the `livingproof-evaluator-live/1` protocol.

- Stdin accepts one `begin` message, zero or more `step` messages (strictly increasing `tick >= 1`),
  and one `end` message.
- Stdout emits `{"type": "status", "tick": k, "state": "open"}` while the trial is unsettled, and
  emits `{"type": "settled", "tick": k, "verdict": "FAIL", "check": ..., "detail": ...}` immediately
  on the first tick where a monotonic failure check triggers (fall height, wall contact, lateral
  deviation, or exit time limit exceeded). Passing and inconclusive trials stay `open` until `end`.
- At `end`, the evaluator grades all received observations through the same `verifier_run` grading
  path used for offline replay and writes `<trial_name>.json`, `thresholds.json`, and
  `path-map.svg` (when available) to `--out`.
- `livingproof-evaluator.json` declares this mode under `live` with `can_end_trial: true`, so a
  consumer such as `livingproof-verifier` may stop a trial early with `verdict-settled` on a
  settled `FAIL`.

## Implementation descriptor

The repository root file `livingproof-evaluator.json` is the implementation descriptor a loader reads. The declaration is `Living-Proof-Labs/livingproof-evaluator-scenario@<vX.Y.Z>/livingproof-evaluator.json`.

The trial entry is the command under Evaluate the stored fixture: the manifest and `--out`. The descriptor names that output directory `{result_dir}`. It also names the media command, with no `--world {world}`. Neither command is passed catalog roots: runs are graded from the copies recorded in the run. Optional timestamps stay at their defaults. The trial command sets `--completed-at` from `--started-at`, and the media command has `--started-at` only.

Exit 0 writes results. Exit 1 is a refusal or an uncaught crash. Exit 2, from argparse, is not listed, so it is a failure. The check against the livingproof-evaluator package schemas is described in [Verification](verification.md).

## Report view and `path-map.svg` output

When grading produces position samples over a known world (from `--world`, the world copy recorded in the run,
the installed `livingproof-worlds` package for older runs, or the frozen
straight-route world), `result.write_run`, `verifier_run.write_run`, and `media.write_media_run`
write `path-map.svg` (or `<trial_id>-path-map.svg` for multi-trial runs) alongside the trial
result JSON files and cite it in `inputs` with role `evaluator-output`. Each step in `scenario.steps` also includes `title`, `description`,
and optional `details.time`. See [Report view](evaluator-view.md) for layout and integration
details.

## Checks for livingproof-world/0.4 features: obstacles, thresholds, coamings, landings, dwell and slopes

A scenario whose parameter file lists one of these checks gets one step per listed check, in the
file's order, in `scenario.steps` of the result JSON and so on the per-step cards of the report view.
Existing scenarios list none of them, so their steps and verdicts are unchanged. Each check reads
the trial's recorded per-tick observations (`base_pose.position` and `contacts`), the recorded world
and the recorded limits, and gives the same result every time.

| `measure` | `fail_when` | What it checks |
| --- | --- | --- |
| `hazard-contacts` | `not-empty` | No contact (depth 0 or more) with the named `obstacle`, `threshold` and `coaming` geometry. |
| `hazard-contacts` | `greater-than-limit` | Contact with that geometry is no deeper than the named limit. |
| `threshold-crossing` | `absent` | The base passes beyond the named `threshold` or `coaming` along the traversal direction. |
| `raised-landing` | `absent` | The base is upright over the raised landing: a region place (its `z`), a `step`, or the top of a `ramp`. |
| `region-dwell` | `less-than-limit` | The base stays inside a region place and holds position for at least the named time. |
| `slope-hold` | `less-than-limit` | The base stays on the named `ramp`, upright, and holds position for at least the named time. |

Optional check fields: `target` (a geometry name, a role such as `obstacle`, `threshold`, `coaming`,
`step` or `ramp`, or `hazards` for obstacle, threshold and coaming together; a contact check with no
target grades all three roles), `place` (a region place), `direction` (`+x`, `-x`, `+y`, `-y`; otherwise
the scenario route's direction where it crosses the target) and `limit` (a key of the recorded
limits). Contact summaries name each geometry and its role, so obstacle, threshold and coaming
contacts stay distinct.

A hold is a run of consecutive samples inside the region or on the ramp that stay within
`hold_position` metres (default 0.05 m) of the sample that began it, moving at most `hold_speed`
m/s (default 0.05 m/s) between samples.

Missing evidence is never a pass. Absent, unreadable or incomplete observations, contacts or world
geometry, and a target the world does not have, make the step `INCONCLUSIVE` with a summary that
starts `not checked:`. A dwell whose recording ends while the robot is still holding, short of the
required time, is `INCONCLUSIVE` too. A limit the record does not give makes the step
`NOT_EVALUATED` with reason `missing_threshold`. An MCAP recording's contact channel records wall
contacts only, so `hazard-contacts` is `INCONCLUSIVE` there; the pose checks read the bound base
position and height.
