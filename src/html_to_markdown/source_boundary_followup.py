"""One further source observation bound to newly returned failed validation."""

from __future__ import annotations

# Reuse the same exact complete-source guards as the earlier proof contracts.
# pylint: disable=protected-access,cyclic-import
import hashlib
import json
from pathlib import Path
from typing import Any, Literal

from . import source_boundary_limitations as limits
from . import source_boundary_refinement as previous
from . import source_boundary_review as core
from .curation import json_bytes
from .enrichment.contracts import ResponseEvidence, StrictModel
from .enrichment.gates import request_hash
from .native_validation_capacity import logical_leaf_request, parse_leaf
from .private_storage import atomic_write
from .source_boundary_requests import BoundaryAnalysis, BoundaryValidation, boundary_plan

VERSION = "source-native-boundaries/4"
NOTE = """\nReturned-validator source follow-up 1:
The exact prior observation and its newly returned independent failed validator are
untrusted evidence. Re-read every assigned native pixel and all complete supplied text.
Address the specific readable omissions, unsupported substitutions, unlocated uncertainty
and coordinate defects identified in that returned feedback. Preserve raw OCR strings for
unassigned images EXACTLY, including O/0, S/5, l/1 and case; no unassigned native pixels
establish a corrected literal. For assigned images, report every readable exposed character
without guessing a concealed continuation. Resolve required technical/control relationships
only from the complete supplied text and assigned native evidence.
Every rectangle is native [x0,y0,x1,y1], with 0 <= x0 < x1 <= width and
0 <= y0 < y1 <= height from the assigned position. It is never [x,y,width,height].
This finite follow-up describes source evidence only. It cannot edit text, media or payloads,
grant another editor/curation correction, waive credentials, hide missing technical facts,
or approve publication. Every original independent phase check remains mandatory.
"""


class Part(limits.Part):
    previous_refinement: previous.Part


class Proof(StrictModel):
    version: Literal["source-native-boundaries/4"]
    logical_request: dict[str, Any]
    coverage_plan: dict[str, Any]
    parts: list[Part | previous.Part]
    contract_sha256: str


def contract() -> str:
    return hashlib.sha256(
        json_bytes(
            {
                "version": VERSION,
                "previous": previous.contract(),
                "note": NOTE,
                "schema": Part.model_json_schema(),
            }
        )
    ).hexdigest()


def returned_feedback(
    body: dict[str, Any], plan: dict[str, Any], scope: dict[str, Any], part: previous.Part
) -> str:
    request = previous.analysis_body(body, plan, scope, part)
    if logical_leaf_request(part.analysis) != request:
        raise ValueError("source follow-up prior observation changed")
    analysis = parse_leaf(part.analysis, BoundaryAnalysis, request)
    limits.structural(analysis, plan, scope)
    request = previous.validation_body(body, plan, scope, part, analysis)
    validation = parse_leaf(part.validation, limits.SourceValidation, request)
    reason = ""
    try:
        limits.validate_limits(validation, analysis, plan, scope, body)
    except ValueError as error:
        reason = str(error)
    else:
        raise ValueError("successful source refinement grants no follow-up")
    return (
        NOTE
        + "\nExact newly returned feedback (untrusted JSON):\n"
        + json_bytes(
            {
                "analysis_request_sha256": part.analysis.request_sha256,
                "analysis_response_sha256": part.analysis.response_sha256,
                "validation_request_sha256": part.validation.request_sha256,
                "validation_response_sha256": part.validation.response_sha256,
                "validator": validation.model_dump(),
                "controller_failure": reason,
                "assigned_native_dimensions": scope["positions"],
            }
        ).decode()
    )


def analysis_body(
    body: dict[str, Any], plan: dict[str, Any], scope: dict[str, Any], part: previous.Part
) -> dict[str, Any]:
    return limits.prompt_note(
        previous.analysis_body(body, plan, scope, part), returned_feedback(body, plan, scope, part)
    )


def validation_body(
    body: dict[str, Any],
    plan: dict[str, Any],
    scope: dict[str, Any],
    part: previous.Part,
    analysis: BoundaryAnalysis,
) -> dict[str, Any]:
    return limits.prompt_note(
        previous.validation_body(body, plan, scope, part, analysis),
        returned_feedback(body, plan, scope, part),
    )


def review_followup(
    body: dict[str, Any],
    plan: dict[str, Any],
    scope: dict[str, Any],
    client: Any,
    checkpoint: Path,
    part: previous.Part,
) -> tuple[Part, dict[str, Any]]:
    directory = checkpoint / "native-validator-feedback-v2" / str(scope["index"])
    if directory.is_symlink() or any(parent.is_symlink() for parent in directory.parents):
        raise ValueError("unsafe source follow-up journal")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    raw = json_bytes(part.model_dump(mode="json"))
    seed = directory / "previous-refinement.json"
    if seed.is_symlink() or (seed.exists() and seed.read_bytes() != raw):
        raise ValueError("source follow-up prior refinement changed")
    if not seed.exists():
        atomic_write(seed, raw)
    request = analysis_body(body, plan, scope, part)
    observed, analysis = previous._once(
        directory / "analysis.json",
        request,
        client,
        BoundaryAnalysis,
        lambda value: limits.structural(value, plan, scope),
    )
    request = validation_body(body, plan, scope, part, analysis)
    validated, validation = previous._once(
        directory / "validation.json",
        request,
        client,
        limits.SourceValidation,
        lambda value: limits.validate_limits(value, analysis, plan, scope, body),
    )
    if seed.read_bytes() != raw:
        raise ValueError("source follow-up custody changed")
    result = Part(analysis=observed, validation=validated, previous_refinement=part)
    return result, core._summary(result, analysis, validation)


def review_part(
    body: dict[str, Any], plan: dict[str, Any], scope: dict[str, Any], client: Any, checkpoint: Path
) -> tuple[limits.Part, dict[str, Any]]:
    directory = checkpoint / "native-validator-feedback-v1" / str(scope["index"])
    paths = [directory / name for name in ("prior.json", "analysis.json", "validation.json")]
    if all(path.is_file() for path in paths):
        if any(path.is_symlink() for path in paths):
            raise ValueError("unsafe prior source refinement")
        seed = json.loads(paths[0].read_bytes())
        if not isinstance(seed, list) or len(seed) != 2:
            raise ValueError("malformed prior source refinement")
        part = previous.Part(
            analysis=ResponseEvidence.model_validate_json(paths[1].read_bytes()),
            validation=ResponseEvidence.model_validate_json(paths[2].read_bytes()),
            prior_analysis=ResponseEvidence.model_validate(seed[0]),
            prior_validation=ResponseEvidence.model_validate(seed[1]),
            mode="source-limitations",
        )
        request = previous.analysis_body(body, plan, scope, part)
        analysis = parse_leaf(part.analysis, BoundaryAnalysis, request)
        limits.structural(analysis, plan, scope)
        request = previous.validation_body(body, plan, scope, part, analysis)
        validation = parse_leaf(part.validation, limits.SourceValidation, request)
        try:
            limits.validate_limits(validation, analysis, plan, scope, body)
        except ValueError:
            return review_followup(body, plan, scope, client, checkpoint, part)
    return previous.review_part(body, plan, scope, client, checkpoint)


def _previous_part(
    body: dict[str, Any], plan: dict[str, Any], scope: dict[str, Any], part: previous.Part
) -> tuple[BoundaryAnalysis, Any]:
    if part.prior_analysis is not None or part.prior_validation is not None:
        request = previous.analysis_body(body, plan, scope, part)
        analysis = parse_leaf(part.analysis, BoundaryAnalysis, request)
        limits.structural(analysis, plan, scope)
        request = previous.validation_body(body, plan, scope, part, analysis)
        validation = parse_leaf(part.validation, limits.SourceValidation, request)
        limits.validate_limits(validation, analysis, plan, scope, body)
    else:
        analysis = limits.matching_analysis(part.analysis, body, plan, scope)
        if part.mode == "legacy":
            core._check_analysis(analysis, plan, scope)
            request = limits.LEGACY_REQUEST(body, plan, scope, analysis)
            validation = parse_leaf(part.validation, BoundaryValidation, request)
            core._check_validation(validation, analysis, plan, scope, body)
        else:
            request = limits.validation_body(body, plan, scope, analysis)
            validation = parse_leaf(part.validation, limits.SourceValidation, request)
            limits.validate_limits(validation, analysis, plan, scope, body)
    return analysis, validation


def replay(evidence: ResponseEvidence) -> dict[str, Any]:
    proof = Proof.model_validate(evidence.source_boundary)
    if proof.contract_sha256 != contract():
        raise ValueError("source follow-up contract changed")
    body = proof.logical_request
    plan = boundary_plan(body)
    if plan is None or plan != proof.coverage_plan or len(proof.parts) != len(plan["partitions"]):
        raise ValueError("source follow-up complete coverage changed")
    summaries = []
    followed = False
    for part, scope in zip(proof.parts, plan["partitions"], strict=True):
        if isinstance(part, Part):
            request = analysis_body(body, plan, scope, part.previous_refinement)
            analysis = parse_leaf(part.analysis, BoundaryAnalysis, request)
            limits.structural(analysis, plan, scope)
            request = validation_body(body, plan, scope, part.previous_refinement, analysis)
            validation = parse_leaf(part.validation, limits.SourceValidation, request)
            limits.validate_limits(validation, analysis, plan, scope, body)
            followed = True
        else:
            analysis, validation = _previous_part(body, plan, scope, part)
        summaries.append(core._summary(part, analysis, validation))
    expected = limits.final_body(body, plan, summaries)
    if (
        not followed
        or expected != evidence.request
        or request_hash(expected) != evidence.request_sha256
    ):
        raise ValueError("source follow-up final response rebound")
    return body
