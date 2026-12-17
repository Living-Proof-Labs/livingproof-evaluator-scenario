# SPDX-License-Identifier: Apache-2.0
"""One ``livingproof-evaluator-result/1.1.0`` document per trial.

The descriptor is this evaluator's own entry. Failing scenario steps populate
``descriptor.findings`` with the check name and plain-text summary; passing and
inconclusive trials leave ``descriptor.findings`` empty.

Each result cites the limits it graded. The citation is a contract input
reference, ``role`` ``thresholds`` plus a URI and sha256. ``write_run`` writes
those bytes as ``thresholds.json`` in the output directory, so a copy of that
directory keeps the file the digest names.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import re
import unicodedata
from importlib import resources
from pathlib import Path

from livingproof_evaluator_scenario import path_map
from livingproof_evaluator_scenario.checks import (
    INSUFFICIENT,
    _seed,
    assess,
    limits_from_thresholds,
)
from livingproof_evaluator_scenario.compat import frozen_world, require_evidence_format
from livingproof_evaluator_scenario.errors import EvaluationError
from livingproof_evaluator_scenario.observation import departure_state
from livingproof_evaluator_scenario.step_metadata import is_finite_number, step_copy, step_details
from livingproof_evaluator_scenario.compat.recorded import (
    PARAMETERS_COMMIT,
    PARAMETERS_PATH,
    PARAMETERS_REPOSITORY,
    PARAMETERS_SHA256,
    PARAMETERS_TAG,
    parameters_document,
)

DISTRIBUTION = "livingproof-evaluator-scenario"
EVALUATOR_ID = "livingproof-scenario"
DISPLAY_NAME = "Scenario"
SHORT_TITLE = "Scenario"
PUBLISHER = "Living Proof Labs"
TIER = "verdict"
PURPOSE = "Checks each step of the scenario against the limits in its spec."
# The Living Proof mark for this evaluator. The artwork lives in scenario-evaluator-icon.svg, in the
# subset the report accepts: path, circle, rect and g only, currentColor paint, no title. The
# accessible name is the descriptor's icon_accessible_name, not a title element.
ICON = (
    resources.files("livingproof_evaluator_scenario")
    .joinpath("scenario-evaluator-icon.svg")
    .read_text(encoding="utf-8")
    .strip()
)
_VERDICT = {"PASS": "PASS", "FAIL": "FAIL", INSUFFICIENT: "INCONCLUSIVE"}
THRESHOLDS_ROLE = "thresholds"
THRESHOLDS_FILENAME = "thresholds.json"


# The evaluator-result contract's evaluator.version is SemVer. hatch-vcs fills the installed
# version from the git tag and reports a PEP 440 development version (1.6.3.devN) for every
# commit after a release, which the schema refuses. Map it onto a SemVer pre-release.
_SEMVER = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)
_PEP440_DEV = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)(?:\.(0|[1-9]\d*))?\.dev(0|[1-9]\d*)$")


def package_version() -> str:
    """Installed distribution version as SemVer. hatch-vcs fills it from the git tag."""
    raw = importlib.metadata.version(DISTRIBUTION)
    if _SEMVER.fullmatch(raw):
        return raw
    match = _PEP440_DEV.fullmatch(raw)
    if match:
        major, minor, patch, dev = match.groups()
        return f"{major}.{minor}.{patch or '0'}-dev.{dev}"
    return "0.1.0"


def trial_id(configuration: str, index: int) -> str:
    """Result id ``verify`` already assigns: ``{configuration}-seed-{index:02d}``."""
    if not isinstance(index, int) or isinstance(index, bool) or index < 1:
        raise ValueError(f"trial index must be an integer >= 1, got {index!r}")
    if not isinstance(configuration, str) or not configuration:
        raise ValueError("configuration name is missing")
    return f"{configuration}-seed-{index:02d}"


def grade_trial(steps: list[dict]) -> str:
    """Trial outcome from its step verdicts: FAIL, then INCONCLUSIVE, then PASS.

    A failure that was observed is a fail, even beside a step that could not be graded; a step
    whose failure cannot be trusted is itself INCONCLUSIVE. Only when every step passes is the
    trial PASS. Any other verdict (NOT_EVALUATED, or no steps) is INCONCLUSIVE. This is the order
    livingproof-verifier's run verdict uses.
    """
    verdicts = [step["verdict"] for step in steps]
    if "FAIL" in verdicts:
        return "FAIL"
    if verdicts and all(verdict == "PASS" for verdict in verdicts):
        return "PASS"
    return "INCONCLUSIVE"


def canonical_json(value) -> bytes:
    """UTF-8 JSON with sorted keys, no insignificant whitespace, and one trailing newline.

    The sha256 on a thresholds input is the digest of these bytes. The same
    value always produces the same bytes. ``NaN`` and ``Infinity`` are rejected.
    """
    text = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return (text + "\n").encode("utf-8")


def parameters_source(parameters: dict | None = None) -> dict:
    """Specification identity for the parameter document that selected the limits.

    The vendored ``parameters.json`` records its repository, tag, commit, path,
    and file sha256. Any other document records only the sha256 of its canonical
    JSON, because no tag or commit is known for it.
    """
    known = parameters_document()
    document = known if parameters is None else parameters
    if document == known:
        return {
            "repository": PARAMETERS_REPOSITORY,
            "tag": PARAMETERS_TAG,
            "commit": PARAMETERS_COMMIT,
            "path": PARAMETERS_PATH,
            "sha256": PARAMETERS_SHA256,
        }
    return {"sha256": hashlib.sha256(canonical_json(document)).hexdigest()}


def thresholds_document(thresholds: dict, parameters: dict | None = None) -> dict:
    """The exact limits graded, plus the parameter-file source when it is known.

    Limit names are the parameter file's names. ``half_width`` is recorded as
    ``exit_segment``. Keys that grading ignores are omitted, so two objects
    that grade as the same limits have one document.
    """
    document = parameters_document() if parameters is None else parameters
    return {
        "limits": limits_from_thresholds(document, thresholds),
        "parameters": parameters_source(parameters),
    }


def thresholds_bytes(thresholds: dict, parameters: dict | None = None) -> bytes:
    """Canonical bytes of :func:`thresholds_document`. This is the digest input."""
    return canonical_json(thresholds_document(thresholds, parameters))


def thresholds_input(
    thresholds: dict, parameters: dict | None = None, *, uri: str = THRESHOLDS_FILENAME
) -> dict:
    """Contract input reference for the limits that will be graded.

    ``role``, ``uri``, and ``sha256`` are the only fields. ``uri`` is the file
    name :func:`write_run` writes beside the results.
    """
    raw = thresholds_bytes(thresholds, parameters)
    return {"role": THRESHOLDS_ROLE, "uri": uri, "sha256": hashlib.sha256(raw).hexdigest()}


def _step_details_from_check(check: dict | None, item: dict, verdict: str) -> dict | None:
    raw_details = item.get("details")
    if not isinstance(raw_details, dict) or not raw_details:
        return None
    rule = check.get("fail_when") if isinstance(check, dict) else None
    failures = raw_details.get("failures")
    first_failure = (
        failures[0]
        if isinstance(failures, list) and failures and isinstance(failures[0], dict)
        else None
    )
    event_time = raw_details.get("time")
    if event_time is None and first_failure is not None:
        event_time = first_failure.get("time")
    obs = raw_details.get("observed")
    thr = raw_details.get("threshold")
    margin = raw_details.get("margin")
    if rule == "absent-or-greater-than-limit":
        if is_finite_number(obs) and is_finite_number(thr):
            unit = (
                first_failure.get("unit")
                if first_failure and isinstance(first_failure.get("unit"), str)
                else "s"
            )
            computed_margin = (
                margin if is_finite_number(margin) else round(float(thr) - float(obs), 6)
            )
            return step_details(
                observed=obs, threshold=thr, margin=computed_margin, unit=unit, time=event_time
            )
        return step_details(time=event_time)
    if rule in ("greater-than-limit", "less-than-limit"):
        if is_finite_number(obs) and is_finite_number(thr) and is_finite_number(margin):
            return step_details(
                observed=obs, threshold=thr, margin=margin, unit="m", time=event_time
            )
        return step_details(time=event_time)
    if rule == "not-empty":
        if (
            verdict == "FAIL"
            and first_failure is not None
            and is_finite_number(first_failure.get("observed"))
        ):
            depth = float(first_failure["observed"])
            return step_details(
                observed=depth,
                threshold=0.0,
                margin=round(-depth, 6),
                unit="m",
                time=event_time,
            )
        if is_finite_number(obs) and is_finite_number(thr):
            return step_details(
                observed=obs, threshold=thr, margin=0, unit="contacts", time=event_time
            )
        return step_details(time=event_time)
    if rule == "not-in-order":
        if verdict == "PASS" and isinstance(obs, list) and obs:
            last_entered = obs[-1].get("time") if isinstance(obs[-1], dict) else None
            if is_finite_number(last_entered):
                event_time = last_entered
        return step_details(time=event_time)
    return step_details(time=event_time)


_DISALLOWED_PLAIN = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029<>]")
_MAX_FINDINGS = 50
_MAX_FINDING_TEXT = 280
_MAX_TRIAL_TEXT = 40


def _plain_text(value: object) -> str:
    """Normalize text to satisfy the evaluator descriptor ``plain`` string rule."""
    if not isinstance(value, str):
        return ""
    text = value.replace("<=", "≤").replace(">=", "≥")
    text = text.replace("<", " below ").replace(">", " exceeds ")
    text = _DISALLOWED_PLAIN.sub(" ", text)
    text = " ".join(text.split())
    if not any(not ch.isspace() and unicodedata.category(ch) != "Cf" for ch in text):
        return ""
    return text


def step_findings(steps: list[dict], *, trial_id: str | None = None) -> list[dict]:
    """Build contract-valid ``descriptor.findings`` entries from failing steps."""
    findings: list[dict] = []
    plain_trial = (
        _plain_text(_plain_text(trial_id)[:_MAX_TRIAL_TEXT]) if isinstance(trial_id, str) else ""
    )
    for step in steps:
        if not isinstance(step, dict) or step.get("verdict") != "FAIL":
            continue
        label = _plain_text(step.get("title")) or _plain_text(step.get("id")) or "Scenario check"
        summary = _plain_text(step.get("summary"))
        text = f"{label}: {summary}" if summary else label
        if len(text) > _MAX_FINDING_TEXT:
            cut = text[: _MAX_FINDING_TEXT - 3].rstrip()
            if " " in cut:
                cut = cut.rsplit(" ", 1)[0].rstrip()
            text = (cut or text[: _MAX_FINDING_TEXT - 3].rstrip()) + "..."
        finding: dict = {
            "text": text,
            "severity": "Needs attention",
            "tier": TIER,
            "reported_by": DISPLAY_NAME,
        }
        details = step.get("details")
        if isinstance(details, dict) and is_finite_number(details.get("time")):
            time_text = f"{float(details['time']):.2f} s"
            if len(time_text) <= _MAX_TRIAL_TEXT:
                finding["time"] = time_text
        if plain_trial:
            finding["trial"] = plain_trial
        findings.append(finding)
        if len(findings) >= _MAX_FINDINGS:
            break
    return findings


def trial_result(
    observation: dict,
    thresholds: dict,
    trial_id: str,
    *,
    seed=None,
    inputs: list[dict],
    started_at: str,
    completed_at: str,
    world: dict | None = None,
    parameters: dict | None = None,
) -> dict:
    """The result document for one trial, with findings for any failing step.

    ``inputs`` gains the thresholds reference for the limits this call grades.
    A caller-supplied entry with that role is replaced, so the digest is the
    canonical limits rather than a digest the caller asserted.
    """
    if not isinstance(trial_id, str) or not trial_id:
        raise ValueError("trial_id is missing")
    _timestamp(started_at, "started_at")
    _timestamp(completed_at, "completed_at")
    if not isinstance(inputs, list) or not inputs:
        raise ValueError("inputs must list at least one artifact")
    inputs = [
        item
        for item in inputs
        if not (isinstance(item, dict) and item.get("role") == THRESHOLDS_ROLE)
    ]
    inputs.append(thresholds_input(thresholds, parameters))
    _inputs(inputs)
    assessed = assess(observation, thresholds, trial_id, seed, world=world, parameters=parameters)
    document = parameters_document() if parameters is None else parameters
    limits = limits_from_thresholds(document, thresholds)
    by_name = {check["evaluator"]: check for check in document["checks"]}
    suffix = _seed(seed)
    steps = []
    for item in assessed:
        verdict = _VERDICT.get(item["status"])
        if verdict is None:
            raise ValueError(f"check {item['evaluator']} returned {item['status']!r}")
        step_id = item["evaluator"]
        check = by_name.get(step_id)
        title, description = step_copy(check, step_id, document, limits)
        summary = item["rationale"].replace(suffix, "") if suffix else item["rationale"]
        step: dict = {
            "id": step_id,
            "title": title,
            "description": description,
            "verdict": verdict,
            "summary": summary,
        }
        details = _step_details_from_check(check, item, verdict)
        if details is not None:
            step["details"] = details
        steps.append(step)
    version = package_version()
    return {
        "format": "livingproof-evaluator-result/1.1.0",
        "evaluator": {
            "id": EVALUATOR_ID,
            "version": version,
            "kind": "scenario",
            "execution": "deterministic",
            "display_name": DISPLAY_NAME,
            "publisher": PUBLISHER,
            "icon": ICON,
        },
        "inputs": inputs,
        "timestamps": {"started_at": started_at, "completed_at": completed_at},
        "scenario": {"trial_id": trial_id, "steps": steps},
        "descriptor": {
            "title": DISPLAY_NAME,
            "short_title": SHORT_TITLE,
            "icon": ICON,
            "icon_accessible_name": DISPLAY_NAME,
            "purpose": PURPOSE,
            "version": version,
            "tier": TIER,
            "findings": step_findings(steps, trial_id=trial_id),
        },
    }


def _with_trial(message: str, index, path: str, ident: str) -> str:
    """``message`` with the failing trial named after its first sentence."""
    where = f"(trial {index}: {path}, result {ident})"
    first, sep, rest = message.partition(". ")
    if not sep:
        return f"{message.rstrip('.')} {where}."
    return f"{first} {where}. {rest}"


def write_run(
    manifest_path: Path,
    thresholds: dict,
    out_dir: Path,
    *,
    started_at: str,
    completed_at: str,
    world: dict | None = None,
    parameters: dict | None = None,
) -> list[Path]:
    """Write one result file per trial, ``thresholds.json``, and ``path-map.svg`` beside them.

    The file name of each result is the result id. ``thresholds.json`` is the
    canonical limits every result in this call cites. Its bytes are what the
    thresholds input's sha256 names, so keeping the output directory keeps the
    referenced input.

    Every trial is read and graded before anything is written. A trial that cannot
    be graded (for example an unknown observation format) raises before the output
    directory is created or changed, so a failed run leaves no partial results.
    """
    manifest_path = Path(manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    require_evidence_format(manifest.get("format"))
    bound = thresholds_bytes(thresholds, parameters)
    configuration = manifest["configuration"]["name"]
    manifest_bytes = manifest_path.read_bytes()
    param_doc = parameters_document() if parameters is None else parameters
    limits = limits_from_thresholds(param_doc, thresholds)
    map_world = world if world is not None else frozen_world(limits.get("exit_segment", 0.75))
    documents = []
    extra_files: list[tuple[str, bytes]] = []
    ordered = sorted(manifest["trials"]["results"], key=lambda item: item["index"])
    single_trial = len(ordered) == 1
    for trial in ordered:
        index = trial["index"]
        ident = trial_id(configuration, index)
        observation_path = manifest_path.parent / trial["path"]
        observation_bytes = observation_path.read_bytes()
        observation = json.loads(observation_bytes)
        try:
            document = trial_result(
                observation,
                thresholds,
                ident,
                seed=("trial", index),
                inputs=[
                    {
                        "role": "observation",
                        "uri": trial["path"],
                        "sha256": hashlib.sha256(observation_bytes).hexdigest(),
                    },
                    {
                        "role": "manifest",
                        "uri": manifest_path.name,
                        "sha256": hashlib.sha256(manifest_bytes).hexdigest(),
                    },
                ],
                started_at=started_at,
                completed_at=completed_at,
                world=world,
                parameters=parameters,
            )
        except EvaluationError as exc:
            raise EvaluationError(_with_trial(str(exc), index, trial["path"], ident)) from exc
        trace = observation.get("trace") if isinstance(observation, dict) else None
        samples = trace.get("samples") if isinstance(trace, dict) else None
        map_filename = (
            path_map.PATH_MAP_FILENAME if single_trial else f"{ident}-{path_map.PATH_MAP_FILENAME}"
        )
        map_artifact = path_map.build_path_map(
            samples,
            map_world,
            param_doc,
            limits,
            document["scenario"]["steps"],
            end=observation.get("end") if isinstance(observation, dict) else None,
            departure=departure_state(observation) if isinstance(observation, dict) else None,
            wall_contacts=observation.get("wall_contacts")
            if isinstance(observation, dict)
            else None,
            filename=map_filename,
        )
        if map_artifact is not None:
            svg_bytes = map_artifact.svg.encode("utf-8")
            document["inputs"].append(
                {
                    "role": "evaluator-output",
                    "uri": map_artifact.filename,
                    "sha256": hashlib.sha256(svg_bytes).hexdigest(),
                }
            )
            extra_files.append((map_artifact.filename, svg_bytes))
        documents.append((f"{ident}.json", json.dumps(document, indent=2) + "\n"))
    written = []
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / THRESHOLDS_FILENAME).write_bytes(bound)
    for name, raw_bytes in extra_files:
        (out_dir / name).write_bytes(raw_bytes)
    for name, text in documents:
        path = out_dir / name
        path.write_text(text, encoding="utf-8")
        written.append(path)
    return written


def _timestamp(value: str, name: str) -> None:
    if not isinstance(value, str) or len(value) != 20 or not value.endswith("Z"):
        raise ValueError(f"{name} must be a UTC timestamp like 2026-11-12T05:11:41Z, got {value!r}")


def _inputs(inputs: list[dict]) -> None:
    if not isinstance(inputs, list) or not inputs:
        raise ValueError("inputs must list at least one artifact")
    for item in inputs:
        if not isinstance(item, dict) or not {"role", "uri", "sha256"} <= item.keys():
            raise ValueError("each input needs role, uri, and sha256")
        digest = item["sha256"]
        if not isinstance(digest, str) or len(digest) != 64:
            raise ValueError(f"sha256 must be 64 hex characters, got {digest!r}")
