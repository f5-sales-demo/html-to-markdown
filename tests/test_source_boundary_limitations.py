"""Synthetic coverage and inheritance regressions for source-native evidence v2."""

from __future__ import annotations

import base64
import hashlib
import io

# pylint: disable=protected-access,cyclic-import
import json
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image
from pydantic import ValidationError
from test_source_native_boundaries import Client, body, evidence

import html_to_markdown.enrichment.native_visuals as native
import html_to_markdown.source_boundary_requests as requests
from html_to_markdown import source_boundary_limitations as limits


@dataclass
class Case:
    body: dict[str, Any]
    plan: dict[str, Any]
    part: dict[str, Any]
    analysis: limits.BoundaryAnalysis
    validation: limits.SourceValidation


def image_url(changed: bool = False, compression: int = 9) -> str:
    with Image.new("RGBA", (4, 4), (10, 20, 30, 255)) as image, io.BytesIO() as stream:
        if changed:
            image.putpixel((1, 1), (11, 20, 30, 255))
        image.save(stream, format="PNG", compress_level=compression)
        return "data:image/png;base64," + base64.b64encode(stream.getvalue()).decode()


def bind(case: Case) -> None:
    case.validation = case.validation.model_copy(
        update={
            "analysis_sha256": hashlib.sha256(
                limits.json_bytes(case.analysis.model_dump())
            ).hexdigest(),
        }
    )


def change(case: Case, **updates: Any) -> None:
    item = case.validation.known_source_limitations[0].model_copy(update=updates)
    case.validation = case.validation.model_copy(update={"known_source_limitations": [item]})


def validate(case: Case) -> None:
    limits.validate_limits(case.validation, case.analysis, case.plan, case.part, case.body)


@pytest.fixture
def case(monkeypatch: pytest.MonkeyPatch) -> Case:
    urls = [image_url(compression=0), image_url(compression=9)]
    positions = [
        {
            "position": f"0:{i}",
            "content_sha256": hashlib.sha256(url.encode()).hexdigest(),
            "width": 4,
            "height": 4,
        }
        for i, url in enumerate(urls)
    ]
    body = {
        "instructions": "Fixed rules.\nPrompt version: synthetic-native/1",
        "input": [{"content": [{"type": "input_image", "image_url": url} for url in urls]}],
        "text": {"format": {"name": "syntheticvalidation"}},
    }
    plan = {"logical_request_sha256": "a" * 64, "positions": positions}
    part = {"index": 0, "partition_sha256": "b" * 64, "positions": positions}
    analysis = limits.BoundaryAnalysis.model_validate(
        {
            "logical_request_sha256": "a" * 64,
            "partition_sha256": "b" * 64,
            "complete_text_reviewed": True,
            "visuals": [
                {
                    "position": p["position"],
                    "content_sha256": p["content_sha256"],
                    "description": "Complete synthetic source with clipped identifier.",
                    "visible_text": ["Synthetic clipped identifier."],
                    "technical_facts": ["Complete control."],
                    "privacy_context": ["Synthetic data."],
                    "complete_visual_reviewed": True,
                    "uncertain": True,
                }
                for p in positions
            ],
            "technical_relationships": [],
            "unresolved": ["Authored identifier is clipped."],
        }
    )
    validation = limits.SourceValidation.model_validate(
        {
            "logical_request_sha256": "a" * 64,
            "partition_sha256": "b" * 64,
            "analysis_sha256": "c" * 64,
            "covered_positions": ["0:0", "0:1"],
            "approved": True,
            "complete_text_reviewed": True,
            "complete_assigned_visuals_reviewed": True,
            "all_necessary_facts_captured": True,
            "relationships_and_privacy_context_checked": True,
            "failures": [],
            "unresolved": [],
            "assigned_phase_checks": [
                {
                    "name": "source_evidence_complete",
                    "passed": True,
                    "reason": "All synthetic source evidence checked.",
                }
            ],
            "known_source_limitations": [
                {
                    "category": "source_edge_clipping",
                    "unresolved_indices": [0],
                    "regions": [
                        {"position": p["position"], "rectangle": [0, 0, 3, 3]} for p in positions
                    ],
                    "reason": "Independent located source limitation.",
                }
            ],
            "all_uncertainty_accounted_for": True,
            "no_unexamined_content": True,
            "all_required_technical_relationships_verified": True,
            "no_unverified_candidate_changes": True,
            "publication_approved": False,
        }
    )
    result = Case(body, plan, part, analysis, validation)
    bind(result)
    monkeypatch.setattr(limits, "_groups", lambda _body, _positions: [positions])
    monkeypatch.setattr(limits, "_payload", lambda _body: {"candidate": {"images": []}})
    return result


def test_identical_pixels_preserve_original_uncertainty(case: Case) -> None:
    original = case.analysis.model_dump()
    assert (
        case.part["positions"][0]["content_sha256"] != case.part["positions"][1]["content_sha256"]
    )
    validate(case)
    assert case.analysis.model_dump() == original
    with pytest.raises(ValueError):
        limits.core._check_analysis(case.analysis, case.plan, case.part)


def test_source_only_located_limitation(case: Case, monkeypatch: pytest.MonkeyPatch) -> None:
    source = case.part["positions"][0]
    case.plan["positions"] = case.part["positions"] = [source]
    case.analysis = case.analysis.model_copy(update={"visuals": case.analysis.visuals[:1]})
    bind(case)
    case.validation = case.validation.model_copy(update={"covered_positions": ["0:0"]})
    change(case, regions=case.validation.known_source_limitations[0].regions[:1])
    monkeypatch.setattr(limits, "_groups", lambda _body, _positions: [[source]])
    monkeypatch.setattr(limits, "_payload", lambda _body: {"source": {}})
    validate(case)


@pytest.mark.parametrize(
    ("phase", "changes", "indices"),
    [
        ("relevancedecision", {}, []),
        ("relevancedecision", {}, [0]),
        ("relevancedecision", {"binding": {"input_kind": "fresh_capture"}}, []),
        ("relevancedecision", {"source_article_html": "<p>HTML</p>"}, []),
        ("relevancedecision", {"source_limitation": ""}, []),
        ("relevancedecision", {"candidate": {}}, []),
        ("relevancedecision", {"curation_candidate": {}}, []),
        ("privacydecision", {}, []),
    ],
)
def test_stage_note_does_not_account_for_uncertainty(
    case: Case,
    monkeypatch: pytest.MonkeyPatch,
    phase: str,
    changes: dict[str, Any],
    indices: list[int],
) -> None:
    case.body["text"]["format"]["name"] = phase
    payload = {
        "binding": {"input_kind": "retained_verified_baseline"},
        "source_article_html": "",
        "source_limitation": "Archived scope.",
        **changes,
    }
    monkeypatch.setattr(limits, "_payload", lambda _body: payload)
    existing = case.validation.known_source_limitations[0]
    note = existing.model_copy(
        update={
            "category": "documented_stage_limit",
            "unresolved_indices": indices,
            "regions": [],
            "reason": "HTML is outside the archived relevance input.",
        }
    )
    case.validation = case.validation.model_copy(
        update={"known_source_limitations": [existing, note]}
    )
    if phase == "relevancedecision" and not (changes or indices):
        validate(case)
    else:
        with pytest.raises(ValueError, match="unlocated source uncertainty"):
            validate(case)


def test_changed_candidate_rejected(case: Case) -> None:
    case.body["input"][0]["content"][1]["image_url"] = image_url(changed=True)
    with pytest.raises(ValueError, match="changed or unpaired"):
        validate(case)


@pytest.mark.parametrize("kind", ["candidate_only", "separate", "different_rectangle"])
def test_pair_must_exist_in_same_limitation(case: Case, kind: str) -> None:
    item = case.validation.known_source_limitations[0]
    if kind == "candidate_only":
        change(case, regions=item.regions[1:])
    elif kind == "separate":
        case.validation = case.validation.model_copy(
            update={
                "known_source_limitations": [
                    item.model_copy(update={"regions": item.regions[:1]}),
                    item.model_copy(update={"regions": item.regions[1:]}),
                ]
            }
        )
    else:
        change(
            case,
            regions=[
                item.regions[0].model_copy(update={"rectangle": [0, 0, 2, 2]}),
                item.regions[1],
            ],
        )
    with pytest.raises(ValueError, match="paired source region"):
        validate(case)


@pytest.mark.parametrize("candidate", [{}, {"images": []}])
def test_present_candidate_requires_pairing(
    case: Case, monkeypatch: pytest.MonkeyPatch, candidate: dict
) -> None:
    monkeypatch.setattr(limits, "_payload", lambda _body: {"candidate": candidate})
    monkeypatch.setattr(limits, "_groups", lambda _body, _positions: [[case.part["positions"][0]]])
    change(case, regions=case.validation.known_source_limitations[0].regions[:1])
    with pytest.raises(ValueError, match="changed or unpaired"):
        validate(case)


@pytest.mark.parametrize("rectangle", [[-1, 0, 2, 2], [0, 0, 5, 4], [0, 0, 4, 5], [2, 2, 2, 3]])
def test_invalid_rectangle(case: Case, rectangle: list[int]) -> None:
    change(
        case,
        regions=[
            r.model_copy(update={"rectangle": rectangle})
            for r in case.validation.known_source_limitations[0].regions
        ],
    )
    with pytest.raises(ValueError, match="out of bounds"):
        validate(case)


@pytest.mark.parametrize("category", ["authored_inconsistency", "documented_stage_limit"])
def test_unlocated_required_credential_rejected(
    case: Case, monkeypatch: pytest.MonkeyPatch, category: str
) -> None:
    case.analysis = case.analysis.model_copy(
        update={
            "visuals": [v.model_copy(update={"uncertain": False}) for v in case.analysis.visuals],
            "unresolved": ["A required synthetic credential is unavailable."],
        }
    )
    bind(case)
    change(case, category=category, regions=[])
    monkeypatch.setattr(
        limits,
        "_payload",
        lambda _body: {
            "candidate": {},
            "binding": {"input_kind": "retained_verified_baseline"},
        },
    )
    with pytest.raises(ValueError, match="unlocated"):
        validate(case)


@pytest.mark.parametrize("indices", [[], [1], [-1]])
def test_unresolved_item_coverage(case: Case, indices: list[int]) -> None:
    change(case, unresolved_indices=indices)
    with pytest.raises(ValueError):
        validate(case)


@pytest.mark.parametrize("field", ["logical_request_sha256", "partition_sha256", "analysis_sha256"])
def test_stale_validation_hash(case: Case, field: str) -> None:
    case.validation = case.validation.model_copy(update={field: "d" * 64})
    with pytest.raises(ValueError):
        validate(case)


@pytest.mark.parametrize(
    "field",
    [
        "approved",
        "complete_text_reviewed",
        "complete_assigned_visuals_reviewed",
        "all_necessary_facts_captured",
        "relationships_and_privacy_context_checked",
        "all_uncertainty_accounted_for",
        "no_unexamined_content",
        "all_required_technical_relationships_verified",
        "no_unverified_candidate_changes",
    ],
)
def test_required_validation_check(case: Case, field: str) -> None:
    case.validation = case.validation.model_copy(update={field: False})
    with pytest.raises(ValueError):
        validate(case)


def test_required_phase(case: Case) -> None:
    case.validation = case.validation.model_copy(update={"assigned_phase_checks": []})
    with pytest.raises(ValueError):
        validate(case)


def test_publication_approval_rejected(case: Case) -> None:
    data = case.validation.model_dump()
    data["publication_approved"] = True
    with pytest.raises(ValidationError):
        limits.SourceValidation.model_validate(data)


@pytest.mark.parametrize(
    "instructions",
    ["No marker.", "Prompt version: invalid", "Prompt version: synthetic-native/1\nTrailing text."],
)
def test_bad_prompt_footer(instructions: str) -> None:
    with pytest.raises(ValueError):
        limits.prompt_note({"instructions": instructions}, "Extension.")


def test_terminal_prompt_marker() -> None:
    original = {"instructions": "Fixed rules.\nPrompt version: synthetic-native/1"}
    result = limits.prompt_note(original, "Extension.")
    assert result["instructions"] == "Fixed rules.\nExtension.\nPrompt version: synthetic-native/1"
    assert original["instructions"] == "Fixed rules.\nPrompt version: synthetic-native/1"


def test_fresh_observation_keeps_original_request(
    case: Case, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    recorded = []

    class Captured(RuntimeError):
        pass

    def capture(_body: Any, _plan: Any, _part: Any, new: bool = False) -> dict:
        recorded.append(new)
        raise Captured

    monkeypatch.setattr(limits, "analysis_body", capture)
    with pytest.raises(Captured):
        limits.review_part(case.body, case.plan, case.part, SimpleNamespace(), tmp_path)
    assert recorded == [False]


@pytest.mark.parametrize(
    "uncertain,expected_version",
    [(False, "source-native-boundaries/1"), (True, "source-native-boundaries/2")],
)
# A complete producer and exact replay exercise the same native protocol.
# pylint: disable-next=too-many-locals
def test_complete_producer_and_offline_replay(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, uncertain: bool, expected_version: str
) -> None:

    monkeypatch.setattr(native, "MAX_DECODED_BYTES", 600)
    monkeypatch.setattr(requests, "MAX_DECODED_BYTES", 600)

    class ProtocolClient(Client):
        def execute(self, current: dict) -> limits.ResponseEvidence:  # pylint: disable=arguments-renamed
            name = current["text"]["format"]["name"]
            if name == "sourcelimitationsvalidation":
                alternate = deepcopy(current)
                alternate["text"]["format"]["name"] = "boundaryvalidation"
                alternate["text"]["format"]["schema"] = (
                    limits.BoundaryValidation.model_json_schema()
                )
                base = super().execute(alternate)
                value = json.loads(base.response["output"][0]["content"][0]["text"])
                payload = json.loads(current["input"][0]["content"][0]["text"])
                value.update(
                    known_source_limitations=[
                        {
                            "category": "unreadable_identifier",
                            "unresolved_indices": [0],
                            "regions": [
                                {"position": p["position"], "rectangle": [0, 0, 1, 1]}
                                for p in payload["assigned_partition"]["positions"]
                            ],
                            "reason": "Independently located synthetic identifier limitation.",
                        }
                    ],
                    all_uncertainty_accounted_for=True,
                    no_unexamined_content=True,
                    all_required_technical_relationships_verified=True,
                    no_unverified_candidate_changes=True,
                    publication_approved=False,
                )
                return evidence(current, value)
            result = super().execute(current)
            if name == "boundaryanalysis" and uncertain:
                value = json.loads(result.response["output"][0]["content"][0]["text"])
                for visual in value["visuals"]:
                    visual["uncertain"] = True
                value["unresolved"] = ["Synthetic identifying literal is unknown."]
                return evidence(current, value)
            return result

    original = body()
    plan = requests.boundary_plan(original)
    assert plan is not None
    client = ProtocolClient()
    journal = tmp_path / "journal"
    result = limits.core.execute_source_request(original, client, journal)
    assert result.source_boundary is not None
    assert result.source_boundary["version"] == expected_version
    assert len(result.source_boundary["parts"]) == 2
    assert limits.core.validate_boundary_evidence(result) == original
    if not uncertain:
        summaries = []
        for part, scope in zip(
            result.source_boundary["parts"],
            plan["partitions"],
            strict=True,
        ):
            analysis = limits.ResponseEvidence.model_validate(part["analysis"])
            assert analysis.request == requests.partition_request(original, plan, scope)
            summaries.append(
                {
                    "analysis": json.loads(analysis.response["output"][0]["content"][0]["text"]),
                    "validation": json.loads(
                        part["validation"]["response"]["output"][0]["content"][0]["text"]
                    ),
                    "analysis_request_sha256": part["analysis"]["request_sha256"],
                    "analysis_response_sha256": part["analysis"]["response_sha256"],
                    "validation_request_sha256": part["validation"]["request_sha256"],
                    "validation_response_sha256": part["validation"]["response_sha256"],
                }
            )
        assert result.request == requests.final_request(original, plan, summaries)
    else:
        damaged = result.model_copy(deep=True)
        assert damaged.source_boundary is not None
        damaged.source_boundary["contract_sha256"] = "0" * 64
        with pytest.raises(ValueError, match="contract changed"):
            limits.core.validate_boundary_evidence(damaged)
    assert not (journal / "native-source-limitations-v2" / "0" / "analysis.json").exists()
