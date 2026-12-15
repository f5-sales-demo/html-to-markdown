"""Exact complete-source shared input projection and independent replay."""

from __future__ import annotations

# The source controller invokes this codec lazily during versioned replay.
# pylint: disable=cyclic-import
from copy import deepcopy
from typing import Any

from . import source_boundary_review as core
from .curation_input_capacity import native_characters
from .enrichment.contracts import ResponseEvidence
from .enrichment.gates import request_hash
from .source_input_pool import INSTRUCTIONS, canonical, restore
from .source_serialized_lines import pack
from .source_text_requests import payload

VERSION = "source-shared-input/2"


def project(body: dict[str, Any]) -> dict[str, Any] | None:
    if native_characters(body, allow_image_boundaries=True) <= 1048576:
        return None
    original = payload(body)
    if original.get("version") == "complete-source-input/1":
        return None
    encoded = pack(original)
    if canonical(restore(encoded)) != canonical(original):
        raise ValueError("source shared lines changed original complete input")
    result = deepcopy(body)
    result["input"][0]["content"][0]["text"] = canonical(encoded).decode()
    head, marker, footer = result["instructions"].rpartition("\nPrompt version: ")
    if not marker:
        raise ValueError("shared source lines lack original guarded prompt version")
    result["instructions"] = head + "\n" + INSTRUCTIONS + marker + footer
    result.setdefault("metadata", {})["source_shared_input"] = VERSION
    result["metadata"]["logical_shared_request_sha256"] = request_hash(body)
    if native_characters(result, allow_image_boundaries=True) > 1048576:
        return None
    if result["text"] != body["text"] or [
        [c for c in m["content"] if c["type"] == "input_image"] for m in result["input"]
    ] != [[c for c in m["content"] if c["type"] == "input_image"] for m in body["input"]]:
        raise ValueError("shared source lines changed schema or original native pixels")
    return result


def replay(evidence: ResponseEvidence) -> dict[str, Any]:
    proof = core.InputProjectionProof.model_validate(evidence.source_boundary)
    if proof.version != VERSION:
        raise ValueError("unsupported exact source shared lines proof")
    expected = project(proof.logical_request)
    if expected is None:
        raise ValueError("source shared lines proof has no complete bounded projection")
    if proof.boundary is None:
        if expected != evidence.request or request_hash(expected) != evidence.request_sha256:
            raise ValueError("source shared lines actual request changed or rebound")
    else:
        nested = core.validate_boundary_evidence(
            evidence.model_copy(update={"source_boundary": proof.boundary})
        )
        if nested != expected:
            raise ValueError("source shared lines nested native evidence changed")
    return proof.logical_request
