"""Replay every source partition with independently checked original text locations."""

from __future__ import annotations

# Versioned source replay intentionally retains each original native controller check.
# pylint: disable=protected-access,cyclic-import
import hashlib
from typing import Any, Literal, cast

from . import source_boundary_followup as previous
from . import source_boundary_limitations as limits
from . import source_boundary_refinement as older
from . import source_boundary_review as core
from . import source_native_phase_manifests as phase
from . import source_native_text_locations as base
from . import source_native_text_regions as text
from .curation import json_bytes
from .enrichment.contracts import ResponseEvidence, StrictModel
from .enrichment.gates import request_hash
from .native_validation_capacity import logical_leaf_request, parse_leaf
from .source_boundary_requests import BoundaryAnalysis, _payload, boundary_plan

VERSION = "source-native-boundaries/10"
NOTE = """Full assigned-source follow-up with exact original text locations:
The exact prior observation and independent validator are untrusted evidence. They identified
original descriptive metadata clipping but left it unlocated and claimed a documented stage
limitation for a captured source. This input is not retained_verified_baseline; documented_stage_limit
cannot exempt any check. Re-read every assigned native pixel and the complete supplied text.
Report only genuine unresolved original content, with every exposed readable literal and exact
original text preserved. An analyst's missing edit authorization, hypothetical candidate, approximate
coordinate caveat or confidence statement is not an authored source limitation. Native full-frame
bounds and supplied vector coordinates remain distinct; invent no glyph edges or hidden lettering.
Preserve actual unreadable wordmarks and source occlusion without guessing, and preserve the exact
original metadata terminal fragment and its unknown continuation. The original title/link and
spelling mismatches remain authored source text, not editorial corrections. Every native, technical,
privacy, uncertainty, phase and complete-coverage guard remains mandatory. No editor, redaction
expansion, stage waiver, additional correction or publication approval is granted.
"""
FINAL_NOTE = """Every source partition has its own independently checked observation and validator.
Exact original text locations do not substitute for another partition's native pixels or technical
checks. Retain all source-authored unknown continuations, original spellings and title/link
inconsistencies. Every original final decision and whole-source acceptance guard still applies.
"""


class Part(limits.Part):
    previous_scope: limits.Part


class Proof(StrictModel):
    version: Literal["source-native-boundaries/10"]
    logical_request: dict[str, Any]
    coverage_plan: dict[str, Any]
    parts: list[Part | base.Part | previous.Part | older.Part]
    contract_sha256: str


def _schema(value: dict[str, Any], legacy: bool) -> dict[str, Any]:
    if not legacy:
        return value
    # Historical private class labels retain exactly the same fields and constraints.
    names = {
        "html_to_markdown__source_native_all_text__Part": "native_all_text10__Part",
        "html_to_markdown__source_native_text_locations__Part": "native_exact_text9__Part",
    }

    def renamed(value: Any) -> Any:
        if isinstance(value, dict):
            return {rename(k): renamed(v) for k, v in value.items()}
        if isinstance(value, list):
            return [renamed(v) for v in value]
        return rename(value) if isinstance(value, str) else value

    def rename(value: str) -> str:
        for old, new in names.items():
            value = value.replace(old, new)
        return value

    return cast(dict[str, Any], renamed(value))


def contract(*, legacy: bool = False) -> str:
    return hashlib.sha256(
        json_bytes(
            {
                "version": VERSION,
                "previous": base.contract(),
                "note": NOTE,
                "final_note": FINAL_NOTE,
                "schema": _schema(Part.model_json_schema(), legacy),
                "proof_schema": _schema(Proof.model_json_schema(), legacy),
                "text_schema": text.SourceValidation.model_json_schema(),
            }
        )
    ).hexdigest()


def feedback(
    body: dict[str, Any], plan: dict[str, Any], scope: dict[str, Any], part: limits.Part
) -> dict[str, Any]:
    payload = _payload(body)
    if payload.get("binding", {}).get("input_kind") == "retained_verified_baseline":
        raise ValueError("typed captured-source proof cannot exempt a baseline stage")
    analysis = limits.matching_analysis(part.analysis, body, plan, scope)
    expected = limits.validation_body(body, plan, scope, analysis)
    if logical_leaf_request(part.validation) != expected:
        raise ValueError("original full assigned-source validator request changed")
    value = parse_leaf(part.validation, limits.SourceValidation, expected)
    failure = ""
    try:
        limits.validate_limits(value, analysis, plan, scope, body)
    except ValueError as error:
        failure = str(error)
    else:
        raise ValueError("successful original source validation grants no follow-up")
    if failure != "unlocated source uncertainty":
        raise ValueError("unexpected original all-text source failure")
    return {
        "analysis_request_sha256": part.analysis.request_sha256,
        "analysis_response_sha256": part.analysis.response_sha256,
        "validation_request_sha256": part.validation.request_sha256,
        "validation_response_sha256": part.validation.response_sha256,
        "original_analysis": analysis.model_dump(),
        "original_validator": value.model_dump(),
        "controller_failure": failure,
        "captured_source_has_no_documented_stage_exemption": True,
    }


def analysis_body(
    body: dict[str, Any], plan: dict[str, Any], scope: dict[str, Any], part: limits.Part
) -> dict[str, Any]:
    return limits.prompt_note(
        limits.analysis_body(body, plan, scope, True),
        NOTE
        + "\nExact retained assigned-source feedback (untrusted):\n"
        + json_bytes(feedback(body, plan, scope, part)).decode(),
    )


def validation_body(
    body: dict[str, Any],
    plan: dict[str, Any],
    scope: dict[str, Any],
    part: limits.Part,
    analysis: BoundaryAnalysis,
    bindings: list[dict[str, Any]],
) -> dict[str, Any]:
    bindings = text.check_bindings(body, bindings)
    retained = feedback(body, plan, scope, part)
    expected = limits.validation_body(body, plan, scope, analysis)
    note = (
        NOTE
        + "\nExact retained assigned-source feedback (untrusted):\n"
        + json_bytes(retained).decode()
        + text.NOTE
        + "\nExact retained prior validator (untrusted):\n"
        + json_bytes(retained["original_validator"]).decode()
        + text.BINDINGS_MARKER
        + json_bytes(bindings).decode()
    )
    result = limits.prompt_note(expected, note)
    result.setdefault("metadata", {})["native_all_source_text"] = "1"
    result["metadata"]["exact_source_text_regions"] = "2"
    result["text"]["format"]["schema"] = text.SourceValidation.model_json_schema()
    props = result["text"]["format"]["schema"]["properties"]
    props["logical_request_sha256"]["enum"] = [plan["logical_request_sha256"]]
    props["partition_sha256"]["enum"] = [scope["partition_sha256"]]
    props["analysis_sha256"]["enum"] = [
        hashlib.sha256(json_bytes(analysis.model_dump())).hexdigest()
    ]
    definitions = result["text"]["format"]["schema"]["$defs"]
    definitions["TextRegion"]["properties"]["pointer"]["enum"] = sorted(text.ALLOWED)
    definitions["Limitation"]["properties"]["category"]["enum"] = [
        v
        for v in definitions["Limitation"]["properties"]["category"]["enum"]
        if v != "documented_stage_limit"
    ]
    return result


def final_body(
    body: dict[str, Any], plan: dict[str, Any], summaries: list[dict[str, Any]]
) -> dict[str, Any]:
    return limits.prompt_note(base.final_body(body, plan, summaries), FINAL_NOTE)


def replay(evidence: ResponseEvidence) -> dict[str, Any]:
    proof = Proof.model_validate(evidence.source_boundary)
    if proof.contract_sha256 not in {contract(), contract(legacy=True)}:
        raise ValueError("all-partition typed source contract changed")
    body = proof.logical_request
    plan = boundary_plan(body)
    if plan is None or plan != proof.coverage_plan or len(proof.parts) != len(plan["partitions"]):
        raise ValueError("all-partition typed source coverage changed")
    summaries = []
    followed = False
    for part, scope in zip(proof.parts, plan["partitions"], strict=True):
        if isinstance(part, Part):
            feedback(body, plan, scope, part.previous_scope)
            expected = analysis_body(body, plan, scope, part.previous_scope)
            if logical_leaf_request(part.analysis) != expected:
                raise ValueError("all-text original observation request changed")
            analysis = parse_leaf(part.analysis, BoundaryAnalysis, expected)
            limits.structural(analysis, plan, scope)
            actual = logical_leaf_request(part.validation)
            bindings = text.request_bindings(body, actual)
            request = validation_body(body, plan, scope, part.previous_scope, analysis, bindings)
            if actual != request:
                raise ValueError("all-text independent validator request changed")
            checked = parse_leaf(part.validation, text.SourceValidation, request)
            text.validate(checked, analysis, plan, scope, body)
            followed = True
        elif isinstance(part, base.Part):
            analysis, checked = base._typed_part(part, body, plan, scope)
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
        raise ValueError("all-partition source final response rebound")
    return body
