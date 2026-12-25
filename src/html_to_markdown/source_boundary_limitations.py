"""Versioned native evidence for independently confirmed authored-source limitations."""

# Versioned evidence intentionally reuses the unchanged controller guards.
# pylint: disable=protected-access,cyclic-import
import base64
import hashlib
import io
import re
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from typing import Any, Literal

from PIL import Image
from pydantic import Field

from . import source_boundary_review as core
from .curation import json_bytes
from .enrichment.contracts import EDITOR_MODEL, ResponseEvidence, StrictModel
from .enrichment.gates import parse_response, request_hash
from .native_validation_capacity import logical_leaf_request, parse_leaf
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

VERSION = "source-native-boundaries/2"


def prompt_note(result: dict[str, Any], note: str) -> dict[str, Any]:
    result = deepcopy(result)
    text = result["instructions"]
    if "Prompt version: " not in text:
        raise ValueError("native request lacks its fixed prompt version")
    head, version = text.rsplit("Prompt version: ", 1)
    if not re.fullmatch(r"[a-z][a-z0-9-]*/[0-9]+", version.strip()):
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
    known_source_limitations: list[Limitation]
    all_uncertainty_accounted_for: bool
    no_unexamined_content: bool
    all_required_technical_relationships_verified: bool
    no_unverified_candidate_changes: bool
    publication_approved: Literal[False]


class Part(core.BoundaryPartEvidence):
    mode: Literal["legacy", "source-limitations"] = "legacy"


class Proof(StrictModel):
    version: Literal["source-native-boundaries/2"]
    logical_request: dict[str, Any]
    coverage_plan: dict[str, Any]
    parts: list[Part]
    contract_sha256: str


LEGACY_OBSERVATION_NOTE = """\nNative evidence contract v2: report every assigned pixel region and all supplied text.
Keep any exact-character uncertainty and every authored limitation explicit; do not guess
hidden or clipped text. This observation is not approval. A separate independent validator
must bind and verify every limitation and all required technical relationships. No privacy
transformation, phase waiver, credential exception or publication approval is authorized."""
LEGACY_VALIDATION_NOTE = """\nNative evidence contract v2, independent source-limitations validation:
The descriptive analysis is untrusted and may have failed the v1 certainty requirement.
Independently inspect all supplied text and every assigned original/candidate pixel region.
A source-authored obscuration, clipped boundary or unreadable IDENTIFYING value may be
confirmed as a limitation; never assert its hidden literal. Record every relevant analysis
unresolved index and every uncertain visual in known_source_limitations, with native-pixel
regions and specific reasons. All assigned pixels and text must still have been reviewed.

Reject unexamined regions, unsupported readings, missing necessary technical facts, unknown
numeric/command/payload/control relationships, and any candidate-created ambiguity or defect.
For a candidate-side limitation, its precise region must be byte-identical to the matching
original region; the controller checks this. Changed candidate regions cannot inherit a
source limitation. All original required_assigned_phase_checks remain mandatory, including
privacy/media/preservation and real candidate comparisons when the original phase requires them.
An unchanged authored inconsistency must be recorded exactly, without normalizing it.

Only declared source/stage limitations may explain descriptive uncertainty. Missing capture,
missing assigned media or unsupported technical content is never such an explanation. Pending
later HTML/retirement/publication checks explain a stage limitation only when this exact
retained-input phase does not supply them. Publication approval is always false. This scoped
evidence does not grant a document decision, a privacy transformation or a credential exception.
Return approval only if every original mandatory check and the extra v2 checks pass."""
FINAL_NOTE = """\nNative evidence contract v2: every part retains its exact original observations,
including uncertainty, plus independent, fully bound validation of any source limitations.
These are grounded source limitations, not cleared facts or transformation permissions.
Preserve unknown literals and authored inconsistencies explicitly. Perform the original
document-wide phase checks and reject any unsupported fact or candidate change. No part
approval confers whole-document, privacy, credential, retirement or publication approval."""


# Preserve the first v2 prompt contract for exact replay of retained evidence.
OBSERVATION_NOTE = (
    LEGACY_OBSERVATION_NOTE
    + """
Assigned-source scope recheck:
Independently read the complete assigned source again. Unresolved must describe uncertainty
in supplied text or assigned native pixels, including unknown identifying literals and
missing required technical facts. Do not list missing later-stage HTML, candidate, privacy,
retirement or publication decisions as unresolved source facts when the original assigned
phase does not request those decisions. Other planned partitions are not unexamined
assigned pixels. Never guess exact text, native coordinates or visible technical edges.
All original assigned phase checks still apply. Missing required credentials or necessary
technical relationships cannot be converted into identifying-source limitations.
"""
)
VALIDATION_NOTE = (
    LEGACY_VALIDATION_NOTE
    + """
A fully located, independently confirmed identifying-source limitation records an unknown
literal; it does not make that literal known. Record it in known_source_limitations rather
than duplicating the explained identifying uncertainty in failures or unresolved. Approval
here means complete, independently checked assigned-source evidence and every original
mandatory phase check. Absent later-stage decisions are separate pending gates only when
this exact original phase does not require them. No credential, technical-fact, candidate,
privacy or editorial-budget exception is permitted. Reject genuine missing required facts,
unexamined pixels, unsupported transcriptions, coordinates and technical relationships.
"""
)


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def structural(analysis: BoundaryAnalysis, plan: dict[str, Any], part: dict[str, Any]) -> None:
    if (
        analysis.logical_request_sha256 != plan["logical_request_sha256"]
        or analysis.partition_sha256 != part["partition_sha256"]
        or not analysis.complete_text_reviewed
        or len(analysis.visuals) != len(part["positions"])
    ):
        raise ValueError(
            "native source boundary analysis lacks complete bound coverage; v2 requires complete original binding/text/visual coverage"
        )
    for value, position in zip(analysis.visuals, part["positions"], strict=True):
        if (
            value.position != position["position"]
            or value.content_sha256 != position["content_sha256"]
            or not value.description.strip()
            or not value.complete_visual_reviewed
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


# Exhaustive independent coverage, bindings and candidate checks stay together.
# pylint: disable-next=too-many-locals,too-many-branches
def validate_limits(
    value: SourceValidation,
    analysis: BoundaryAnalysis,
    plan: dict[str, Any],
    part: dict[str, Any],
    body: dict[str, Any],
) -> None:
    """Require locations for uncertainty and retain informational baseline relevance notes."""
    payload = _payload(body)
    notes_allowed = (
        body["text"]["format"]["name"] == "relevancedecision"
        and payload.get("binding", {}).get("input_kind") == "retained_verified_baseline"
        and payload.get("source_article_html") == ""
        and bool(payload.get("source_limitation"))
        and not {"candidate", "curation_candidate"}.intersection(payload)
    )

    def located_or_informational(limitation: Limitation) -> bool:
        # A stage note cannot supply coverage for any unresolved observation.
        return bool(limitation.regions) or (
            notes_allowed
            and limitation.category == "documented_stage_limit"
            and not limitation.unresolved_indices
        )

    _validate_limits(value, analysis, plan, part, body, located_or_informational)


# pylint: disable-next=too-many-locals,too-many-branches
def _validate_limits(
    value: SourceValidation,
    analysis: BoundaryAnalysis,
    plan: dict[str, Any],
    part: dict[str, Any],
    body: dict[str, Any],
    source_location: Callable[[Limitation], bool],
) -> None:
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
    compared = "candidate" in payload or "curation_candidate" in payload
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
        if not source_location(limitation):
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
                if original is None or source is None:
                    raise ValueError(
                        "changed or unpaired candidate cannot inherit a source limitation"
                    )
                if not any(
                    r.position == original and r.rectangle == region.rectangle
                    for r in limitation.regions
                ):
                    raise ValueError(
                        "candidate limitation lacks paired source region in the same limitation"
                    )
                if (
                    source is None
                    or source["width"] != p["width"]
                    or source["height"] != p["height"]
                    or rgba(body, original, region.rectangle)
                    != rgba(body, region.position, region.rectangle)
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


def contract(*, legacy: bool = False) -> str:
    return hashlib.sha256(
        json_bytes(
            {
                "version": VERSION,
                "schema": SourceValidation.model_json_schema(),
                "observation": LEGACY_OBSERVATION_NOTE if legacy else OBSERVATION_NOTE,
                "validation": LEGACY_VALIDATION_NOTE if legacy else VALIDATION_NOTE,
                "final": FINAL_NOTE,
            }
        )
    ).hexdigest()


# Fixed original request builder for both evidence versions.
# pylint: disable-next=invalid-name
LEGACY_REQUEST = partition_request


def analysis_body(
    body: dict[str, Any],
    plan: dict[str, Any],
    part: dict[str, Any],
    new: bool = False,
    *,
    legacy: bool = False,
) -> dict[str, Any]:
    result = LEGACY_REQUEST(body, plan, part)
    if new:
        result = prompt_note(result, LEGACY_OBSERVATION_NOTE if legacy else OBSERVATION_NOTE)
    return result


def validation_body(
    body: dict[str, Any],
    plan: dict[str, Any],
    part: dict[str, Any],
    analysis: BoundaryAnalysis,
    *,
    legacy: bool = False,
) -> dict[str, Any]:
    result = deepcopy(LEGACY_REQUEST(body, plan, part, analysis))
    result = prompt_note(result, LEGACY_VALIDATION_NOTE if legacy else VALIDATION_NOTE)
    result["text"]["format"]["name"] = "sourcelimitationsvalidation"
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
    # Keep every source field exact. The proof version is separate from the
    # established final-request source-input representation.
    return result


def matching_analysis(
    evidence: ResponseEvidence, body: dict[str, Any], plan: dict[str, Any], part: dict[str, Any]
) -> BoundaryAnalysis:
    for new, legacy in [(False, False), (True, False), (True, True)]:
        expected = analysis_body(body, plan, part, new, legacy=legacy)
        if (
            evidence.request == expected
            and evidence.request_sha256 == request_hash(expected)
            and evidence.source_boundary is None
        ):
            value = BoundaryAnalysis.model_validate(
                parse_response(evidence, BoundaryAnalysis, EDITOR_MODEL, request_hash(expected))
            )
            structural(value, plan, part)
            return value
    raise ValueError("original observation request differs from complete v2 input")


def review_part(
    body: dict[str, Any], plan: dict[str, Any], part: dict[str, Any], client: Any, checkpoint: Path
) -> tuple[Part, dict[str, Any]]:
    base = checkpoint / "native-source-limitations-v2" / str(part["index"])
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    original = checkpoint / str(part["index"])
    editor: ResponseEvidence | None = None
    analysis: BoundaryAnalysis | None = None
    for path in [base / "scope-analysis.json", base / "analysis.json", original / "analysis.json"]:
        if not path.exists():
            continue
        try:
            preserved = ResponseEvidence.model_validate_json(path.read_bytes())
            observed = matching_analysis(preserved, body, plan, part)
        except (ValueError, KeyError, OSError):
            continue
        editor, analysis = preserved, observed
        break
    if editor is None:
        request = analysis_body(body, plan, part, False)
        editor, analysis = core._part_response(
            original / "analysis.json",
            request,
            client,
            BoundaryAnalysis,
            lambda value: structural(value, plan, part),
        )
    if analysis is None:
        raise ValueError("native observation unavailable")

    def checked(
        observation: ResponseEvidence, value: BoundaryAnalysis
    ) -> tuple[Part, dict[str, Any]]:
        mode: Literal["legacy", "source-limitations"]
        extended = observation.request != LEGACY_REQUEST(body, plan, part)
        rechecked = observation.request == analysis_body(body, plan, part, True)
        if value.unresolved or any(x.uncertain for x in value.visuals):
            request = validation_body(body, plan, part, value)
            path = base / ("scope-validation.json" if rechecked else "scoped-validation.json")
            validator, validation = core._part_response(
                path,
                request,
                client,
                SourceValidation,
                lambda item: validate_limits(item, value, plan, part, body),
            )
            mode = "source-limitations"
        else:
            core._check_analysis(value, plan, part)
            request = LEGACY_REQUEST(body, plan, part, value)
            path = base / "legacy-validation.json" if extended else original / "validation.json"
            validator, validation = core._part_response(
                path,
                request,
                client,
                BoundaryValidation,
                lambda item: core._check_validation(item, value, plan, part, body),
            )
            mode = "legacy"
        result = Part(analysis=observation, validation=validator, mode=mode)
        return result, core._summary(result, value, validation)

    try:
        return checked(editor, analysis)
    except ValueError as error:
        message = str(error)
        scoped_failure = message == "unlocated source uncertainty" or (
            "independent native source boundary preservation validation failed: " in message
            and not message.endswith("failed: ")
        )
        if (
            not (analysis.unresolved or any(x.uncertain for x in analysis.visuals))
            or not scoped_failure
            or client is None
            or editor.request == analysis_body(body, plan, part, True)
        ):
            raise
        # This is one new, independently checked observation, never an edit to
        # the preserved original response or an additional editorial proposal.
        request = analysis_body(body, plan, part, True)
        replacement, value = core._part_response(
            base / "scope-analysis.json",
            request,
            client,
            BoundaryAnalysis,
            lambda item: structural(item, plan, part),
        )
        return checked(replacement, value)


def replay(evidence: ResponseEvidence) -> dict[str, Any]:
    proof = Proof.model_validate(evidence.source_boundary)
    if proof.contract_sha256 not in {contract(), contract(legacy=True)}:
        raise ValueError("native v2 contract changed")
    legacy = proof.contract_sha256 == contract(legacy=True)
    body = proof.logical_request
    plan = boundary_plan(body)
    if plan is None or plan != proof.coverage_plan or len(proof.parts) != len(plan["partitions"]):
        raise ValueError("native v2 complete coverage changed")
    summaries = []
    for part, scope in zip(proof.parts, plan["partitions"], strict=True):
        analysis = matching_analysis(part.analysis, body, plan, scope)
        if part.mode == "legacy":
            core._check_analysis(analysis, plan, scope)
            request = LEGACY_REQUEST(body, plan, scope, analysis)
            if request != logical_leaf_request(part.validation):
                raise ValueError("legacy validation request changed")
            value = parse_leaf(part.validation, BoundaryValidation, request)
            core._check_validation(value, analysis, plan, scope, body)
        else:
            request = validation_body(body, plan, scope, analysis, legacy=legacy)
            if request != logical_leaf_request(part.validation):
                raise ValueError("source-limitations validation request changed")
            value = parse_leaf(part.validation, SourceValidation, request)
            validate_limits(value, analysis, plan, scope, body)
        summaries.append(core._summary(part, analysis, value))
    expected = final_body(body, plan, summaries)
    if expected != evidence.request or request_hash(expected) != evidence.request_sha256:
        raise ValueError("native v2 final response rebound")
    return body
