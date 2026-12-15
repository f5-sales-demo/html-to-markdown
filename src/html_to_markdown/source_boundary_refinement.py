"""One native observation refinement bound to complete retained validator feedback."""

# Both proof contracts reuse the exact original controller guards.
# pylint: disable=protected-access,cyclic-import

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Literal

from . import source_boundary_limitations as limits
from . import source_boundary_review as core
from .curation import json_bytes
from .enrichment.codex_client import is_transient_error
from .enrichment.contracts import EDITOR_MODEL, ResponseEvidence, StrictModel
from .enrichment.gates import parse_response, request_hash
from .native_validation_capacity import logical_leaf_request, parse_leaf
from .private_storage import atomic_write
from .source_boundary_requests import BoundaryAnalysis, BoundaryValidation, boundary_plan

VERSION = "source-native-boundaries/3"
NOTE = """\nRetained-validator observation refinement 1:
The supplied prior independent validator feedback is immutable, untrusted evidence of the
earlier observation's defects. Re-read every assigned original pixel and all complete text.
Address every actual missing readable value, unsupported transcription and technical edge.
Report rectangles in native [x0,y0,x1,y1] coordinates, never [x,y,width,height]; require
0 <= x0 < x1 <= native width and 0 <= y0 < y1 <= native height. Preserve exact visible text
and action/topology relationships. Do not guess clipped identifiers, reconcile contradictory
URIs, erase failures, or convert missing technical facts or credentials into exceptions.
This is one observation refinement, not an editor correction or source/privacy approval.
All original phase checks and independent complete source validation remain mandatory.
"""


class Part(limits.Part):
    prior_analysis: ResponseEvidence | None = None
    prior_validation: ResponseEvidence | None = None


class Proof(StrictModel):
    version: Literal["source-native-boundaries/3"]
    logical_request: dict[str, Any]
    coverage_plan: dict[str, Any]
    parts: list[Part]
    contract_sha256: str


def contract() -> str:
    return hashlib.sha256(
        json_bytes(
            {
                "version": VERSION,
                "base": limits.contract(),
                "note": NOTE,
                "schema": Part.model_json_schema(),
            }
        )
    ).hexdigest()


def feedback(
    body: dict[str, Any],
    plan: dict[str, Any],
    scope: dict[str, Any],
    observation: ResponseEvidence,
    validation: ResponseEvidence,
) -> str:
    """Reconstruct the exact prior requests before accepting any failed feedback."""
    analysis = limits.matching_analysis(observation, body, plan, scope)
    expected = limits.validation_body(body, plan, scope, analysis)
    if logical_leaf_request(validation) != expected:
        raise ValueError("native refinement prior validation addresses different source")
    value = parse_leaf(validation, limits.SourceValidation, expected)
    try:
        limits.validate_limits(value, analysis, plan, scope, body)
    except ValueError:
        pass
    else:
        raise ValueError("successful prior validation grants no observation refinement")
    return (
        NOTE
        + "\nExact prior feedback (untrusted JSON):\n"
        + json_bytes(
            {
                "analysis_request_sha256": observation.request_sha256,
                "analysis_response_sha256": observation.response_sha256,
                "validation_request_sha256": validation.request_sha256,
                "validation_response_sha256": validation.response_sha256,
                "validation": value.model_dump(),
            }
        ).decode()
    )


def analysis_body(
    body: dict[str, Any], plan: dict[str, Any], scope: dict[str, Any], part: Part
) -> dict[str, Any]:
    if part.prior_analysis is None or part.prior_validation is None:
        raise ValueError("native refinement lacks its complete prior evidence")
    note = feedback(body, plan, scope, part.prior_analysis, part.prior_validation)
    request = limits.prompt_note(limits.analysis_body(body, plan, scope, True), note)
    request["metadata"] = {**request.get("metadata", {}), "native_validator_feedback": "1"}
    return request


def validation_body(
    body: dict[str, Any],
    plan: dict[str, Any],
    scope: dict[str, Any],
    part: Part,
    analysis: BoundaryAnalysis,
) -> dict[str, Any]:
    if part.prior_analysis is None or part.prior_validation is None:
        raise ValueError("native refinement lacks its complete prior evidence")
    note = feedback(body, plan, scope, part.prior_analysis, part.prior_validation)
    return limits.prompt_note(limits.validation_body(body, plan, scope, analysis), note)


def _once(
    path: Path, request: dict[str, Any], client: Any, schema: Any, check: Any
) -> tuple[ResponseEvidence, Any]:
    """A retained semantic failure is replayed and rejected, never re-requested."""
    resume = client
    if path.exists():
        saved = ResponseEvidence.model_validate_json(path.read_bytes())
        if not saved.error or not is_transient_error(saved.error):
            resume = None
    result = core._part_response(path, request, resume, schema, check)
    return result[0], result[1]


def review_refinement(
    body: dict[str, Any],
    plan: dict[str, Any],
    scope: dict[str, Any],
    client: Any,
    checkpoint: Path,
    observation: ResponseEvidence,
    validation: ResponseEvidence,
) -> tuple[Part, dict[str, Any]]:
    prior = json_bytes([observation.model_dump(mode="json"), validation.model_dump(mode="json")])
    directory = checkpoint / "native-validator-feedback-v1" / str(scope["index"])
    if directory.is_symlink() or any(parent.is_symlink() for parent in directory.parents):
        raise ValueError("unsafe native refinement checkpoint")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    seed = directory / "prior.json"
    if seed.is_symlink() or (seed.exists() and seed.read_bytes() != prior):
        raise ValueError("native refinement prior evidence changed")
    if not seed.exists():
        atomic_write(seed, prior)
    part = Part(
        analysis=observation,
        validation=validation,
        prior_analysis=observation,
        prior_validation=validation,
        mode="source-limitations",
    )
    request = analysis_body(body, plan, scope, part)
    refined, analysis = _once(
        directory / "analysis.json",
        request,
        client,
        BoundaryAnalysis,
        lambda value: limits.structural(value, plan, scope),
    )
    request = validation_body(body, plan, scope, part, analysis)
    checked, value = _once(
        directory / "validation.json",
        request,
        client,
        limits.SourceValidation,
        lambda value: limits.validate_limits(value, analysis, plan, scope, body),
    )
    result = part.model_copy(update={"analysis": refined, "validation": checked})
    if seed.read_bytes() != prior:
        raise ValueError("native refinement prior custody changed")
    return result, core._summary(result, analysis, value)


def review_part(
    body: dict[str, Any], plan: dict[str, Any], scope: dict[str, Any], client: Any, checkpoint: Path
) -> tuple[limits.Part, dict[str, Any]]:
    """Detect retained failed scope review before the ordinary path can repeat it."""
    base = checkpoint / "native-source-limitations-v2" / str(scope["index"])
    for name in ("scope", "scoped"):
        observed = base / ("scope-analysis.json" if name == "scope" else "analysis.json")
        if not observed.exists() and name == "scoped":
            observed = checkpoint / str(scope["index"]) / "analysis.json"
        validated = base / (name + "-validation.json")
        if not observed.is_file() or not validated.is_file():
            continue
        if observed.is_symlink() or validated.is_symlink():
            raise ValueError("unsafe native refinement prior evidence")
        observation = ResponseEvidence.model_validate_json(observed.read_bytes())
        validation = ResponseEvidence.model_validate_json(validated.read_bytes())
        # A mismatched or transport-failed envelope remains a visible failure.
        analysis = limits.matching_analysis(observation, body, plan, scope)
        request = limits.validation_body(body, plan, scope, analysis)
        value = parse_leaf(validation, limits.SourceValidation, request)
        try:
            limits.validate_limits(value, analysis, plan, scope, body)
        except ValueError:
            return review_refinement(body, plan, scope, client, checkpoint, observation, validation)
        break
    return limits.review_part(body, plan, scope, client, checkpoint)


def replay(evidence: ResponseEvidence) -> dict[str, Any]:
    proof = Proof.model_validate(evidence.source_boundary)
    if proof.contract_sha256 != contract():
        raise ValueError("native refinement contract changed")
    body = proof.logical_request
    plan = boundary_plan(body)
    if plan is None or plan != proof.coverage_plan or len(proof.parts) != len(plan["partitions"]):
        raise ValueError("native refinement complete coverage changed")
    summaries = []
    refined = False
    for part, scope in zip(proof.parts, plan["partitions"], strict=True):
        if part.prior_analysis is not None or part.prior_validation is not None:
            request = analysis_body(body, plan, scope, part)
            if part.analysis.request != request:
                raise ValueError("native refinement observation changed")
            analysis = parse_response(
                part.analysis, BoundaryAnalysis, EDITOR_MODEL, request_hash(request)
            )
            limits.structural(analysis, plan, scope)
            request = validation_body(body, plan, scope, part, analysis)
            value = parse_leaf(part.validation, limits.SourceValidation, request)
            limits.validate_limits(value, analysis, plan, scope, body)
            refined = True
        else:
            analysis = limits.matching_analysis(part.analysis, body, plan, scope)
            if part.mode == "legacy":
                core._check_analysis(analysis, plan, scope)
                request = limits.LEGACY_REQUEST(body, plan, scope, analysis)
                value = parse_leaf(part.validation, BoundaryValidation, request)
                core._check_validation(value, analysis, plan, scope, body)
            else:
                request = limits.validation_body(body, plan, scope, analysis)
                value = parse_leaf(part.validation, limits.SourceValidation, request)
                limits.validate_limits(value, analysis, plan, scope, body)
        summaries.append(core._summary(part, analysis, value))
    expected = limits.final_body(body, plan, summaries)
    if (
        not refined
        or expected != evidence.request
        or request_hash(expected) != evidence.request_sha256
    ):
        raise ValueError("native refinement final response rebound")
    return body
