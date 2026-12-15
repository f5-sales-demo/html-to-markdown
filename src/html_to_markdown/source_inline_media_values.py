"""Interpret exact guarded media-only label declarations without another editor."""

from __future__ import annotations

from typing import Any

from .curation import json_bytes
from .enrichment.analysis import sha
from .source_review import PrivacyDecision, SyntheticValue

VERSION = "guarded-inline-media-values/1"


def _native_guards(context: dict[str, Any]) -> dict[tuple[Any, ...], dict[str, Any]]:
    observations = context.get("confirmed_media_values", [])
    known = {}
    for observed in observations:
        value = observed.get("value")
        literal = isinstance(value, str) and sha(value) == observed.get("value_sha256")
        identifying_region = (
            value is None
            and observed.get("guard_kind") == "identifying_region"
            and isinstance(observed.get("value_sha256"), str)
            and len(observed["value_sha256"]) == 64
            and all(character in "0123456789abcdef" for character in observed["value_sha256"])
        )
        if not literal and not identifying_region:
            continue
        key = (
            observed["media_sha256"],
            observed["frame"],
            tuple(observed["rectangle"]),
            observed["value_sha256"],
        )
        known[key] = observed
    return known


def execution_proposal(
    context: dict[str, Any], proposal: PrivacyDecision
) -> tuple[PrivacyDecision, dict[str, Any] | None]:
    """Only independently bound existing labels may supply a missing media-only map."""
    if proposal.values or proposal.text_changes or not proposal.media_changes:
        return proposal, None
    if not any(
        change.labels or any(frame.labels for frame in change.frames)
        for change in proposal.media_changes
    ):
        return proposal, None
    known = _native_guards(context)
    values: dict[str, str] = {}
    bindings = []
    for change in proposal.media_changes:
        receipt = context.get("media", {}).get(change.source_sha256)
        if not isinstance(receipt, dict):
            raise ValueError("inline media declaration addresses unknown source media")
        frames = receipt.get("frames", [])
        count = receipt.get("frame_count")
        if (
            not isinstance(count, int)
            or isinstance(count, bool)
            or count < 1
            or count != len(frames)
        ):
            raise ValueError("inline media declaration lacks complete native frame coverage")
        placements = [(frame, change.labels) for frame in range(count)]
        placements.extend((frame.frame, frame.labels) for frame in change.frames)
        for frame, labels in placements:
            if not 0 <= frame < count:
                raise ValueError("inline media declaration addresses an unknown native frame")
            for label in labels:
                key = (
                    change.source_sha256,
                    frame,
                    tuple(label.rectangle),
                    label.source_value_sha256,
                )
                if key not in known:
                    raise ValueError("inline media label lacks an exact independent native guard")
                previous = values.get(label.source_value_sha256)
                if previous is not None and previous != label.text:
                    raise ValueError("inline media declarations have conflicting synthetic values")
                values[label.source_value_sha256] = label.text
                bindings.append(
                    {
                        "media_sha256": change.source_sha256,
                        "frame": frame,
                        "rectangle": list(label.rectangle),
                        "source_value_sha256": label.source_value_sha256,
                        "replacement_sha256": sha(label.text),
                        "label_sha256": sha(json_bytes(label.model_dump())),
                        "guard_kind": known[key].get("guard_kind", "visible_text"),
                        "source_literal_confirmed": isinstance(known[key].get("value"), str),
                    }
                )
    if not bindings:
        return proposal, None
    effective = proposal.model_copy(
        update={
            "values": [
                SyntheticValue(source_sha256=source, replacement=target)
                for source, target in sorted(values.items())
            ]
        }
    )
    return effective, {
        "version": VERSION,
        "original_proposal_sha256": sha(json_bytes(proposal.model_dump())),
        "bindings": bindings,
        "new_editor_grants": 0,
    }
