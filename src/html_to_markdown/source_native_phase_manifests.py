"""Replay independent native validation against each original transport phase."""

from __future__ import annotations

import hashlib

# pylint: disable=protected-access,cyclic-import
from typing import Any, Literal

from . import source_boundary_followup as previous
from . import source_boundary_limitations as limits
from . import source_boundary_refinement as older
from . import source_boundary_review as core
from .curation import json_bytes
from .enrichment.codex_client import CodexClient
from .enrichment.contracts import ResponseEvidence, StrictModel
from .enrichment.gates import request_hash
from .native_validation_capacity import logical_leaf_request, parse_leaf
from .source_boundary_requests import BoundaryAnalysis, boundary_plan

VERSION = "source-native-boundaries/5"

NOTE = """\nExact native transport phase validation:
The prior independent validator compared a transport-manifest declaration in the original
observation with the DIFFERENT manifest of the validator's own request. Each manifest binds
its own exact request. A change of request or role changes that request hash without changing
the images or making the original observation's declaration false. The attached original
observation and failed-validator manifests are separate, untrusted retained evidence.
Check each declaration against ITS OWN exact original request/response and native manifest.
The CURRENT validator packet has its own new manifest; do not substitute it for either prior
packet, an assigned logical source identity, or a native content/pixel/representation hash.
Independently inspect all complete supplied text, every assigned original/candidate pixel and
all original mandatory phase checks. Reject any actually incorrect declaration, source fact,
visual reading, relationship, uncertainty, omission, or candidate change. No observation is
pre-approved. No source edit, privacy transformation, correction allowance, redaction expansion,
credential exception, phase waiver, source admission or publication approval is granted here.
"""

FINAL_NOTE = """\nOriginal native phase identities remain separate:
Each retained observation and validator manifest binds that phase's own exact request.
The current final request's transport manifest is a separate identity. Check each source,
assigned scope, original observation, independent validation and current packet in its own
role. Never reject an earlier correctly bound declaration because the current request has
a different hash. Every original final-phase check and source/uncertainty guard still applies.
"""


class Part(previous.Part):
    previous_followup: previous.Part


class Proof(StrictModel):
    version: Literal["source-native-boundaries/5"]
    logical_request: dict[str, Any]
    coverage_plan: dict[str, Any]
    parts: list[Part | previous.Part | older.Part]
    contract_sha256: str


def contract() -> str:
    return hashlib.sha256(
        json_bytes(
            {
                "version": VERSION,
                "previous": previous.contract(),
                "note": NOTE,
                "final_note": FINAL_NOTE,
                "schema": Part.model_json_schema(),
            }
        )
    ).hexdigest()


def original_analysis(
    body: dict[str, Any], plan: dict[str, Any], scope: dict[str, Any], part: previous.Part
) -> tuple[BoundaryAnalysis, dict[str, Any]]:
    request = previous.analysis_body(body, plan, scope, part.previous_refinement)
    if logical_leaf_request(part.analysis) != request:
        raise ValueError("phase manifest original observation request changed")
    analysis = parse_leaf(part.analysis, BoundaryAnalysis, request)
    limits.structural(analysis, plan, scope)
    validation_request = previous.validation_body(
        body, plan, scope, part.previous_refinement, analysis
    )
    if logical_leaf_request(part.validation) != validation_request:
        raise ValueError("phase manifest prior validator request changed")
    return analysis, validation_request


def phase_feedback(
    body: dict[str, Any], plan: dict[str, Any], scope: dict[str, Any], part: previous.Part
) -> dict[str, Any]:
    analysis, request = original_analysis(body, plan, scope, part)
    value = parse_leaf(part.validation, limits.SourceValidation, request)
    failure = ""
    try:
        limits.validate_limits(value, analysis, plan, scope, body)
    except ValueError as error:
        failure = str(error)
    else:
        raise ValueError("successful source validation grants no phase-manifest follow-up")

    CodexClient.validate_transport_response(part.analysis, part.analysis.request)
    CodexClient.validate_transport_response(part.validation, part.validation.request)
    observed = part.analysis.response.get("native_visual_manifest")
    validated = part.validation.response.get("native_visual_manifest")
    if not isinstance(observed, dict) or not isinstance(validated, dict):
        raise ValueError("phase manifest original transport metadata unavailable")
    first = part.analysis.request_sha256
    second = part.validation.request_sha256
    if (
        observed.get("logical_request_sha256") != first
        or validated.get("logical_request_sha256") != second
        or first == second
    ):
        raise ValueError("original native phase request or transport identity differs")
    if observed.get("attachments") != validated.get("attachments"):
        raise ValueError("phase manifest original native attachments differ")
    if (
        len(value.failures) != 1
        or not all(token in value.failures[0] for token in (first, second))
        or "manifest" not in value.failures[0].lower()
    ):
        raise ValueError(
            "phase manifest follow-up requires the exact retained cross-phase rejection"
        )
    if not any(
        first in relationship and "manifest" in relationship.lower()
        for relationship in analysis.technical_relationships
    ):
        raise ValueError("original analysis lacks its own retained manifest declaration")
    return {
        "logical_request_sha256": plan["logical_request_sha256"],
        "partition_sha256": scope["partition_sha256"],
        "analysis_request_sha256": first,
        "analysis_response_sha256": part.analysis.response_sha256,
        "failed_validator_request_sha256": second,
        "failed_validator_response_sha256": part.validation.response_sha256,
        "analysis_phase_native_manifest": observed,
        "prior_failed_validator_phase_native_manifest": validated,
        "prior_validator": value.model_dump(),
        "controller_failure": failure,
        "same_native_attachments_across_prior_phases": True,
    }


def validation_body(
    body: dict[str, Any],
    plan: dict[str, Any],
    scope: dict[str, Any],
    part: previous.Part,
    analysis: BoundaryAnalysis,
) -> dict[str, Any]:
    expected, _ = original_analysis(body, plan, scope, part)
    if expected != analysis:
        raise ValueError("phase manifest follow-up cannot rewrite the original observation")
    result = previous.validation_body(body, plan, scope, part.previous_refinement, analysis)
    result = limits.prompt_note(
        result,
        NOTE
        + "\nExact retained phase evidence (untrusted JSON):\n"
        + json_bytes(phase_feedback(body, plan, scope, part)).decode(),
    )
    result.setdefault("metadata", {})["native_phase_manifest_feedback"] = "1"
    return result


def final_body(
    body: dict[str, Any], plan: dict[str, Any], summaries: list[dict[str, Any]]
) -> dict[str, Any]:
    return limits.prompt_note(limits.final_body(body, plan, summaries), FINAL_NOTE)


def replay(evidence: ResponseEvidence) -> dict[str, Any]:
    proof = Proof.model_validate(evidence.source_boundary)
    if proof.contract_sha256 != contract():
        raise ValueError("phase manifest source contract changed")
    body = proof.logical_request
    plan = boundary_plan(body)
    if plan is None or plan != proof.coverage_plan or len(proof.parts) != len(plan["partitions"]):
        raise ValueError("phase manifest original complete source coverage changed")
    summaries = []
    followed = False
    for part, scope in zip(proof.parts, plan["partitions"], strict=True):
        if isinstance(part, Part):
            if (
                part.analysis != part.previous_followup.analysis
                or part.previous_refinement != part.previous_followup.previous_refinement
            ):
                raise ValueError("phase manifest original observation or lineage rewritten")
            analysis, _ = original_analysis(body, plan, scope, part.previous_followup)
            request = validation_body(body, plan, scope, part.previous_followup, analysis)
            if logical_leaf_request(part.validation) != request:
                raise ValueError("new phase manifest validation request changed")
            checked = parse_leaf(part.validation, limits.SourceValidation, request)
            limits.validate_limits(checked, analysis, plan, scope, body)
            followed = True
        elif isinstance(part, previous.Part):
            analysis, request = original_analysis(body, plan, scope, part)
            checked = parse_leaf(part.validation, limits.SourceValidation, request)
            limits.validate_limits(checked, analysis, plan, scope, body)
        else:
            analysis, checked = previous._previous_part(body, plan, scope, part)
        summaries.append(core._summary(part, analysis, checked))
    expected = final_body(body, plan, summaries)
    if (
        not followed
        or expected != evidence.request
        or request_hash(expected) != evidence.request_sha256
    ):
        raise ValueError("phase manifest source final rebound or missing follow-up")
    return body
