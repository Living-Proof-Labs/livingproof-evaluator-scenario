# SPDX-License-Identifier: Apache-2.0
"""The evaluator contract schemas, read from the installed ``livingproof-evaluator`` package.

The package ships the schemas it was released with (``livingproof_evaluator_schema.SCHEMA_ROOT``,
livingproof-evaluator#127). Tests validate this evaluator's descriptor and results against them,
with no network access. A contract upgrade is a bump of the dependency, not a new copied tree.

The scenario payload schemas are the exception (#166): this package owns and ships them under
its own identifiers (``livingproof_evaluator_scenario.schemas``). The locked contract package
still names a scenario payload by its old ``livingproof-evaluator`` identifiers. Those resolve to
an open object, the shape livingproof-evaluator#185 gives the payload, never to the contract
package's files and never to this package's copies. So the shared schema checks the envelope and
this package's schema checks the payload, each on its own.
"""

from __future__ import annotations

import copy
import json

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.exceptions import Unretrievable
from referencing.jsonschema import DRAFT202012

from livingproof_evaluator_scenario.schemas import scenario_schema, scenario_schemas

# The payload slot the shared envelopes leave once they reference no evaluator-specific schema.
OPEN_PAYLOAD = {"type": "object"}

# Schemas name each other by this identifier. It is a name, not an address to download from.
SCHEMA_ID_PREFIX = "https://github.com/Living-Proof-Labs/livingproof-evaluator/schema/"

# Optional live section from livingproof-evaluator#243, applied when the installed v1 contract
# package does not yet define properties.live.
LIVE_DESCRIPTOR_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["protocol", "arguments"],
    "properties": {
        "protocol": {"const": "livingproof-evaluator-live/1"},
        "arguments": {
            "type": "array",
            "minItems": 1,
            "items": {
                "oneOf": [
                    {"$ref": "#/$defs/argument_without_media_dir"},
                    {"$ref": "#/$defs/conditional"},
                ]
            },
            "oneOf": [
                {"contains": {"type": "string", "pattern": r"\{result\}"}},
                {"contains": {"type": "string", "pattern": r"\{result_dir\}"}},
            ],
        },
        "can_end_trial": {"type": "boolean", "default": False},
    },
}


def schema_root():
    """Looked up at call time, so the package that is installed now is the one that is read."""
    import livingproof_evaluator_schema

    return livingproof_evaluator_schema.SCHEMA_ROOT


def _document(relative: str) -> dict:
    return json.loads(schema_root().joinpath(*relative.split("/")).read_text(encoding="utf-8"))


def _retrieve(uri: str) -> Resource:
    owned = scenario_schemas()
    if uri in owned:
        return Resource.from_contents(owned[uri], default_specification=DRAFT202012)
    if not uri.startswith(SCHEMA_ID_PREFIX):
        raise Unretrievable(f"no schema for {uri}")
    if uri[len(SCHEMA_ID_PREFIX) :].startswith("scenario/"):
        return Resource.from_contents(OPEN_PAYLOAD, default_specification=DRAFT202012)
    return Resource.from_contents(
        _document(uri[len(SCHEMA_ID_PREFIX) :]), default_specification=DRAFT202012
    )


def validator(name: str) -> Draft202012Validator:
    """A validator for one schema file of the installed package, such as ``implementation``."""
    return Draft202012Validator(
        _document(f"{name}.schema.json"), registry=Registry(retrieve=_retrieve)
    )


def implementation_validator() -> Draft202012Validator:
    schema = copy.deepcopy(_document("implementation.schema.json"))
    props = schema.setdefault("properties", {})
    if "live" not in props:
        props["live"] = LIVE_DESCRIPTOR_SCHEMA
    return Draft202012Validator(schema, registry=Registry(retrieve=_retrieve))


class EnvelopeAndPayload:
    """The shared envelope schema, then this package's schema on the ``scenario`` payload."""

    def __init__(self, envelope: Draft202012Validator, payload: Draft202012Validator) -> None:
        self.envelope = envelope
        self.payload = payload

    def iter_errors(self, instance):
        yield from self.envelope.iter_errors(instance)
        if isinstance(instance, dict) and "scenario" in instance:
            for error in self.payload.iter_errors(instance["scenario"]):
                error.path.appendleft("scenario")
                yield error


def envelope_validator() -> Draft202012Validator:
    """The shared evaluator-result schema alone; the scenario payload is an open object here."""
    return validator("evaluator-result")


def result_validator() -> EnvelopeAndPayload:
    """A written result: the shared envelope and this package's scenario result payload."""
    return EnvelopeAndPayload(envelope_validator(), scenario_validator("result"))


def request_validator() -> EnvelopeAndPayload:
    """A request: the shared envelope and this package's scenario request payload."""
    return EnvelopeAndPayload(validator("evaluator-request"), scenario_validator("request"))


def scenario_validator(name: str) -> Draft202012Validator:
    """A validator for this package's scenario ``request`` or ``result`` schema."""
    return Draft202012Validator(scenario_schema(name), registry=Registry(retrieve=_retrieve))
