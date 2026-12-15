"""Replay declared curation edits through exact original character coordinates."""

from __future__ import annotations

import json
import re
from bisect import bisect_left
from functools import lru_cache
from typing import Any

from .curation import blocks, json_bytes, remove_blocks
from .curation_media import relocate_references
from .curation_projection import SourceProjection
from .enrichment.analysis import sha


class _Projection(SourceProjection):
    """Only declared media replacements inherit their original URL's source range."""

    def __init__(self, body: str) -> None:
        super().__init__(body)
        self.media = False

    def edit(
        self, start: int, end: int, replacement: str = "", *, source_start: int | None = None
    ) -> None:
        original = self.origins[start:end]
        super().edit(start, end, replacement, source_start=source_start)
        if self.media and replacement:
            if not original or any(value < 0 for value in original):
                raise ValueError("ambiguous curation media source projection")
            self.origins[start : start + len(replacement)] = [original[0]] * len(replacement)


def _span(
    origins: tuple[int, ...], positions: tuple[int, ...], start: int, end: int
) -> tuple[int, int] | None:
    left, right = bisect_left(origins, start), bisect_left(origins, end)
    return None if left == right else (positions[left], positions[right - 1] + 1)


def _protected(body: str) -> list[tuple[int, int]]:
    offsets = SourceProjection.line_offsets(body)
    result = [
        (offsets[b.start], offsets[b.end])
        for b in blocks(body)
        if b.kind in {"fence", "code_block"}
    ]
    result.extend(match.span() for match in re.finditer(r"(`+).*?\1", body, re.S))
    return result


@lru_cache(maxsize=8)
def _replay(body: str, encoded: bytes) -> tuple[str, tuple[int, ...], tuple[int, ...]]:
    projection = _Projection(body)
    for stage in json.loads(encoded):
        document = stage["document"]
        if (
            stage["input_body"] != projection.body
            or sha(projection.body) != document["input_sha256"]
        ):
            raise ValueError("curation source projection stage input changed")
        current = remove_blocks(projection.body, document["block_removals"], projection=projection)
        projection.media = True
        try:
            current = relocate_references(
                current, document.get("media_references", []), projection=projection
            )
        finally:
            projection.media = False
        projection.check(current)
        if current != stage["output_body"] or sha(current) != document["output_sha256"]:
            raise ValueError("curation source projection stage output changed")
    indexed = [(origin, index) for index, origin in enumerate(projection.origins) if origin >= 0]
    origins = tuple(origin for origin, _ in indexed)
    positions = tuple(index for _, index in indexed)
    if any(left > right for left, right in zip(origins, origins[1:], strict=False)):
        raise ValueError("curation source projection reordered original text")
    for start, end in _protected(body):
        span = _span(origins, positions, start, end)
        if span is not None and projection.body[span[0] : span[1]] != body[start:end]:
            raise ValueError("curation source projection changed a protected payload")
    return projection.body, origins, positions


def fact_span(
    context: dict[str, Any], candidate: dict[str, Any], source: dict[str, Any]
) -> tuple[int, int] | None:
    """Project the guarded original occurrence, including explicit child removals."""
    body = context["body"]
    offsets = SourceProjection.line_offsets(body)
    start, end = offsets[source["start"]], offsets[source["end"]]
    if body[start:end] != source["text"] or sha(source["text"]) != source["sha256"]:
        raise ValueError("curation source fact span changed")
    stages = candidate.get("stages", [])
    projected, origins, positions = _replay(body, json_bytes(stages))
    if projected != candidate["body"]:
        raise ValueError(
            "independent retained fact or payload changed: curation source projection does not reproduce complete candidate"
        )
    return _span(origins, positions, start, end)


def projected_fact(
    context: dict[str, Any], candidate: dict[str, Any], source: dict[str, Any]
) -> str:
    span = fact_span(context, candidate, source)
    return "" if span is None else candidate["body"][span[0] : span[1]]


def verify_witnesses(
    context: dict[str, Any],
    candidate: dict[str, Any],
    source: dict[str, Any],
    witnesses: list[dict[str, Any]],
) -> None:
    """Exact candidate blocks must cover the actual projected source occurrence."""
    span = fact_span(context, candidate, source)
    if span is None or not candidate["body"][span[0] : span[1]].strip():
        raise ValueError("removed source fact cannot use a retained candidate witness")
    offsets = SourceProjection.line_offsets(candidate["body"])
    ranges = []
    for block in witnesses:
        left, right = offsets[block["start"]], offsets[block["end"]]
        if right <= span[0] or left >= span[1]:
            raise ValueError(
                "independent retained fact or payload changed: candidate witness addresses a different source occurrence"
            )
        ranges.append((max(left, span[0]), min(right, span[1])))
    covered = span[0]
    for left, right in sorted(ranges):
        if left > covered and candidate["body"][covered:left].strip():
            raise ValueError(
                "independent retained fact or payload changed: candidate witnesses omit projected source facts"
            )
        covered = max(covered, right)
    if candidate["body"][covered : span[1]].strip():
        raise ValueError(
            "independent retained fact or payload changed: candidate witnesses omit projected source facts"
        )
