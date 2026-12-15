"""Replay complete source decisions with independently located original text limitations."""

from __future__ import annotations

# Versioned source replay intentionally reuses the unchanged native controller guards.
# pylint: disable=protected-access,cyclic-import
import hashlib
from typing import Any, Literal

from . import source_boundary_followup as previous
from . import source_boundary_limitations as limits
from . import source_boundary_refinement as older
from . import source_boundary_review as core
from . import source_native_phase_manifests as phase
from . import source_native_text_regions as text
from .curation import json_bytes
from .enrichment.contracts import ResponseEvidence, StrictModel
from .enrichment.gates import request_hash
from .native_validation_capacity import logical_leaf_request, parse_leaf
from .source_boundary_requests import boundary_plan

VERSION = "source-native-boundaries/9"
FINAL_NOTE = """Complete exact source-text proof:
The supplied source text limitations bind exact original JSON pointers, complete string
hashes and located source substrings. Original HTML already contains the terminal descriptive
clipping; preserve its unknown continuation and exact authored title/link inconsistency.
These located source limitations approve no candidate transformation or technical-field
exception. Independently check the complete original article, every assigned image, all
required source/phase/privacy/uncertainty checks and every partition. Reject a changed,
unlocated or unsupported limitation. No editor, redaction expansion or publication is granted.
"""


class Part(phase.Part):
    previous_phase: phase.Part


class Proof(StrictModel):
    version: Literal["source-native-boundaries/9"]
    logical_request: dict[str, Any]
    coverage_plan: dict[str, Any]
    parts: list[Part | previous.Part | older.Part]
    contract_sha256: str


def contract() -> str:
    return hashlib.sha256(
        json_bytes(
            {
                "version": VERSION,
                "previous": phase.contract(),
                "text_note": text.NOTE,
                "schema": Part.model_json_schema(),
                "text_schema": text.SourceValidation.model_json_schema(),
                "allowed_text_pointers": sorted(text.ALLOWED),
                "final_note": FINAL_NOTE,
            }
        )
    ).hexdigest()


def final_body(
    body: dict[str, Any], plan: dict[str, Any], summaries: list[dict[str, Any]]
) -> dict[str, Any]:
    return limits.prompt_note(phase.final_body(body, plan, summaries), FINAL_NOTE)


def _typed_part(
    part: Part, body: dict[str, Any], plan: dict[str, Any], scope: dict[str, Any]
) -> tuple[Any, text.SourceValidation]:
    parent = part.previous_phase.previous_followup
    if (
        part.analysis != parent.analysis
        or part.previous_followup != parent
        or part.previous_refinement != parent.previous_refinement
        or part.previous_phase.analysis != parent.analysis
        or part.previous_phase.previous_refinement != parent.previous_refinement
    ):
        raise ValueError("original typed source observation or lineage changed")
    analysis, _ = phase.original_analysis(body, plan, scope, parent)
    expected_prior = phase.validation_body(body, plan, scope, parent, analysis)
    if logical_leaf_request(part.previous_phase.validation) != expected_prior:
        raise ValueError("retained phase validation request changed")
    actual = logical_leaf_request(part.validation)
    bindings = text.request_bindings(body, actual)
    expected = text.body_request(
        body, plan, scope, parent, analysis, part.previous_phase.validation, bindings
    )
    if actual != expected:
        raise ValueError("independent typed text validation request changed")
    checked = parse_leaf(part.validation, text.SourceValidation, expected)
    text.validate(checked, analysis, plan, scope, body)
    return analysis, checked


def replay(evidence: ResponseEvidence) -> dict[str, Any]:
    proof = Proof.model_validate(evidence.source_boundary)
    if proof.contract_sha256 != contract():
        raise ValueError("complete typed source contract changed")
    body = proof.logical_request
    plan = boundary_plan(body)
    if plan is None or plan != proof.coverage_plan or len(proof.parts) != len(plan["partitions"]):
        raise ValueError("complete typed source coverage changed")
    summaries = []
    followed = False
    for part, scope in zip(proof.parts, plan["partitions"], strict=True):
        if isinstance(part, Part):
            analysis, checked = _typed_part(part, body, plan, scope)
            followed = True
        elif isinstance(part, previous.Part):
            analysis, request = phase.original_analysis(body, plan, scope, part)
            checked = parse_leaf(part.validation, limits.SourceValidation, request)
            limits.validate_limits(checked, analysis, plan, scope, body)
        else:
            analysis, checked = previous._previous_part(body, plan, scope, part)
        summaries.append(core._summary(part, analysis, checked))
    expected = final_body(body, plan, summaries)
    if expected != evidence.request:
        legacy = text.legacy_final_request(expected)
        if legacy == evidence.request:
            expected = legacy
    if (
        not followed
        or expected != evidence.request
        or request_hash(expected) != evidence.request_sha256
    ):
        raise ValueError("complete typed source final response rebound")
    return body
