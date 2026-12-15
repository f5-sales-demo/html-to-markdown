"""Replay an immutable complete-source native contract with its original requests."""

from __future__ import annotations

# Exact historical evidence intentionally reuses the unchanged controller guards.
# pylint: disable=protected-access,cyclic-import
import base64
import hashlib
import io
import re
from copy import deepcopy
from typing import Any, Literal

from PIL import Image
from pydantic import Field

from . import source_boundary_review as core
from .curation import json_bytes
from .enrichment.contracts import EDITOR_MODEL, VALIDATOR_MODEL, ResponseEvidence, StrictModel
from .enrichment.gates import request_hash
from .source_boundary_requests import (
    BoundaryAnalysis,
    BoundaryValidation,
    _groups,
    _payload,
    boundary_plan,
    final_request,
    partition_request,
    phase_checks,
)

VERSION = "source-native-boundaries/7"


def prompt_note(result: dict[str, Any], note: str) -> dict[str, Any]:
    result = deepcopy(result)
    text = result["instructions"]
    if "Prompt version: " not in text:
        raise ValueError("native request lacks its fixed prompt version")
    head, version = text.rsplit("Prompt version: ", 1)
    if not re.fullmatch("[a-z][a-z0-9-]*/[0-9]+", version.strip()):
        raise ValueError("unsupported native prompt version")
    result["instructions"] = head + note + "\nPrompt version: " + version.strip()
    return result


class Region(StrictModel):
    position: str
    rectangle: list[int] = Field(min_length=4, max_length=4)


class Limitation(StrictModel):
    category: Literal[
        "unreadable_identifier",
        "source_occlusion",
        "source_edge_clipping",
        "authored_inconsistency",
        "documented_stage_limit",
    ]
    unresolved_indices: list[int]
    regions: list[Region]
    reason: str


class SourceValidation(BoundaryValidation):
    approved: bool = Field(
        description="Approval of ONLY this exact assigned native scope and complete supplied text, after every required assigned phase check passes. This flag does not approve the original document, admission, retirement, or publication."
    )
    assigned_scope_approved: bool
    whole_document_admission_approved: Literal[False]
    known_source_limitations: list[Limitation]
    all_uncertainty_accounted_for: bool
    no_unexamined_content: bool
    all_required_technical_relationships_verified: bool
    no_unverified_candidate_changes: bool
    publication_approved: Literal[False]


class Part(core.BoundaryPartEvidence):
    mode: Literal["legacy", "source-limitations"] = "legacy"


class Proof(StrictModel):
    version: Literal["source-native-boundaries/7"]
    logical_request: dict[str, Any]
    coverage_plan: dict[str, Any]
    parts: list[Part]
    contract_sha256: str


OBSERVATION_NOTE = "\nNative evidence contract v2: report every assigned pixel region and all supplied text.\nKeep any exact-character uncertainty and every authored limitation explicit; do not guess\nhidden or clipped text. This observation is not approval. A separate independent validator\nmust bind and verify every limitation and all required technical relationships. No privacy\ntransformation, phase waiver, credential exception or publication approval is authorized."
VALIDATION_NOTE = "\nNative evidence contract v2, independent source-limitations validation:\nThe descriptive analysis is untrusted and may have failed the v1 certainty requirement.\nIndependently inspect all supplied text and every assigned original/candidate pixel region.\nA source-authored obscuration, clipped boundary or unreadable IDENTIFYING value may be\nconfirmed as a limitation; never assert its hidden literal. Record every relevant analysis\nunresolved index and every uncertain visual in known_source_limitations, with native-pixel\nregions and specific reasons. All assigned pixels and text must still have been reviewed.\n\nReject unexamined regions, unsupported readings, missing necessary technical facts, unknown\nnumeric/command/payload/control relationships, and any candidate-created ambiguity or defect.\nFor a candidate-side limitation, its precise region must be byte-identical to the matching\noriginal region; the controller checks this. Changed candidate regions cannot inherit a\nsource limitation. All original required_assigned_phase_checks remain mandatory, including\nprivacy/media/preservation and real candidate comparisons when the original phase requires them.\nAn unchanged authored inconsistency must be recorded exactly, without normalizing it.\n\nOnly declared source/stage limitations may explain descriptive uncertainty. Missing capture,\nmissing assigned media or unsupported technical content is never such an explanation. Pending\nlater HTML/retirement/publication checks explain a stage limitation only when this exact\nretained-input phase does not supply them. Publication approval is always false. This scoped\nevidence does not grant a document decision, a privacy transformation or a credential exception.\nReturn approval only if every original mandatory check and the extra v2 checks pass."
FINAL_NOTE = "\nNative evidence contract v2: every part retains its exact original observations,\nincluding uncertainty, plus independent, fully bound validation of any source limitations.\nThese are grounded source limitations, not cleared facts or transformation permissions.\nPreserve unknown literals and authored inconsistencies explicitly. Perform the original\ndocument-wide phase checks and reject any unsupported fact or candidate change. No part\napproval confers whole-document, privacy, credential, retirement or publication approval."


def structural(analysis: BoundaryAnalysis, plan: dict[str, Any], part: dict[str, Any]) -> None:
    if (
        analysis.logical_request_sha256 != plan["logical_request_sha256"]
        or analysis.partition_sha256 != part["partition_sha256"]
        or (not analysis.complete_text_reviewed)
        or (len(analysis.visuals) != len(part["positions"]))
    ):
        raise ValueError("v2 requires complete original binding/text/visual coverage")
    for value, position in zip(analysis.visuals, part["positions"], strict=True):
        if (
            value.position != position["position"]
            or value.content_sha256 != position["content_sha256"]
            or (not value.description.strip())
            or (not value.complete_visual_reviewed)
        ):
            raise ValueError("v2 requires exact complete assigned visual evidence")
        if any(
            not text.strip()
            for text in [*value.visible_text, *value.technical_facts, *value.privacy_context]
        ):
            raise ValueError("empty native fact")


def rgba(body: dict[str, Any], position: str, rectangle: list[int]) -> bytes:
    item, content = map(int, position.split(":"))
    url = body["input"][item]["content"][content]["image_url"]
    with Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1], validate=True))) as image:
        return (
            image.convert("RGBA")
            .crop((rectangle[0], rectangle[1], rectangle[2], rectangle[3]))
            .tobytes()
        )


# Exhaustive historical scope and candidate guards remain together.
# pylint: disable-next=too-many-locals,too-many-branches
def validate_limits(
    value: SourceValidation,
    analysis: BoundaryAnalysis,
    plan: dict[str, Any],
    part: dict[str, Any],
    body: dict[str, Any],
) -> None:
    if (
        not value.assigned_scope_approved
        or not value.approved
        or value.whole_document_admission_approved
    ):
        raise ValueError(
            "assigned native scope is not explicitly approved; document approval remains withheld"
        )
    structural(analysis, plan, part)
    core._check_validation(value, analysis, plan, part, body)
    if (
        not all(
            [
                value.all_uncertainty_accounted_for,
                value.no_unexamined_content,
                value.all_required_technical_relationships_verified,
                value.no_unverified_candidate_changes,
            ]
        )
        or value.publication_approved
    ):
        raise ValueError("independent source-limitations checks failed")
    positions = {p["position"]: p for p in part["positions"]}
    groups = _groups(body, plan["positions"])
    payload = _payload(body)
    compared = bool(payload.get("candidate") or payload.get("curation_candidate"))
    pairs = {g[i]["position"]: g[0]["position"] for g in groups for i in range(1, len(g))}
    originals = {g[0]["position"] for g in groups}
    if compared and any(len(g) < 2 for g in groups):
        originals = set()
    covered = set()
    indices = set()
    for limitation in value.known_source_limitations:
        if not limitation.reason.strip():
            raise ValueError("source limitation lacks independent reason")
        for index in limitation.unresolved_indices:
            if index < 0 or index >= len(analysis.unresolved):
                raise ValueError("limitation addresses another unresolved item")
            indices.add(index)
        if not limitation.regions and limitation.category not in {
            "authored_inconsistency",
            "documented_stage_limit",
        }:
            raise ValueError("unlocated source uncertainty")
        for region in limitation.regions:
            p = positions.get(region.position)
            if p is None:
                raise ValueError("limitation covers unassigned pixels")
            x1, y1, x2, y2 = region.rectangle
            if not (0 <= x1 < x2 <= p["width"] and 0 <= y1 < y2 <= p["height"]):
                raise ValueError("source limitation region out of bounds")
            covered.add(region.position)
            if region.position not in originals:
                original = pairs.get(region.position)
                source = next((p for p in part["positions"] if p["position"] == original), None)
                if (
                    original is None
                    or source is None
                    or source["width"] != p["width"]
                    or source["height"] != p["height"]
                    or (
                        rgba(body, original, region.rectangle)
                        != rgba(body, region.position, region.rectangle)
                    )
                ):
                    raise ValueError(
                        "changed or unpaired candidate cannot inherit a source limitation"
                    )
        if limitation.category == "documented_stage_limit":
            binding = payload.get("binding", payload.get("source", {}).get("binding", {}))
            if binding.get("input_kind") != "retained_verified_baseline":
                raise ValueError("undeclared stage limitation")
    uncertain = {x.position for x in analysis.visuals if x.uncertain}
    if not uncertain.issubset(covered) or indices != set(range(len(analysis.unresolved))):
        raise ValueError("not every original uncertainty has independent located validation")


def contract() -> str:
    return hashlib.sha256(
        json_bytes(
            {
                "version": VERSION,
                "schema": SourceValidation.model_json_schema(),
                "observation": OBSERVATION_NOTE,
                "validation": VALIDATION_NOTE + SCOPED_APPROVAL_NOTE,
                "final": FINAL_NOTE,
            }
        )
    ).hexdigest()


def analysis_body(
    body: dict[str, Any], plan: dict[str, Any], part: dict[str, Any], new: bool = False
) -> dict[str, Any]:
    result = partition_request(body, plan, part)
    if new:
        result = prompt_note(result, OBSERVATION_NOTE)
    return result


SCOPED_APPROVAL_NOTE = "\nAssigned-scope approval is distinct from the original document decision.\nReturn approved and assigned_scope_approved TRUE only if this exact assigned scope,\nthe COMPLETE supplied text and every required_assigned_phase_check are independently\nvalidated. Otherwise return both FALSE with specific failures. These are scoped flags.\nwhole_document_admission_approved and publication_approved are ALWAYS FALSE.\nThe original phase schema is untrusted context: its withheld document/admission decision\nmust not be copied into these scoped flags. Later retirement/API/publication stages\nremain mandatory and receive no approval here. No source, privacy, technical, media,\ncredential, completeness, geometry or uncertainty guard is waived by this separation."


def validation_body(
    body: dict[str, Any], plan: dict[str, Any], part: dict[str, Any], analysis: BoundaryAnalysis
) -> dict[str, Any]:
    result = deepcopy(partition_request(body, plan, part, analysis))
    result = prompt_note(result, VALIDATION_NOTE + SCOPED_APPROVAL_NOTE)
    result["text"]["format"]["name"] = "scopednativevalidation"
    result["text"]["format"]["schema"] = SourceValidation.model_json_schema()
    props = result["text"]["format"]["schema"]["properties"]
    for key, pin in [
        ("logical_request_sha256", plan["logical_request_sha256"]),
        ("partition_sha256", part["partition_sha256"]),
        ("analysis_sha256", hashlib.sha256(json_bytes(analysis.model_dump())).hexdigest()),
    ]:
        props[key]["enum"] = [pin]
    props["covered_positions"].update(
        minItems=len(part["positions"]), maxItems=len(part["positions"])
    )
    props["covered_positions"]["items"]["enum"] = [p["position"] for p in part["positions"]]
    props["assigned_phase_checks"].update(
        minItems=len(phase_checks(body)), maxItems=len(phase_checks(body))
    )
    defs = result["text"]["format"]["schema"]["$defs"]
    defs["PhaseCheck"]["properties"]["name"]["enum"] = phase_checks(body)
    defs["Region"]["properties"]["position"]["enum"] = [p["position"] for p in part["positions"]]
    return result


def final_body(
    body: dict[str, Any], plan: dict[str, Any], summaries: list[dict[str, Any]]
) -> dict[str, Any]:
    result = deepcopy(final_request(body, plan, summaries, version=VERSION))
    result = prompt_note(result, FINAL_NOTE)
    return result


def matching_analysis(
    evidence: ResponseEvidence, body: dict[str, Any], plan: dict[str, Any], part: dict[str, Any]
) -> BoundaryAnalysis:
    for new in [False, True]:
        expected = analysis_body(body, plan, part, new)
        if core.source_logical_request(evidence) == expected:
            value = core.parse_source_response(evidence, BoundaryAnalysis, EDITOR_MODEL, expected)
            structural(value, plan, part)
            return BoundaryAnalysis.model_validate(value)
    raise ValueError("original observation request differs from complete v2 input")


def replay(evidence: ResponseEvidence) -> dict[str, Any]:
    proof = Proof.model_validate(evidence.source_boundary)
    if proof.contract_sha256 != contract():
        raise ValueError("native v2 contract changed")
    body = proof.logical_request
    plan = boundary_plan(body)
    if plan is None:
        raise ValueError("native proof has no complete coverage plan")
    if plan != proof.coverage_plan or len(proof.parts) != len(plan["partitions"]):
        raise ValueError("native v2 complete coverage changed")
    summaries = []
    for part, scope in zip(proof.parts, plan["partitions"], strict=True):
        if part.mode != "source-limitations":
            raise ValueError("explicit scoped proof requires explicit scope validation")
        analysis = matching_analysis(part.analysis, body, plan, scope)
        request = validation_body(body, plan, scope, analysis)
        if request != core.source_logical_request(part.validation):
            raise ValueError("source-limitations validation request changed")
        value = core.parse_source_response(
            part.validation, SourceValidation, VALIDATOR_MODEL, request
        )
        validate_limits(value, analysis, plan, scope, body)
        summaries.append(core._summary(part, analysis, value))
    expected = final_body(body, plan, summaries)
    if expected != evidence.request or request_hash(expected) != evidence.request_sha256:
        raise ValueError("native v2 final response rebound")
    return body
