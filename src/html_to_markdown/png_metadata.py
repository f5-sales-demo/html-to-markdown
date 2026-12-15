"""Preserve explicitly retained PNG metadata without changing rendered scanlines."""

from __future__ import annotations

import binascii
import hashlib
import struct
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

SIGNATURE = b"\x89PNG\r\n\x1a\n"
VERSION = "preserved-png-metadata/1"
METADATA = frozenset(
    {b"cHRM", b"gAMA", b"iCCP", b"sRGB", b"pHYs", b"tIME", b"tEXt", b"zTXt", b"iTXt", b"eXIf"}
)
IMAGE = frozenset({b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"sBIT", b"bKGD", b"hIST"})


def _chunks(content: bytes) -> list[tuple[bytes, bytes]]:
    if not content.startswith(SIGNATURE):
        raise ValueError("metadata preservation requires PNG bytes")
    chunks = []
    offset = len(SIGNATURE)
    while offset < len(content):
        if offset + 12 > len(content):
            raise ValueError("truncated PNG metadata chunk")
        size = struct.unpack(">I", content[offset : offset + 4])[0]
        end = offset + size + 12
        if end > len(content):
            raise ValueError("truncated PNG metadata payload")
        kind = content[offset + 4 : offset + 8]
        data = content[offset + 8 : end - 4]
        checksum = struct.unpack(">I", content[end - 4 : end])[0]
        if binascii.crc32(kind + data) & 0xFFFFFFFF != checksum:
            raise ValueError("changed PNG metadata checksum")
        chunks.append((kind, content[offset:end]))
        offset = end
        if kind == b"IEND":
            if size != 0 or offset != len(content):
                raise ValueError("PNG metadata has trailing or malformed end bytes")
            break
    kinds = [kind for kind, _ in chunks]
    if not chunks or kinds[0] != b"IHDR" or kinds[-1] != b"IEND":
        raise ValueError("incomplete PNG metadata source")
    if len(chunks[0][1]) != 25 or b"IDAT" not in kinds or kinds.count(b"IHDR") != 1:
        raise ValueError("incomplete PNG metadata source")
    return chunks


def _retained(chunks: list[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    if any(kind not in METADATA | IMAGE for kind, _ in chunks):
        raise ValueError("unsupported PNG metadata cannot be silently discarded")
    return [(kind, raw) for kind, raw in chunks if kind in METADATA]


def metadata_proof(content: bytes) -> dict[str, Any] | None:
    """Bind exact supported source chunks; palette/alpha encoding is pixel structure."""
    if not content.startswith(SIGNATURE):
        return None
    retained = _retained(_chunks(content))
    if not retained:
        return None
    return {
        "version": VERSION,
        "sha256": hashlib.sha256(b"".join(raw for _, raw in retained)).hexdigest(),
        "chunks": [kind.decode("ascii") for kind, _ in retained],
    }


def preserve_png_metadata(original: bytes, rendered: bytes, transform: dict[str, Any]) -> bytes:
    """Legacy transforms remain exact; new proof is independently checked on replay."""
    if "png_metadata" not in transform:
        return rendered
    if transform.get("strip_metadata") is not False:
        raise ValueError("PNG metadata proof conflicts with stripping authorization")
    proof = metadata_proof(original)
    if proof is None or transform["png_metadata"] != proof:
        raise ValueError("preserved PNG metadata differs from the original proof")
    retained = _retained(_chunks(original))
    target = _chunks(rendered)
    if any(kind not in METADATA | IMAGE for kind, _ in target):
        raise ValueError("unsupported rendered PNG metadata")
    output: list[bytes] = []
    inserted = False
    for kind, raw in target:
        if kind in METADATA:
            continue
        if kind == b"IDAT" and not inserted:
            output.extend(raw for _, raw in retained)
            inserted = True
        output.append(raw)
    result = SIGNATURE + b"".join(output)
    if metadata_proof(result) != proof:
        raise ValueError("rendered PNG metadata preservation failed")
    return result


# Immutable pre-1.14.77 transforms can be reproduced only in explicit offline replay.
_HISTORICAL_TRANSFORMS: ContextVar[dict[str, Any] | None] = ContextVar(
    "historical_png_replay_transforms", default=None
)


@contextmanager
def historical_png_replay(saved: dict[str, Any]) -> Iterator[None]:
    """Scope a legacy encoding choice to an already admitted historical record."""
    from .policy_activation import controller_digest  # pylint: disable=import-outside-toplevel
    from .review_controller_compatibility import (  # pylint: disable=import-outside-toplevel
        read_registry,
        validate_registry,
    )

    transforms = None
    if (
        saved.get("disposition") in {"accepted", "policy_excluded"}
        and saved.get("transforms")
        and isinstance(saved.get("phases", {}).get("validation"), dict)
        and saved["phases"]["validation"].get("error") is None
    ):
        registry = read_registry()
        validate_registry(registry)
        binding = saved["binding"]["request_context_sha256"]
        if registry["controller_sha256"] == controller_digest() and any(
            item["request_context_sha256"] == binding
            and tuple(map(int, item["software_tag"].removeprefix("v").split("."))) < (1, 14, 77)
            for item in registry["previous"]
        ):
            transforms = saved["transforms"]
    token = _HISTORICAL_TRANSFORMS.set(transforms)
    try:
        yield
    finally:
        _HISTORICAL_TRANSFORMS.reset(token)


def historical_png_transform(source_sha256: str) -> dict[str, Any] | None:
    """Select legacy PNG output only from the original admitted media transform."""
    transforms = _HISTORICAL_TRANSFORMS.get()
    if transforms is None:
        return None
    retained = transforms.get(source_sha256)
    if (
        not isinstance(retained, dict)
        or "png_metadata" in retained
        or retained.get("png_encoding") not in ("portable-1", "portable-2")
    ):
        return None
    return retained


def verify_historical_png_transform(source_sha256: str, transform: dict[str, Any]) -> None:
    """Ensure historical bytes and every transformation field match the admitted record."""
    retained = historical_png_transform(source_sha256)
    if retained is not None and retained != transform:
        raise ValueError("historical PNG replay differs from the exact admitted transform")
