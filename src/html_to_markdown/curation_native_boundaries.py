"""Exact source/privacy/retirement frame families for bounded native curation review."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any

from .curation_input_capacity import request_payload
from .curation_media import _image_urls


def curation_payload(body: dict[str, Any]) -> dict[str, Any] | None:
    """Interpret only explicit curation schemas, leaving ordinary source phases exact."""
    if body["text"]["format"]["name"] not in {"proposal", "renewalvalidation", "plannervalidation"}:
        return None
    payload = request_payload(body)
    if body["text"]["format"]["name"] == "plannervalidation":
        return {
            **payload["source"],
            "candidate": payload["reviewed_proposal"]["candidate"],
            "actual_planner_candidate": payload["candidate"],
        }
    return payload if payload.get("version") == "curation-renewal/1" else None


def _relationships(
    payload: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, str]]:
    current = payload["media"]
    evidence = payload.get("evidence", {})
    original = evidence.get("original", {}).get("media", {})
    privacy = evidence.get("privacy_candidate", {})
    transforms = privacy.get("media_transforms", {})
    if original and privacy.get("media") != current:
        raise ValueError("curation native privacy media inventory changed")
    mapping = {
        digest: transforms.get(digest, {}).get("output_sha256", digest) for digest in original
    }
    if original and (set(mapping.values()) != set(current) or set(transforms) - set(original)):
        raise ValueError("curation native source/privacy frame relationships changed")
    return original, current, mapping


def _expected_frames(
    payload: dict[str, Any],
    original: dict[str, Any],
    current: dict[str, Any],
    mapping: dict[str, str],
) -> Counter[tuple[str, int]]:
    source_body = payload.get("evidence", {}).get("original", {}).get("body", payload["body"])
    before = Counter(Path(value).stem for _, _, value in _image_urls(source_body))
    after = Counter(Path(value).stem for _, _, value in _image_urls(payload["body"]))
    if any(
        value["frame_count"] and not before[key] for key, value in (original or current).items()
    ) or (
        original and any(value["frame_count"] and not after[key] for key, value in current.items())
    ):
        raise ValueError("curation native image has no bound original/current article placement")
    expected: Counter[tuple[str, int]] = Counter()
    for digest, value in (original or current).items():
        frames = value["frames"]
        if value["frame_count"] != len(frames):
            raise ValueError("curation native source frame count changed")
        for index in range(len(frames)):
            expected[digest, index] += before[digest]
        if original and current[mapping[digest]]["frame_count"] != len(frames):
            raise ValueError("curation native compared frame count changed")
    if original:
        for digest, value in current.items():
            for index in range(value["frame_count"]):
                expected[digest, index] += after[digest]
    if actual := payload.get("actual_planner_candidate"):
        for digest, value in actual["media"].items():
            if value["frame_count"] != len(value["frames"]):
                raise ValueError("curation native actual-planner frame count changed")
            for index in range(value["frame_count"]):
                expected[digest, index] += 1
    return expected


def _positions(
    body: dict[str, Any], positions: list[dict[str, Any]]
) -> tuple[list[tuple[dict[str, Any], tuple[str, int]]], list[dict[str, Any]]]:
    labelled = []
    unlabelled = []
    for position in positions:
        item = body["input"][position["item_index"]]["content"]
        index = position["content_index"]
        before = item[index - 1] if index else {}
        match = (
            re.fullmatch(r"media/([0-9a-f]{64})/([0-9]+)", before.get("text", ""))
            if before.get("type") == "input_text"
            else None
        )
        if match is None:
            unlabelled.append(position)
        else:
            labelled.append((position, (match[1], int(match[2]))))
    return labelled, unlabelled


def _retirement_edges(
    transforms: dict[str, Any], current: dict[str, Any]
) -> dict[tuple[str, int], tuple[str, int]]:
    edges = {}
    for source, transform in transforms.items():
        specification = transform["specification"]
        if (
            source not in current
            or current[source]["frame_count"] != 1
            or specification["source_sha256"] != source
            or specification["output_sha256"] != transform["output_sha256"]
        ):
            raise ValueError("curation native retirement source/output pairing changed")
        edges[source, 0] = transform["output_sha256"], 0
    return edges


def _retirement(
    body: dict[str, Any],
    positions: list[dict[str, Any]],
    transforms: dict[str, Any],
    current: dict[str, Any],
) -> tuple[list[tuple[dict[str, Any], tuple[str, int]]], dict[tuple[str, int], tuple[str, int]]]:
    if len(positions) != len(transforms):
        raise ValueError("curation native retirement frame placement coverage changed")
    edges = _retirement_edges(transforms, current)
    labelled = []
    covered = set()
    for position in positions:
        content = body["input"][position["item_index"]]["content"]
        index = position["content_index"]
        marker = content[index - 1] if index else {}
        match = (
            re.fullmatch(
                r"retirement-media/([0-9a-f]{64})/([0-9a-f]{64})/0", marker.get("text", "")
            )
            if marker.get("type") == "input_text"
            else None
        )
        if (
            match is None
            or match[1] not in transforms
            or match[1] in covered
            or transforms[match[1]]["output_sha256"] != match[2]
        ):
            raise ValueError(
                "curation native retirement frame label or source/output guard changed"
            )
        covered.add(match[1])
        labelled.append((position, (match[2], 0)))
    return labelled, edges


def _family(key: tuple[str, int], edges: dict[tuple[str, int], tuple[str, int]]) -> tuple[str, int]:
    visited = set()
    while key in edges and edges[key] != key:
        if key in visited:
            raise ValueError("curation native compared frame relationship cycle")
        visited.add(key)
        key = edges[key]
    return key


def frame_groups(
    body: dict[str, Any], positions: list[dict[str, Any]], payload: dict[str, Any]
) -> list[list[dict[str, Any]]]:
    """Every logical source frame and every compared derivative stay in one native part."""
    original, current, mapping = _relationships(payload)
    expected = _expected_frames(payload, original, current, mapping)
    labelled, unlabelled = _positions(body, positions)
    if Counter(key for _, key in labelled) != expected:
        raise ValueError("curation native original/privacy frame placement coverage changed")
    edges = {
        (source, frame): (target, frame)
        for source, target in mapping.items()
        for frame in range(original[source]["frame_count"])
    }
    transformations = payload.get("candidate", {}).get("media_transforms", {})
    retired: list[tuple[dict[str, Any], tuple[str, int]]]
    if "actual_planner_candidate" in payload:
        if unlabelled:
            raise ValueError("curation native actual-planner media lacks native frame labels")
        # Actual planner visuals already label each exact final asset and frame.
        retirement_edges = _retirement_edges(transformations, current)
        retired = []
    else:
        retired, retirement_edges = _retirement(body, unlabelled, transformations, current)
    edges.update(retirement_edges)
    groups: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for position, key in labelled + retired:
        groups.setdefault(_family(key, edges), []).append(position)
    ordered = sorted(
        groups.values(),
        key=lambda values: min((v["item_index"], v["content_index"]) for v in values),
    )
    for group in ordered:
        group.sort(key=lambda value: (value["item_index"], value["content_index"]))
    return ordered
