"""Fit complete curation inputs without changing source values or model envelopes."""

from __future__ import annotations

import json
from typing import Any

from .curation_input_pool import VERSION, canonical, pack, restore
from .enrichment.native_visuals import (
    NativeVisualCapacityRequired,
    native_visual_view,
    visual_manifest_text,
)

MAXIMUM_CHARACTERS = 1048576
ANNOTATION = (
    "\nComplete input representation complete-curation-input/1 is lossless. Decode payload "
    "using values: an object containing only $complete_value resolves recursively to the "
    "complete value at that supplied digest key. Each reference retains its distinct logical "
    "source placement and occurrence. $complete_object supplies exact ordered key/value pairs "
    "for literal objects that use reserved keys. All original characters, fields, arrays, "
    "facts, metadata and media descriptions remain supplied in this request. Review every "
    "logical occurrence and every complete original/candidate stage and image; registry "
    "equality and hashes never establish preservation or semantic approval. Return the "
    "unchanged supplied output schema and original supplied binding values.\n"
)


class CompleteInputCapacityRequired(ValueError):
    """A complete distinct input still requires a different bounded review protocol."""


def request_payload(body: dict[str, Any]) -> dict[str, Any]:
    """Restore indexed request data for controllers, retaining exact recorded requests."""
    payload = json.loads(body["input"][0]["content"][0]["text"])
    if not isinstance(payload, dict):
        raise ValueError("curation request payload must be an object")
    if "representation" in payload:
        if payload["representation"] != VERSION:
            raise ValueError("unsupported curation input representation")
        return restore(payload)
    return payload


def native_characters(body: dict[str, Any], *, allow_image_boundaries: bool = False) -> int:
    """Measure all actual native text positions plus the complete visual manifest."""
    texts = [
        content["text"]
        for item in body["input"]
        for content in item["content"]
        if content["type"] == "input_text"
    ]
    try:
        _, manifest = native_visual_view(body)
    except NativeVisualCapacityRequired:
        if not allow_image_boundaries:
            raise
        manifest = None
    if manifest is not None:
        texts.append(visual_manifest_text(manifest))
    return len("\n\n".join(texts))


def indexed_input(body: dict[str, Any]) -> bool:
    """Select the recorded representation without changing its model evidence."""
    payload = json.loads(body["input"][0]["content"][0]["text"])
    return isinstance(payload, dict) and payload.get("representation") == VERSION


def fit_request(body: dict[str, Any], *, allow_image_boundaries: bool = False) -> None:
    """Only oversized requests change representation; every value restores exactly."""
    payload = request_payload(body)
    try:
        characters = native_characters(body, allow_image_boundaries=allow_image_boundaries)
    except NativeVisualCapacityRequired as failure:
        raise CompleteInputCapacityRequired(str(failure)) from failure
    if characters <= MAXIMUM_CHARACTERS:
        return
    encoded = pack(payload)
    if canonical(restore(encoded)) != canonical(payload):
        raise ValueError("curation complete input restoration changed")
    body["input"][0]["content"][0]["text"] = canonical(encoded).decode("utf-8")
    if ANNOTATION not in body["instructions"]:
        prompt, marker, version = body["instructions"].rpartition("\nPrompt version: ")
        if not marker:
            raise ValueError("curation request lacks a guarded prompt version")
        body["instructions"] = prompt + ANNOTATION + marker + version
    if native_characters(body, allow_image_boundaries=allow_image_boundaries) > MAXIMUM_CHARACTERS:
        raise CompleteInputCapacityRequired(
            "complete curation input exceeds native character capacity; distinct values preserved"
        )
