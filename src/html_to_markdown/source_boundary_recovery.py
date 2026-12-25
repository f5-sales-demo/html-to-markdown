"""Review one failed archived partition with newly located, exact source pixels."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal

from jsonschema import Draft202012Validator
from pydantic import Field

# pylint: disable=protected-access,cyclic-import
from . import source_boundary_followup as prior
from . import source_boundary_limitations as limits
from . import source_boundary_refinement as refinement
from . import source_boundary_review as core
from .curation import json_bytes
from .enrichment.contracts import ResponseEvidence, StrictModel
from .enrichment.gates import request_hash
from .native_validation_capacity import parse_leaf
from .private_storage import atomic_write
from .source_boundary_requests import BoundaryAnalysis, boundary_plan
from .source_native_region_feedback import image

VERSION: Literal["source-native-boundaries/11"] = "source-native-boundaries/11"
INPUT = "native-region-recovery-input.json"
NOTE = """\nExact source-region recovery:
The failed validator and the supplied region locations are evidence to check, not a
decision. Review all assigned original pixels and complete supplied text again.
The new regions locate readable evidence for the failure. Preserve original spelling,
text, and uncertainty. Never infer the meaning of unassigned OCR or normalize it.
Facts independently established in another partition remain in that partition and
will be considered during the whole review. Preserve all existing phase checks;
no edit, correction permission, privacy waiver, or publication approval is granted.
"""


class Region(StrictModel):
    position: str
    rectangle: list[int] = Field(min_length=4, max_length=4)
    pixels_sha256: str


class Recovery(StrictModel):
    logical_request_sha256: str
    partition_sha256: str
    archive_sha256: str
    regions: list[Region] = Field(min_length=1)


class Proof(StrictModel):
    version: Literal["source-native-boundaries/11"]
    logical_request: dict[str, Any]
    coverage_plan: dict[str, Any]
    archived: list[prior.Part]
    recovery: Recovery
    replacement: core.BoundaryPartEvidence
    contract_sha256: str


def contract() -> str:
    return sha256(
        json_bytes([VERSION, prior.contract(), NOTE, Recovery.model_json_schema()])
    ).hexdigest()


def _read(path: Path) -> bytes:
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise ValueError("unsafe archived source recovery path")
    return path.read_bytes()


def _archive(checkpoint: Path, plan: dict[str, Any]) -> list[prior.Part]:
    root = checkpoint / "native-validator-feedback-v2"
    parts = []
    for scope in plan["partitions"]:
        leaf = root / str(scope["index"])
        parts.append(
            prior.Part(
                analysis=ResponseEvidence.model_validate_json(_read(leaf / "analysis.json")),
                validation=ResponseEvidence.model_validate_json(_read(leaf / "validation.json")),
                previous_refinement=refinement.Part.model_validate_json(
                    _read(leaf / "previous-refinement.json")
                ),
            )
        )
    return parts


def _archive_pin(parts: list[prior.Part]) -> str:
    return sha256(json_bytes([part.model_dump(mode="json") for part in parts])).hexdigest()


def _pixels(
    body: dict[str, Any], scope: dict[str, Any], position: str, rectangle: Sequence[int]
) -> str:
    if position not in {row["position"] for row in scope["positions"]}:
        raise ValueError("new source region belongs to a different partition")
    frame = image(body, position)
    left, top, right, bottom = rectangle
    if not (0 <= left < right <= frame.width and 0 <= top < bottom <= frame.height):
        raise ValueError("new source region exceeds the original pixel bounds")
    if (left, top, right, bottom) == (0, 0, frame.width, frame.height):
        raise ValueError("source recovery requires a located region, not a full frame")
    return sha256(frame.crop((left, top, right, bottom)).tobytes()).hexdigest()


def _prior_values(
    body: dict[str, Any], plan: dict[str, Any], scope: dict[str, Any], part: prior.Part
) -> tuple[BoundaryAnalysis, limits.SourceValidation]:
    request = prior.analysis_body(body, plan, scope, part.previous_refinement)
    analysis = parse_leaf(part.analysis, BoundaryAnalysis, request)
    limits.structural(analysis, plan, scope)
    request = prior.validation_body(body, plan, scope, part.previous_refinement, analysis)
    validation = parse_leaf(part.validation, limits.SourceValidation, request)
    return analysis, validation


@dataclass
class ArchivedReview:
    index: int
    scope: dict[str, Any]
    summaries: list[dict[str, Any]]
    failure: dict[str, Any]


def _check_archive(
    body: dict[str, Any], plan: dict[str, Any], parts: list[prior.Part], recovery: Recovery
) -> ArchivedReview:
    if (
        len(parts) != len(plan["partitions"])
        or recovery.logical_request_sha256 != plan["logical_request_sha256"]
        or recovery.archive_sha256 != _archive_pin(parts)
    ):
        raise ValueError("source recovery archive or full input changed")
    indices = [
        i
        for i, scope in enumerate(plan["partitions"])
        if scope["partition_sha256"] == recovery.partition_sha256
    ]
    if len(indices) != 1:
        raise ValueError("source recovery partition changed")
    selected = indices[0]
    scope = plan["partitions"][selected]
    if len({(r.position, tuple(r.rectangle)) for r in recovery.regions}) != len(recovery.regions):
        raise ValueError("source recovery contains duplicate regions")
    for region in recovery.regions:
        if _pixels(body, scope, region.position, region.rectangle) != region.pixels_sha256:
            raise ValueError("new source region pixels changed")
    summaries = []
    failure = None
    for index, (partition, part) in enumerate(zip(plan["partitions"], parts, strict=True)):
        analysis, validation = _prior_values(body, plan, partition, part)
        try:
            limits.validate_limits(validation, analysis, plan, partition, body)
        except ValueError as error:
            if index != selected:
                raise ValueError("source recovery requires passing archived siblings") from error
            old_regions = {
                (region.position, tuple(region.rectangle))
                for limitation in validation.known_source_limitations
                for region in limitation.regions
            }
            if any(
                (item.position, tuple(item.rectangle)) in old_regions for item in recovery.regions
            ):
                raise ValueError("source recovery contains an unchanged failed region") from error
            failure = {"reason": str(error), "validator": validation.model_dump(mode="json")}
        summaries.append(core._summary(part, analysis, validation))
    if failure is None:
        raise ValueError("source recovery requires a failed archived partition")
    return ArchivedReview(selected, scope, summaries, failure)


def prepare_region_recovery(
    body: dict[str, Any],
    checkpoint: Path,
    index: int,
    locations: Sequence[tuple[str, tuple[int, int, int, int]]],
) -> Path:
    """Prepare one immutable local selector from checked original pixel locations."""
    plan = boundary_plan(body)
    if plan is None or not 0 <= index < len(plan["partitions"]):
        raise ValueError("source recovery requires an exact native coverage plan")
    scope = plan["partitions"][index]
    parts = _archive(checkpoint, plan)
    recovery = Recovery(
        logical_request_sha256=request_hash(body),
        partition_sha256=scope["partition_sha256"],
        archive_sha256=_archive_pin(parts),
        regions=[
            Region(position=pos, rectangle=list(box), pixels_sha256=_pixels(body, scope, pos, box))
            for pos, box in locations
        ],
    )
    _check_archive(body, plan, parts, recovery)
    path = checkpoint / INPUT
    data = json_bytes(recovery.model_dump(mode="json"))
    if path.exists() or path.is_symlink():
        if _read(path) != data:
            raise ValueError("prepared source recovery changed")
    else:
        atomic_write(path, data)
    return path


def _request(
    body: dict[str, Any],
    plan: dict[str, Any],
    archived: ArchivedReview,
    recovery: Recovery,
    analysis: BoundaryAnalysis | None = None,
) -> dict[str, Any]:
    request = (
        limits.analysis_body(body, plan, archived.scope, True)
        if analysis is None
        else limits.validation_body(body, plan, archived.scope, analysis)
    )
    note = {"binding": recovery.model_dump(mode="json"), "returned_failure": archived.failure}
    request = limits.prompt_note(request, NOTE + json_bytes(note).decode() + "\n")
    request.setdefault("metadata", {})["native_region_recovery"] = "1"
    return request


def _final_request(
    body: dict[str, Any],
    plan: dict[str, Any],
    archived: ArchivedReview,
    part: core.BoundaryPartEvidence,
    analysis: BoundaryAnalysis,
    validation: limits.SourceValidation,
) -> dict[str, Any]:
    archived.summaries[archived.index] = core._summary(part, analysis, validation)
    return limits.final_body(body, plan, archived.summaries)


def review(
    body: dict[str, Any], plan: dict[str, Any], client: Any, checkpoint: Path
) -> ResponseEvidence:
    """Use only the prepared recovery and retain both old and new evidence."""
    recovery = Recovery.model_validate_json(_read(checkpoint / INPUT))
    archived = _archive(checkpoint, plan)
    previous = _check_archive(body, plan, archived, recovery)
    directory = checkpoint / "native-region-recovery"
    observed, analysis = refinement._once(
        directory / "analysis.json",
        _request(body, plan, previous, recovery),
        client,
        BoundaryAnalysis,
        lambda value: limits.structural(value, plan, previous.scope),
    )
    checked, validation = refinement._once(
        directory / "validation.json",
        _request(body, plan, previous, recovery, analysis),
        client,
        limits.SourceValidation,
        lambda value: limits.validate_limits(value, analysis, plan, previous.scope, body),
    )
    part = core.BoundaryPartEvidence(analysis=observed, validation=checked)
    expected = _final_request(body, plan, previous, part, analysis, validation)
    final, _ = refinement._once(
        directory / "final.json",
        expected,
        client,
        core._RawDecision,
        lambda value: Draft202012Validator(expected["text"]["format"]["schema"]).validate(
            value.model_dump()
        ),
    )
    if _archive_pin(_archive(checkpoint, plan)) != recovery.archive_sha256:
        raise ValueError("archived source recovery evidence changed during review")
    proof = Proof(
        version=VERSION,
        logical_request=body,
        coverage_plan=plan,
        archived=archived,
        recovery=recovery,
        replacement=part,
        contract_sha256=contract(),
    )
    return final.model_copy(update={"source_boundary": proof.model_dump(mode="json")})


def replay(evidence: ResponseEvidence) -> dict[str, Any]:
    proof = Proof.model_validate(evidence.source_boundary)
    body = proof.logical_request
    plan = boundary_plan(body)
    if proof.contract_sha256 != contract() or plan is None or plan != proof.coverage_plan:
        raise ValueError("source recovery contract or coverage changed")
    previous = _check_archive(body, plan, proof.archived, proof.recovery)
    part = proof.replacement
    request = _request(body, plan, previous, proof.recovery)
    analysis = parse_leaf(part.analysis, BoundaryAnalysis, request)
    limits.structural(analysis, plan, previous.scope)
    request = _request(body, plan, previous, proof.recovery, analysis)
    validation = parse_leaf(part.validation, limits.SourceValidation, request)
    limits.validate_limits(validation, analysis, plan, previous.scope, body)
    expected = _final_request(body, plan, previous, part, analysis, validation)
    if evidence.request != expected or evidence.request_sha256 != request_hash(expected):
        raise ValueError("source recovery final response changed")
    return body
