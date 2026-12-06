# SPDX-License-Identifier: Apache-2.0
"""The scenario request and result schemas, owned and shipped by this package (#166).

They are package data under ``schema/``, read through :mod:`importlib.resources`, so an installed
wheel carries them. They used to live in the generic contract package ``livingproof-evaluator``
as ``schema/scenario/``; that package keeps only what every evaluator shares.

Each schema has this repository's identifier (``.../livingproof-evaluator-scenario/schema/``). It
is a name, not an address. The generic contract references no evaluator-specific schema: the shared
envelope checks the envelope, and these schemas check the scenario payload inside it.
"""

from __future__ import annotations

import json
from importlib import resources

SCHEMA_ROOT = resources.files("livingproof_evaluator_scenario") / "schema"
NAMES = ("request", "result")


def scenario_schema(name: str) -> dict:
    """The scenario ``request`` or ``result`` schema document."""
    if name not in NAMES:
        raise ValueError(f"no scenario schema named {name!r}; expected one of {NAMES}")
    return json.loads(SCHEMA_ROOT.joinpath(f"{name}.schema.json").read_text(encoding="utf-8"))


def scenario_schemas() -> dict[str, dict]:
    """Every scenario schema, keyed by its ``$id``."""
    documents = (scenario_schema(name) for name in NAMES)
    return {document["$id"]: document for document in documents}
