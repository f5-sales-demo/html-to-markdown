"""Exact candidate block domains without changing any complete source input."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from .curation_input_capacity import request_payload
from .curation_renewal_evidence import restore_candidate_stages
from .curation_renewal_review import candidate_fact_blocks

VERSION = "candidate-reference-projection/1"
MARKER = "candidate_reference_projection"


def project_candidate_references(body: dict[str, Any]) -> dict[str, Any] | None:
    """Constrain references to a freshly verified, complete Markdown inventory."""
    marker = body.get("metadata", {}).get(MARKER)
    if marker is not None and marker != VERSION:
        raise ValueError("unsupported candidate reference projection")
    shape = body.get("text", {}).get("format", {})
    if shape.get("name") != "renewalvalidation":
        if marker is not None:
            raise ValueError("candidate reference projection has the wrong phase")
        return None
    if "FactV2" not in shape.get("schema", {}).get("$defs", {}):
        if marker is not None:
            raise ValueError("candidate reference projection has the wrong schema")
        return None
    payload = request_payload(body)
    try:
        candidate = restore_candidate_stages(payload)
    except (KeyError, TypeError) as error:
        raise ValueError("complete candidate body is missing") from error
    text = candidate.get("body")
    if not isinstance(text, str):
        raise ValueError("complete candidate body is missing")
    inventory = candidate_fact_blocks(text)
    if payload.get("candidate_blocks") != inventory:
        raise ValueError("complete candidate block inventory changed")
    projected = deepcopy(body)
    try:
        properties = projected["text"]["format"]["schema"]["$defs"]["FactV2"]["properties"]
        for name, key in (("candidate_addresses", "address"), ("candidate_sha256", "sha256")):
            field = properties[name]
            if field["type"] != "array" or field["items"]["type"] != "string":
                raise ValueError("candidate reference schema changed")
            values = sorted({block[key] for block in inventory})
            if values:
                field["items"]["enum"] = values
            else:
                field["items"].pop("enum", None)
                field["maxItems"] = 0
    except (KeyError, TypeError) as error:
        raise ValueError("candidate reference schema is incomplete") from error
    projected.setdefault("metadata", {})[MARKER] = VERSION
    if marker is not None:
        if projected != body:
            raise ValueError("projected candidate reference constraints changed")
        return None
    return projected
