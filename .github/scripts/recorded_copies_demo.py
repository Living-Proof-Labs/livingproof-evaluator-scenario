# SPDX-License-Identifier: Apache-2.0
"""Offline demonstration that runs are graded from their recorded scenario and world copies (#276).

``write-configs`` writes two verifier configurations whose scenario and world files are delivered
files under an absolute catalog path: the built-in walk-hallway scenario and the customer doorway
scenario customer-doorway-80cm, which is not installed as a package. ``check`` confirms that each
run recorded those files byte for byte, that the scenario evaluator graded the run, and that
grading the stored run again with the network disabled gives the same steps.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

FORMAT = "livingproof-verifier-config/2.0.0"


def _clean_optional(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def write_configs(
    fixtures: Path,
    catalog: Path,
    work: Path,
    commit: str | None = None,
    ci_run_url: str | None = None,
) -> None:
    catalog.mkdir(parents=True, exist_ok=True)
    shutil.copytree(fixtures / "scenarios", catalog / "scenarios", dirs_exist_ok=True)
    shutil.copytree(fixtures / "worlds", catalog / "worlds", dirs_exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    for name in ("robot-profile.json", "configuration-profile.json", "evaluator.json"):
        shutil.copy(fixtures / name, work / name)
    catalog_paths = {"scenarios": [str(catalog / "scenarios")], "worlds": [str(catalog / "worlds")]}
    profiles = {
        "robot_profile": "robot-profile.json",
        "configuration_profile": "configuration-profile.json",
    }
    provenance: dict[str, str] = {}
    clean_commit = _clean_optional(commit)
    clean_url = _clean_optional(ci_run_url)
    if clean_commit is not None:
        provenance["commit"] = clean_commit
    if clean_url is not None:
        provenance["ci_run_url"] = clean_url
    cases = {
        "builtin": ("walk-hallway@0.2.0", "hallway-open", "0.2.0"),
        "customer": ("customer-doorway-80cm@0.1.0", "customer-doorway-80cm", "0.1.0"),
    }
    for name, (scenario, world, version) in cases.items():
        config: dict[str, object] = {
            "format": FORMAT,
            "catalog": catalog_paths,
            "trial": {
                "name": f"recorded-copies-{name}",
                "scenario": scenario,
                "world": {"id": world, "version": version},
                **profiles,
            },
            "evaluators": [{"descriptor": "evaluator.json"}],
        }
        if provenance:
            config["provenance"] = dict(provenance)
        (work / f"{name}-config.json").write_text(json.dumps(config, indent=2) + "\n")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _scenario_result(run_dir: Path, run_doc: dict) -> dict:
    artifact = next(
        a
        for a in run_doc["artifacts"]
        if a["role"] == "evaluator-result" and a["producer"] == "livingproof-scenario"
    )
    return json.loads((run_dir / artifact["path"]).read_text(encoding="utf-8"))


def check(
    output: Path,
    catalog: Path,
    regrade_dir: Path,
    *,
    expected_commit: str | None = None,
    expected_ci_run_url: str | None = None,
    require_provenance: bool = False,
) -> int:
    expected_commit = _clean_optional(expected_commit)
    expected_ci_run_url = _clean_optional(expected_ci_run_url)
    runs = sorted(output.rglob("run.json"))
    if len(runs) != 2:
        print(f"expected two runs, found {len(runs)}", file=sys.stderr)
        return 1
    seen = set()
    for run_json in runs:
        run_dir = run_json.parent
        run_doc = json.loads(run_json.read_text(encoding="utf-8"))
        scenario_id = run_doc["scenario"]["id"]
        seen.add(scenario_id)
        raw_provenance = run_doc.get("provenance")
        provenance = raw_provenance if isinstance(raw_provenance, dict) else {}
        commit = provenance.get("commit")
        ci_run_url = provenance.get("ci_run_url")
        if require_provenance:
            if not isinstance(commit, str) or not commit.strip():
                print(f"{scenario_id}: provenance.commit is missing", file=sys.stderr)
                return 1
            if not isinstance(ci_run_url, str) or not ci_run_url.strip():
                print(f"{scenario_id}: provenance.ci_run_url is missing", file=sys.stderr)
                return 1
        if expected_commit is not None and commit != expected_commit:
            print(
                f"{scenario_id}: provenance.commit {commit!r} does not match expected "
                f"{expected_commit!r}",
                file=sys.stderr,
            )
            return 1
        if expected_ci_run_url is not None and ci_run_url != expected_ci_run_url:
            print(
                f"{scenario_id}: provenance.ci_run_url {ci_run_url!r} does not match expected "
                f"{expected_ci_run_url!r}",
                file=sys.stderr,
            )
            return 1
        recorded_scenario = run_dir / "scenario" / "parameters.json"
        recorded_world = run_dir / "world" / "world.json"
        if _sha256(recorded_scenario) != run_doc["scenario"]["sha256"]:
            print(f"{scenario_id}: recorded scenario copy does not match run.json", file=sys.stderr)
            return 1
        if _sha256(recorded_world) != run_doc["world"]["sha256"]:
            print(f"{scenario_id}: recorded world copy does not match run.json", file=sys.stderr)
            return 1
        delivered = list((catalog / "scenarios").glob(f"{scenario_id}/parameters.json"))
        if scenario_id == "customer-doorway-80cm" and (
            not delivered or delivered[0].read_bytes() != recorded_scenario.read_bytes()
        ):
            print(
                f"{scenario_id}: recorded scenario copy differs from the delivered file",
                file=sys.stderr,
            )
            return 1
        result = _scenario_result(run_dir, run_doc)
        steps = [(s["id"], s["verdict"]) for s in result["scenario"]["steps"]]
        out = regrade_dir / run_dir.name
        shutil.rmtree(out, ignore_errors=True)
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "livingproof_evaluator_scenario",
                str(run_dir / "evidence-manifest" / "manifest.json"),
                "--out",
                str(out),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        regraded = [
            json.loads(p.read_text(encoding="utf-8"))
            for p in sorted(out.glob("*.json"))
            if p.name != "thresholds.json"
        ]
        again = [
            [(s["id"], s["verdict"]) for s in doc["scenario"]["steps"]]
            for doc in regraded
            if isinstance(doc, dict) and "scenario" in doc
        ]
        if not again or again[0] != steps:
            print(
                f"{scenario_id}: regrading the stored run gave {again}, in-run grading gave {steps} "
                f"(exit {completed.returncode}): {completed.stderr[-500:]}",
                file=sys.stderr,
            )
            return 1
        print(
            f"{scenario_id}@{run_doc['scenario'].get('revision', run_doc['scenario'].get('version'))}: verdict {run_doc['verdict']}; "
            f"scenario copy sha256 {run_doc['scenario']['sha256']}; "
            f"world copy sha256 {run_doc['world']['sha256']}; steps {steps}"
        )
    if seen != {"walk-hallway", "customer-doorway-80cm"}:
        print(f"unexpected scenarios {sorted(seen)}", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    write = sub.add_parser("write-configs")
    write.add_argument("--fixtures", type=Path, required=True)
    write.add_argument("--catalog", type=Path, required=True)
    write.add_argument("--work", type=Path, required=True)
    write.add_argument("--commit")
    write.add_argument("--ci-run-url")
    chk = sub.add_parser("check")
    chk.add_argument("--output", type=Path, required=True)
    chk.add_argument("--catalog", type=Path, required=True)
    chk.add_argument("--regrade-dir", type=Path, required=True)
    chk.add_argument("--commit")
    chk.add_argument("--ci-run-url")
    chk.add_argument("--require-provenance", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "write-configs":
        write_configs(
            args.fixtures,
            args.catalog,
            args.work,
            commit=args.commit,
            ci_run_url=args.ci_run_url,
        )
        return 0
    return check(
        args.output,
        args.catalog,
        args.regrade_dir,
        expected_commit=_clean_optional(args.commit),
        expected_ci_run_url=_clean_optional(args.ci_run_url),
        require_provenance=args.require_provenance,
    )


if __name__ == "__main__":
    raise SystemExit(main())
