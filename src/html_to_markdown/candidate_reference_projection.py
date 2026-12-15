"""Exact candidate block domains without changing any complete source input."""

from __future__ import annotations

import json
from copy import deepcopy
from typing import Any

from .curation_input_capacity import request_payload
from .curation_renewal_evidence import restore_candidate_stages
from .curation_renewal_review import candidate_fact_blocks

LEGACY_VERSION = "candidate-reference-projection/1"
VERSION = "candidate-reference-projection/2"
MARKER = "candidate_reference_projection"


def project_candidate_references(
    body: dict[str, Any], *, legacy: bool | None = None
) -> dict[str, Any] | None:
    """Constrain references to a freshly verified, complete Markdown inventory."""
    marker = body.get("metadata", {}).get(MARKER)
    version = (
        LEGACY_VERSION
        if legacy is True or (legacy is None and marker == LEGACY_VERSION)
        else VERSION
    )
    if marker is not None and marker != version:
        raise ValueError("unsupported candidate reference projection")
    shape = body.get("text", {}).get("format", {})
    if shape.get("name") != "renewalvalidation" or "FactV2" not in shape.get("schema", {}).get(
        "$defs", {}
    ):
        if marker is not None:
            raise ValueError("candidate reference projection has the wrong phase or schema")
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
    if version == VERSION:
        _add_reference_index(projected, inventory, marker)
    projected.setdefault("metadata", {})[MARKER] = version
    if marker is not None:
        if projected != body:
            raise ValueError("projected candidate reference constraints changed")
        return None
    return projected


def _add_reference_index(
    projected: dict[str, Any], inventory: list[dict[str, Any]], marker: Any
) -> None:
    supplied_index = None
    if marker == VERSION:
        content = projected["input"][0]["content"]
        if not content or content[-1].get("type") != "input_text":
            raise ValueError("complete candidate reference index is missing")
        try:
            supplied_index = json.loads(content.pop()["text"])
        except (KeyError, ValueError, TypeError) as error:
            raise ValueError("complete candidate reference index is malformed") from error
    index = {
        "version": VERSION,
        "reference_kind": "exact_markdown_candidate_block",
        "candidate_references": [
            {"candidate_address": block["address"], "candidate_sha256": block["sha256"]}
            for block in inventory
        ],
    }
    if marker is not None and supplied_index != index:
        raise ValueError("complete candidate reference index changed")
    projected["input"][0]["content"].append(
        {
            "type": "input_text",
            "text": json.dumps(index, sort_keys=True, ensure_ascii=False, separators=(",", ":")),
        }
    )
