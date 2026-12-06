# SPDX-License-Identifier: Apache-2.0
"""The evaluator contract schemas, read from the installed ``livingproof-evaluator`` package.

The package ships the schemas it was released with (``livingproof_evaluator_schema.SCHEMA_ROOT``,
livingproof-evaluator#127). Tests validate this evaluator's descriptor and results against them,
with no network access. A contract upgrade is a bump of the dependency, not a new copied tree.

The scenario payload schemas are the exception (#166): this package owns and ships them
(``livingproof_evaluator_scenario.schemas``). The generic envelopes still name them by their
``livingproof-evaluator`` identifier, so those identifiers resolve to this package's copies and are
never read from the installed contract package.
"""

from __future__ import annotations

import json

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.exceptions import Unretrievable
from referencing.jsonschema import DRAFT202012

from livingproof_evaluator_scenario.schemas import scenario_schema, scenario_schemas

# Schemas name each other by this identifier. It is a name, not an address to download from.
SCHEMA_ID_PREFIX = "https://github.com/Living-Proof-Labs/livingproof-evaluator/schema/"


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
    if not uri.startswith(SCHEMA_ID_PREFIX) or uri[len(SCHEMA_ID_PREFIX) :].startswith("scenario/"):
        raise Unretrievable(f"no schema for {uri}")
    return Resource.from_contents(
        _document(uri[len(SCHEMA_ID_PREFIX) :]), default_specification=DRAFT202012
    )


def validator(name: str) -> Draft202012Validator:
    """A validator for one schema file of the installed package, such as ``implementation``."""
    return Draft202012Validator(
        _document(f"{name}.schema.json"), registry=Registry(retrieve=_retrieve)
    )


def implementation_validator() -> Draft202012Validator:
    return validator("implementation")


def result_validator() -> Draft202012Validator:
    return validator("evaluator-result")


def scenario_validator(name: str) -> Draft202012Validator:
    """A validator for this package's scenario ``request`` or ``result`` schema."""
    return Draft202012Validator(scenario_schema(name), registry=Registry(retrieve=_retrieve))
