# SPDX-License-Identifier: Apache-2.0
"""Fail unless the released Reports Action ran only this Scenario commit successfully."""

import argparse
import hashlib
import json
import re
from pathlib import Path

REPOSITORY = "Living-Proof-Labs/livingproof-evaluator-scenario"
IDENTITY = "livingproof-scenario"
ROBOT = {
    "repository": "Living-Proof-Labs/livingproof-unitree-g1",
    "ref": "d554c8243a12849dc7fe8acc1921bb3d4e5239a7",
}
VERDICTS = {"PASS", "FAIL"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def bound_file(root, uri, digest):
    require(isinstance(uri, str) and uri != "", "missing input path")
    require(not Path(uri).is_absolute() and ".." not in Path(uri).parts, "unsafe input path")
    path = root / uri
    require(path.resolve().is_relative_to(root.resolve()), "input escapes report")
    require(hashlib.sha256(path.read_bytes()).hexdigest() == digest, f"digest mismatch: {uri}")


def result_version(installed):
    """The version the evaluator writes: SemVer, with a PEP 440 development release mapped."""
    return re.sub(r"\.dev([0-9]+)$", r"-dev.\1", installed)


def provenance_records(folder, line, commit):
    """Every provenance entry the trial jobs wrote, each for exactly the tested commit."""
    files = sorted(folder.rglob("evaluators-provenance.json"))
    require(files, "no evaluator provenance was kept")
    records = []
    for path in files:
        try:
            entries = json.loads(path.read_bytes())
        except ValueError as exc:
            raise ValueError(f"unreadable provenance: {path.name}") from exc
        require(isinstance(entries, list) and entries, "provenance is not a list of entries")
        for entry in entries:
            require(isinstance(entry, dict), "provenance entry is not an object")
            for key, expected in {
                "line": line,
                "repo": REPOSITORY,
                "ref": commit,
                "commit": commit,
            }.items():
                require(entry.get(key) == expected, f"Scenario provenance mismatch: {key}")
            require(
                entry.get("outcome") in {"result", "skipped"},
                f"Scenario evaluator was {entry.get('outcome')}",
            )
            records.append(entry)
    return records


def verify(plan_path, reports, provenance, commit):
    require(re.fullmatch(r"[0-9a-f]{40}", commit), "expected a full tested commit")
    line = f"{REPOSITORY}@{commit}/livingproof-evaluator.json"
    plan = json.loads(plan_path.read_bytes())
    require(plan["evaluators"]["lines"] == [line], "only the tested commit may be declared")
    robot = {key: plan["robot"].get(key) for key in ROBOT}
    require(robot == ROBOT, "the robot under test must be the pinned G1 commit")
    definitions = plan["definitions"]
    require(len(definitions) == 1, "expected exactly one definition")
    require(
        definitions[0]["execution"] == "capability-verifier",
        "fixture mode cannot prove Scenario",
    )
    require(definitions[0]["configurations"] == ["stock"], "expected one stock configuration")
    records = provenance_records(provenance, line, commit)
    ran = [item for item in records if item["outcome"] == "result"]
    require(len(ran) == 1, "expected exactly one successful Scenario run")
    record = ran[0]
    require(record.get("exit_code") == 0, "Scenario did not exit 0")
    require(bool(record.get("installed_version")), "missing installed package version")
    paths = list(reports.rglob("report.json"))
    require(len(paths) == 1, "expected exactly one collected report")
    path = paths[0]
    bundle = json.loads(path.read_bytes())["source_bundle"]
    assessment = bundle.get("assessment") or {}
    require("integrity_not_run" not in assessment, "unexpected Run Integrity entry")
    require(not assessment.get("integrity_results"), "unexpected Run Integrity result")
    require(not assessment.get("advisory_results"), "unexpected advisory result")
    require(len(bundle["results"]) == 1, "expected one trial result")
    documents = bundle["results"][0]["evaluator_results"]
    require(len(documents) == 1, "expected exactly one evaluator result")
    document = documents[0]
    evaluator = document["evaluator"]
    require(evaluator["id"] == IDENTITY, "wrong evaluator identity")
    require(evaluator["kind"] == "scenario", "Scenario must stay a scenario evaluator")
    require(
        evaluator["version"] == result_version(record["installed_version"]),
        "result version is not the installed commit's version",
    )
    steps = document["scenario"]["steps"]
    require(len(steps) > 0, "Scenario recorded no steps")
    require(
        all(step["verdict"] in VERDICTS for step in steps),
        "a Scenario step is not a judged PASS or FAIL",
    )
    folder = path.parent
    for item in document["inputs"]:
        base = folder if item["role"] == "thresholds" else folder / "evidence"
        bound_file(base, item["uri"], item["sha256"])
    html = folder / "report.html"
    require(html.is_file(), "missing user-facing report")
    text = html.read_text(encoding="utf-8")
    require(IDENTITY in text, "report omits the Scenario evaluator")
    require(all(step["id"] in text for step in steps), "report omits a Scenario step")
    return {
        "commit": commit,
        "installed_version": record["installed_version"],
        "version": evaluator["version"],
        "steps": len(steps),
        "report": str(html),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--reports", type=Path, required=True)
    parser.add_argument("--provenance", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    try:
        summary = verify(args.plan, args.reports, args.provenance, args.commit)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.exit(1, f"Scenario smoke proof failed: {exc}\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
