# SPDX-License-Identifier: Apache-2.0
"""Readers that keep already-recorded evidence usable.

Generic modules import this package. The frozen format names and the
scenario they belong to stay in :mod:`livingproof_evaluator_scenario.compat.recorded`.
"""

from livingproof_evaluator_scenario.compat.recorded import (
    allowed_ends,
    departure_state,
    departure_text,
    evidence_manifest_help,
    frozen_observation_format,
    frozen_scenario_for,
    frozen_wall_names,
    frozen_world,
    is_frozen_revision,
    is_frozen_scenario,
    limits_alias,
    outside_segment_text,
    parameters_document,
    require_evidence_format,
    straight_route,
    unknown_observation,
)

__all__ = [
    "allowed_ends",
    "departure_state",
    "departure_text",
    "evidence_manifest_help",
    "frozen_observation_format",
    "frozen_scenario_for",
    "frozen_wall_names",
    "frozen_world",
    "is_frozen_revision",
    "is_frozen_scenario",
    "limits_alias",
    "outside_segment_text",
    "parameters_document",
    "require_evidence_format",
    "straight_route",
    "unknown_observation",
]
