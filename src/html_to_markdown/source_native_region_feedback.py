"""Exact native region feedback replay with preserved original pixel and source guards."""

from __future__ import annotations

import base64
import hashlib
import io
from collections.abc import Iterable

# pylint: disable=protected-access,cyclic-import
from typing import Any, Literal, cast

from PIL import Image, ImageChops

from . import source_boundary_review as core
from . import source_native_scoped as previous
from .curation import json_bytes
from .enrichment.contracts import ResponseEvidence, StrictModel
from .enrichment.gates import request_hash
from .source_boundary_requests import BoundaryAnalysis, _groups, boundary_plan

VERSION = "source-native-boundaries/8"

NOTE = """\nExact returned-validator native-region follow-up:
The prior independent validator incorrectly claimed that a broad candidate diagram region
was unchanged. The controller found actual changed pixels inside that rectangle. Its prior
observations and claims remain untrusted. Inspect every assigned original/candidate pixel,
all complete supplied text, and every original mandatory phase check again. Independently
locate the specific unchanged graphical relationships supporting an authored inconsistency.
Every candidate-side limitation rectangle MUST be byte-identical to its paired source
rectangle. Exclude all changed pixels, including authorized URL replacement pixels; a
correct authorized change is still a change. The deterministic excluded bounding box and
unchanged remainder rectangles describe pixel equality only, not semantic evidence. Choose
regions only if their actual visible relationships support the stated limitation. Do not
declare a visual inconsistency to be text-only to avoid this check. Missing support or a
candidate-created inconsistency must fail. Preserve every original uncertainty and necessary
technical fact. No edit, correction allowance, redaction expansion, privacy permission,
credential exception, original document decision, or publication approval is granted.
"""


class Part(previous.Part):
    prior_validation: ResponseEvidence | None = None


class Proof(StrictModel):
    version: Literal["source-native-boundaries/8"]
    logical_request: dict[str, Any]
    coverage_plan: dict[str, Any]
    parts: list[Part]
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


def image(body: dict[str, Any], position: str) -> Image.Image:
    item, content = map(int, position.split(":"))
    raw = body["input"][item]["content"][content]["image_url"].split(",", 1)[1]
    with Image.open(io.BytesIO(base64.b64decode(raw, validate=True))) as opened:
        return opened.convert("RGBA")


# pylint: disable-next=too-many-locals
def returned_feedback(
    body: dict[str, Any],
    plan: dict[str, Any],
    scope: dict[str, Any],
    analysis: BoundaryAnalysis,
    prior: ResponseEvidence,
) -> dict[str, Any]:
    request = previous.validation_body(body, plan, scope, analysis)
    if core.source_logical_request(prior) != request:
        raise ValueError("native region follow-up prior validator request changed")
    value = core.parse_source_response(prior, previous.SourceValidation, request["model"], request)
    failure = ""
    try:
        previous.validate_limits(value, analysis, plan, scope, body)
    except ValueError as error:
        failure = str(error)
    else:
        raise ValueError("successful native source validation grants no follow-up")
    if failure != "changed or unpaired candidate cannot inherit a source limitation":
        raise ValueError("native region follow-up requires the exact changed-region rejection")
    groups = _groups(body, plan["positions"])
    pairs = {g[i]["position"]: g[0]["position"] for g in groups for i in range(1, len(g))}
    changed = []
    for limitation in value.known_source_limitations:
        for region in limitation.regions:
            if region.position not in pairs:
                continue
            paired = pairs[region.position]
            original, candidate = image(body, paired), image(body, region.position)
            if original.size != candidate.size:
                raise ValueError("native region follow-up cannot repair unpaired geometry")
            before, after = (
                original.crop(tuple(region.rectangle)),
                candidate.crop(tuple(region.rectangle)),
            )
            diff = ImageChops.difference(before, after)
            boxes = [box for channel in diff.split() if (box := channel.getbbox()) is not None]
            if not boxes:
                continue
            left, top = region.rectangle[:2]
            bbox = [
                left + min(b[0] for b in boxes),
                top + min(b[1] for b in boxes),
                left + max(b[2] for b in boxes),
                top + max(b[3] for b in boxes),
            ]
            x0, y0, x1, y1 = region.rectangle
            a, b, c, d = bbox
            rectangles = [[x0, y0, x1, b], [x0, d, x1, y1], [x0, b, a, d], [c, b, x1, d]]
            remainder = [r for r in rectangles if r[0] < r[2] and r[1] < r[3]]
            for rectangle in remainder:
                if (
                    original.crop(tuple(rectangle)).tobytes()
                    != candidate.crop(tuple(rectangle)).tobytes()
                ):
                    raise ValueError("native unchanged remainder calculation failed")
            changed.append(
                {
                    "category": limitation.category,
                    "position": region.position,
                    "paired_original": paired,
                    "rejected_rectangle": region.rectangle,
                    "changed_pixel_count": sum(
                        pixel != (0, 0, 0, 0)
                        for pixel in cast(Iterable[tuple[int, int, int, int]], diff.getdata())
                    ),
                    "excluded_changed_bbox": bbox,
                    "byte_identical_remainder_rectangles": remainder,
                    "original_region_sha256": hashlib.sha256(before.tobytes()).hexdigest(),
                    "candidate_region_sha256": hashlib.sha256(after.tobytes()).hexdigest(),
                }
            )
    if not changed:
        raise ValueError("native region follow-up lacks independently measured changed pixels")
    return {
        "analysis_sha256": hashlib.sha256(json_bytes(analysis.model_dump())).hexdigest(),
        "prior_request_sha256": prior.request_sha256,
        "prior_response_sha256": prior.response_sha256,
        "prior_validator": value.model_dump(),
        "controller_failure": failure,
        "logical_request_sha256": plan["logical_request_sha256"],
        "partition_sha256": scope["partition_sha256"],
        "changed_regions": changed,
    }


def validation_body(
    body: dict[str, Any],
    plan: dict[str, Any],
    scope: dict[str, Any],
    analysis: BoundaryAnalysis,
    prior: ResponseEvidence,
) -> dict[str, Any]:
    result = previous.validation_body(body, plan, scope, analysis)
    feedback = returned_feedback(body, plan, scope, analysis, prior)
    result = previous.prompt_note(
        result,
        NOTE
        + "\nExact untrusted returned feedback and pixel audit:\n"
        + json_bytes(feedback).decode(),
    )
    result.setdefault("metadata", {})["native_region_feedback"] = "1"
    return result


def replay(evidence: ResponseEvidence) -> dict[str, Any]:
    proof = Proof.model_validate(evidence.source_boundary)
    if proof.contract_sha256 != contract():
        raise ValueError("native region feedback contract changed")
    body = proof.logical_request
    plan = boundary_plan(body)
    if plan is None or plan != proof.coverage_plan or len(proof.parts) != len(plan["partitions"]):
        raise ValueError("native region feedback original complete coverage changed")
    summaries, followed = [], False
    for part, scope in zip(proof.parts, plan["partitions"], strict=True):
        analysis = previous.matching_analysis(part.analysis, body, plan, scope)
        request = previous.validation_body(body, plan, scope, analysis)
        if part.prior_validation is not None:
            request = validation_body(body, plan, scope, analysis, part.prior_validation)
            followed = True
        if core.source_logical_request(part.validation) != request:
            raise ValueError("native region feedback validation request changed")
        value = core.parse_source_response(
            part.validation, previous.SourceValidation, request["model"], request
        )
        previous.validate_limits(value, analysis, plan, scope, body)
        summaries.append(core._summary(part, analysis, value))
    expected = previous.final_body(body, plan, summaries)
    if (
        not followed
        or expected != evidence.request
        or request_hash(expected) != evidence.request_sha256
    ):
        raise ValueError("native region feedback final response changed or lacks follow-up")
    return body
