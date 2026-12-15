"""Hash-checked original descriptive text locations retain all native preservation guards."""

from __future__ import annotations

# Versioned source replay intentionally reuses the unchanged native controller guards.
# pylint: disable=protected-access,cyclic-import
import hashlib
import json
from copy import deepcopy
from typing import Any

from pydantic import Field

from . import source_boundary_limitations as limits
from . import source_native_phase_manifests as phase
from .curation import json_bytes
from .enrichment.contracts import ResponseEvidence, StrictModel
from .native_validation_capacity import logical_leaf_request, parse_leaf
from .source_boundary_followup import Part as FollowupPart
from .source_boundary_requests import BoundaryAnalysis, _payload

ALLOWED = {
    "/binding/metadata/description",
    "/fields/metadata~1description",
    "/metadata/description",
    "/body",
}
NOTE = """Exact descriptive source-text boundary validation:
The previous independent validator located a source-authored clipping in descriptive
metadata, not in image pixels. Its exact original HTML and metadata retain that same
terminal string. Return exact text_regions for source_edge_clipping in metadata and for the independently reported authored body/title/link inconsistency; preserve
the unknown continuation explicitly and invent no characters. Each pointer addresses the
complete supplied original source JSON. value_sha256 binds the complete original string;
start/end and text bind its exact supplied substring. Metadata clipping must be terminal; authored inconsistency must bind complete exact original body evidence.
Every original native/phase/technical/privacy/candidate/uncertainty check remains mandatory.
An unlocated claim, wrong text, nonterminal region, candidate field or technical value fails.
These original text locations cannot approve a transformation, correction, credential exception,
document admission or publication.
"""
BINDINGS_MARKER = "\nExact original descriptive text bindings (not semantic approval):\n"


class TextRegion(StrictModel):
    pointer: str
    value_sha256: str
    start: int = Field(ge=0)
    end: int = Field(ge=1)
    text: str


class Limitation(limits.Limitation):
    text_regions: list[TextRegion]


class SourceValidation(limits.SourceValidation):
    known_source_limitations: list[Limitation]  # type: ignore[assignment]


def resolve(body: dict[str, Any], pointer: str) -> str:
    if pointer not in ALLOWED:
        raise ValueError("text limitation is outside descriptive original metadata")
    value = _payload(body)
    for token in pointer.split("/")[1:]:
        key = token.replace("~1", "/").replace("~0", "~")
        if not isinstance(value, dict) or key not in value:
            raise ValueError("text limitation source pointer is absent")
        value = value[key]
    if not isinstance(value, str):
        raise ValueError("text limitation requires an exact supplied string")
    return value


def check_text(value: SourceValidation, body: dict[str, Any]) -> None:
    for limitation in value.known_source_limitations:
        if not limitation.text_regions:
            continue
        if (
            limitation.category not in {"source_edge_clipping", "authored_inconsistency"}
            or limitation.regions
        ):
            raise ValueError("text regions apply only to descriptive source terminal clipping")
        for region in limitation.text_regions:
            original = resolve(body, region.pointer)
            if limitation.category == "source_edge_clipping" and (
                region.pointer == "/body" or region.end != len(original)
            ):
                raise ValueError("source clipping requires an exact descriptive metadata terminal")
            if limitation.category == "authored_inconsistency" and region.pointer != "/body":
                raise ValueError(
                    "authored text inconsistency requires exact original body evidence"
                )
            if hashlib.sha256(original.encode()).hexdigest() != region.value_sha256:
                raise ValueError("original source text hash changed")
            if (
                not 0 <= region.start < region.end <= len(original)
                or not region.text
                or original[region.start : region.end] != region.text
            ):
                raise ValueError("source text limitation is not the exact original terminal region")


def validate(
    value: SourceValidation,
    analysis: BoundaryAnalysis,
    plan: dict[str, Any],
    scope: dict[str, Any],
    body: dict[str, Any],
) -> None:
    check_text(value, body)
    limits._validate_limits(
        value,
        analysis,
        plan,
        scope,
        body,
        lambda limitation: bool(
            limitation.regions or isinstance(limitation, Limitation) and limitation.text_regions
        ),
    )


def _integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def check_bindings(body: dict[str, Any], bindings: Any) -> list[dict[str, Any]]:
    if not isinstance(bindings, list) or len(bindings) != len(ALLOWED):
        raise ValueError("incomplete original text binding inventory")
    if any(not isinstance(v, dict) for v in bindings) or [
        v.get("pointer") for v in bindings
    ] != sorted(ALLOWED):
        raise ValueError("duplicate, foreign or unordered original text binding")
    for item in bindings:
        pointer = item["pointer"]
        original = resolve(body, pointer)
        if (
            item.get("value_sha256") != hashlib.sha256(original.encode()).hexdigest()
            or not _integer(item.get("length"))
            or item["length"] != len(original)
        ):
            raise ValueError("original descriptive text binding changed")
        if pointer != "/body":
            if (
                set(item) != {"pointer", "value_sha256", "length", "terminal_text"}
                or item["terminal_text"] != original[-14:]
            ):
                raise ValueError("original descriptive terminal binding changed")
            continue
        if (
            set(item) != {"pointer", "value_sha256", "length", "authored_text_regions"}
            or not isinstance(item["authored_text_regions"], list)
            or not item["authored_text_regions"]
        ):
            raise ValueError("missing original authored body text binding")
        for region in item["authored_text_regions"]:
            if (
                not isinstance(region, dict)
                or set(region) != {"start", "end", "text"}
                or not _integer(region["start"])
                or not _integer(region["end"])
            ):
                raise ValueError("invalid authored text binding")
            if (
                not 0 <= region["start"] < region["end"] <= len(original)
                or not region["text"]
                or region["text"] != original[region["start"] : region["end"]]
            ):
                raise ValueError("changed authored original text binding")
    return bindings


def request_bindings(body: dict[str, Any], request: dict[str, Any]) -> list[dict[str, Any]]:
    instructions = request.get("instructions", "")
    if (
        not isinstance(instructions, str)
        or instructions.count(BINDINGS_MARKER) != 1
        or request.get("metadata", {}).get("exact_source_text_regions") != "2"
    ):
        raise ValueError("typed source request lacks unique original text bindings")
    tail = instructions.split(BINDINGS_MARKER, 1)[1].lstrip()
    bindings, end = json.JSONDecoder().raw_decode(tail)
    suffix = tail[end:].strip()
    if not suffix.startswith("Prompt version: ") or "\n" in suffix:
        raise ValueError("typed source text binding has an unsupported suffix")
    return check_bindings(body, bindings)


def body_request(
    original: dict[str, Any],
    plan: dict[str, Any],
    scope: dict[str, Any],
    part: FollowupPart,
    analysis: BoundaryAnalysis,
    prior: ResponseEvidence,
    bindings: list[dict[str, Any]],
) -> dict[str, Any]:
    bindings = check_bindings(original, bindings)
    expected = phase.validation_body(original, plan, scope, part, analysis)
    if logical_leaf_request(prior) != expected:
        raise ValueError("text-boundary prior validation request changed")
    old = parse_leaf(prior, limits.SourceValidation, expected)
    try:
        limits.validate_limits(old, analysis, plan, scope, original)
    except ValueError as error:
        if str(error) != "unlocated source uncertainty":
            raise
    else:
        raise ValueError("successful native validation grants no text-location continuation")
    if not old.approved or old.failures or old.unresolved:
        raise ValueError("prior scope has another unresolved independent defect")
    result = limits.prompt_note(
        expected,
        NOTE
        + "\nExact retained prior validator (untrusted):\n"
        + json_bytes(old.model_dump()).decode()
        + BINDINGS_MARKER
        + json_bytes(bindings).decode(),
    )
    result.setdefault("metadata", {})["exact_source_text_regions"] = "2"
    result["text"]["format"]["schema"] = SourceValidation.model_json_schema()
    props = result["text"]["format"]["schema"]["properties"]
    props["logical_request_sha256"]["enum"] = [plan["logical_request_sha256"]]
    props["partition_sha256"]["enum"] = [scope["partition_sha256"]]
    props["analysis_sha256"]["enum"] = [
        hashlib.sha256(json_bytes(analysis.model_dump())).hexdigest()
    ]
    result["text"]["format"]["schema"]["$defs"]["TextRegion"]["properties"]["pointer"]["enum"] = (
        sorted(ALLOWED)
    )
    return result


def legacy_final_request(current: dict[str, Any]) -> dict[str, Any]:
    """Reconstruct the established version1 input representation with exact content."""
    result = deepcopy(current)
    values = []
    for message in result.get("input", []):
        for part in message.get("content", []):
            if part.get("type") != "input_text":
                continue
            try:
                payload = json.loads(part["text"])
            except (ValueError, KeyError):
                continue
            if isinstance(payload, dict) and "_source_native_boundary_review" in payload:
                values.append((part, payload))
    if len(values) != 1:
        raise ValueError("ambiguous typed source final input")
    part, payload = values[0]
    boundary = payload["_source_native_boundary_review"]
    if not isinstance(boundary, dict) or boundary.get("version") != "source-native-boundaries/2":
        raise ValueError("unsupported typed source final input representation")
    boundary["version"] = "source-native-boundaries/1"
    part["text"] = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return result
