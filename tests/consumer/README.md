# Scenario-only smoke against the released Reports Action

At the end of CI, Verify calls Reports Action v6.1.4
(`d5d12b383e960ef3bbf4604600c17bbe93b7d4a1`) with one caller declaration: the Scenario
evaluator at the exact commit under test. Then `smoke-proof` checks the result. The commit
under test is the pull request head, or the merge-group or `main` commit.

Download `scenario-smoke-report` from the run (30 days) and open `report.html` to see the
report panel for this commit. The run summary links it. Nothing is deployed to Pages and no
Action version is bumped. The stock G1 failed this hallway on a lateral limit in the Action's own smoke, so a robot
FAIL in the report is expected. This check is about the Scenario evaluator's result, not the
robot's grade.

## Input

The one-trial stock G1 definition and lock come from the Action's own `tests/smoke/g1` at
v6.1.4. The lock's legacy `evaluators` entry is removed because the Action ignores it.
Fixture definitions never run the evaluator loader, so this stage records one real pinned G1
simulation. The robot, world, specs, runner, verifier (capability-verifier v4.2.13) and
reporter (capability-report v4.0.11) pins are the Action's; `tests/test_consumer_lock_pins.py`
fails if the verifier or reporter drifts from the pinned Action's. From Reports Action v4.0.0
a Scenario card appears only for a caller that declares the Scenario evaluator, which this
smoke does, so the report still shows it. The workflow passes
`repository` and `ref` for that robot (the peeled commit of `livingproof-unitree-g1`
v2.3.34); without them the Action treats the calling repository as the robot.

## What the proof requires

`tools/assert_consumer.py` fails unless all of these hold:

- the robot under test is the pinned G1 commit, not this repository;
- the plan declares exactly one evaluator line, Scenario at the tested commit, for one
  `capability-verifier` definition (not a fixture);
- the trial job's `evaluators-provenance.json` (the `*evaluator-results-livingproof-scenario*`
  artifacts) names that repository, ref and full commit, with exactly one `result` outcome
  that exited 0 and recorded an installed version. A `refused` or `failure` outcome, or no
  provenance, fails. The media phase may be `skipped`;
- the report has exactly one trial with exactly one evaluator result, `livingproof-scenario`,
  of kind `scenario`, at the installed version in SemVer form (`1.6.3.dev4` is reported as
  `1.6.3-dev.4`), with every step judged PASS or FAIL
  (INCONCLUSIVE fails), and no Run Integrity or advisory result;
- every input the result names is in the report and matches its sha256;
- `report.html` exists and shows the Scenario evaluator and each step.

## Security boundary

The nested workflow needs the caller job to grant `contents: read` and
`pull-requests: write`, even with `comment: false`. Only its `comment` job writes, and that
job is skipped. The evaluator is installed in jobs that have `contents: read` and no token in
their environment. The smoke job runs for same-repository pull requests only: a fork's token is
read-only, so a fork's change is not run here and the gate fails for it. There is no
`pull_request_target`, no inherited secret and no persisted checkout credential.

To check a downloaded run locally, put the plan at `artifacts/smoke-plan/plan.json`, the
report under `artifacts/smoke-report` and the Scenario provenance artifacts under
`artifacts/smoke-provenance`, then run:

```sh
python3 tools/assert_consumer.py --plan artifacts/smoke-plan/plan.json \
  --reports artifacts/smoke-report --provenance artifacts/smoke-provenance \
  --commit <tested-commit>
```
