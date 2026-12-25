"""Lossless, independently replayed native validation leaves."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from .curation_input_capacity import native_characters
from .enrichment.contracts import ResponseEvidence
from .enrichment.gates import parse_response, request_hash
from .source_text_requests import LIMIT, project_shared_request


def project_validation(body: dict[str, Any]) -> dict[str, Any] | None:
    """Keep bounded leaves exact and try lossless representations for oversized leaves."""
    name = body["text"]["format"]["name"]
    refined_observation = (
        name == "boundaryanalysis"
        and body.get("metadata", {}).get("native_validator_feedback") == "1"
    )
    if name == "sourcelimitationsvalidation" or refined_observation:
        shared = project_shared_request(body)
        if shared is not None and native_characters(shared, allow_image_boundaries=True) <= LIMIT:
            return shared
    if name in {"boundaryanalysis", "boundaryvalidation", "sourcelimitationsvalidation"}:
        # The serialized codec shares original text without changing the leaf schema or pixels.
        from .source_shared_serialized import project  # pylint: disable=import-outside-toplevel

        return project(body)
    return None


def logical_leaf_request(evidence: ResponseEvidence) -> dict[str, Any]:
    """A native leaf can carry exactly one bounded, known input proof."""
    proof = evidence.source_boundary
    if proof is None:
        if "source_shared_input" in evidence.request.get("metadata", {}):
            raise ValueError("native validation leaf is missing its complete input proof")
        return evidence.request
    if set(proof) != {"version", "logical_request", "boundary"}:
        raise ValueError("unsupported native validation leaf proof")
    if proof["boundary"] is not None:
        raise ValueError("unsupported nested native validation leaf proof")
    logical = proof["logical_request"]
    if not isinstance(logical, dict):
        raise ValueError("native validation leaf logical request is malformed")
    actual = project_validation(logical)
    if (
        actual is None
        or proof["version"] != actual["metadata"]["source_shared_input"]
        or actual != evidence.request
        or request_hash(actual) != evidence.request_sha256
    ):
        raise ValueError("native validation leaf changed or is rebound")
    return logical


def parse_leaf(evidence: ResponseEvidence, schema: type[BaseModel], body: dict[str, Any]) -> Any:
    """Verify original logical input and the exact actual response independently."""
    if logical_leaf_request(evidence) != body:
        raise ValueError("native validation leaf addresses different complete input")
    plain = evidence.model_copy(update={"source_boundary": None})
    return parse_response(plain, schema, body["model"], evidence.request_sha256)
