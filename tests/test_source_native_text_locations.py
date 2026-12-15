"""Source text locations preserve native checks and exact original character boundaries."""

from __future__ import annotations

# These integration fixtures exercise the complete controller replay interface.
# pylint: disable=protected-access
import hashlib
import json
from copy import deepcopy

import pytest
from test_extended_source_proofs import validation_value
from test_source_native_boundaries import Client, body, evidence

from html_to_markdown import source_boundary_limitations as limits
from html_to_markdown import source_boundary_requests as requests
from html_to_markdown import source_boundary_review as core
from html_to_markdown import source_native_all_text as all_text
from html_to_markdown import source_native_text_locations as typed
from html_to_markdown import source_native_text_regions as text
from html_to_markdown.curation import json_bytes
from html_to_markdown.enrichment import native_visuals


@pytest.fixture
def text_scope(monkeypatch):
    monkeypatch.setattr(native_visuals, "MAX_DECODED_BYTES", 600)
    monkeypatch.setattr(requests, "MAX_DECODED_BYTES", 600)
    logical = body(6)
    description = "Résumé é☃ ["
    payload = {
        "identity": "article",
        "metadata": {"description": description},
        "binding": {"metadata": {"description": description}},
        "fields": {"metadata/description": description},
        "body": "# Source title\n\n[Supplied title](https://example.test/other-case)\n",
    }
    logical["input"][0]["content"][0]["text"] = json.dumps(payload, ensure_ascii=False)
    plan = requests.boundary_plan(logical)
    assert plan is not None
    scope = plan["partitions"][0]
    question = limits.analysis_body(logical, plan, scope, True)
    observed = Client().execute(question)
    analysis = limits.matching_analysis(observed, logical, plan, scope).model_copy(
        update={"unresolved": ["Original descriptive terminal clipping"]}
    )
    value = validation_value(plan, scope, analysis)
    value.pop("assigned_scope_approved")
    value.pop("whole_document_admission_approved")
    value["known_source_limitations"] = [
        {
            "category": "source_edge_clipping",
            "unresolved_indices": [0],
            "regions": [],
            "reason": "Original descriptive text is terminal and its continuation remains unknown.",
            "text_regions": [
                {
                    "pointer": "/metadata/description",
                    "value_sha256": hashlib.sha256(description.encode()).hexdigest(),
                    "start": len(description) - 1,
                    "end": len(description),
                    "text": description[-1:],
                }
            ],
        }
    ]
    text.validate(text.SourceValidation.model_validate(value), analysis, plan, scope, logical)
    return logical, plan, scope, analysis, value


def test_terminal_original_text_preserves_native_validation(text_scope):
    logical, plan, scope, analysis, value = text_scope
    checked = text.SourceValidation.model_validate(value)
    text.validate(checked, analysis, plan, scope, logical)
    with pytest.raises(ValueError, match="unlocated source uncertainty"):
        limits.validate_limits(checked, analysis, plan, scope, logical)
    assert typed.VERSION == "source-native-boundaries/9"


@pytest.mark.parametrize(
    "mutation",
    ["hash", "range", "nonterminal", "pointer", "text", "missing", "category", "native", "phase"],
)
def test_invalid_original_text_location_cannot_waive_checks(text_scope, mutation):
    logical, plan, scope, analysis, value = text_scope
    changed = deepcopy(value)
    limitation = changed["known_source_limitations"][0]
    region = limitation["text_regions"][0]
    if mutation == "hash":
        region["value_sha256"] = "0" * 64
    elif mutation == "range":
        region["end"] += 1
    elif mutation == "nonterminal":
        region["end"] -= 1
    elif mutation == "pointer":
        region["pointer"] = "/candidate/body"
    elif mutation == "text":
        region["text"] = "invented"
    elif mutation == "missing":
        limitation["text_regions"] = []
    elif mutation == "category":
        limitation["category"] = "documented_stage_limit"
    elif mutation == "native":
        changed["complete_assigned_visuals_reviewed"] = False
    else:
        changed["assigned_phase_checks"][0]["passed"] = False
    with pytest.raises(ValueError):
        text.validate(text.SourceValidation.model_validate(changed), analysis, plan, scope, logical)


def test_unicode_locations_count_characters_and_hash_complete_utf8(text_scope):
    logical, plan, scope, analysis, value = text_scope
    original = text.resolve(logical, "/metadata/description")
    changed = deepcopy(value)
    changed["known_source_limitations"][0]["text_regions"][0]["end"] = len(original.encode())
    assert len(original.encode()) > len(original)
    with pytest.raises(ValueError):
        text.validate(text.SourceValidation.model_validate(changed), analysis, plan, scope, logical)


def test_body_inconsistency_requires_exact_original_body(text_scope):
    logical, plan, scope, analysis, value = text_scope
    original = text.resolve(logical, "/body")
    start = original.index("Supplied title")
    limitation = value["known_source_limitations"][0]
    limitation["category"] = "authored_inconsistency"
    limitation["text_regions"] = [
        {
            "pointer": "/body",
            "value_sha256": hashlib.sha256(original.encode()).hexdigest(),
            "start": start,
            "end": len(original),
            "text": original[start:],
        }
    ]
    text.validate(text.SourceValidation.model_validate(value), analysis, plan, scope, logical)
    changed = deepcopy(value)
    changed["known_source_limitations"][0]["text_regions"][0]["value_sha256"] = hashlib.sha256(
        original[start:].encode()
    ).hexdigest()
    with pytest.raises(ValueError):
        text.validate(text.SourceValidation.model_validate(changed), analysis, plan, scope, logical)


def test_text_location_cannot_hide_uncertain_native_pixels(text_scope):
    logical, plan, scope, analysis, value = text_scope
    visuals = [v.model_copy(update={"uncertain": True}) for v in analysis.visuals]
    altered = analysis.model_copy(update={"visuals": visuals})
    value["analysis_sha256"] = hashlib.sha256(json_bytes(altered.model_dump())).hexdigest()
    with pytest.raises(ValueError):
        text.validate(text.SourceValidation.model_validate(value), altered, plan, scope, logical)


def source_bindings(logical):
    result = []
    for pointer in sorted(text.ALLOWED):
        original = text.resolve(logical, pointer)
        item = {
            "pointer": pointer,
            "value_sha256": hashlib.sha256(original.encode()).hexdigest(),
            "length": len(original),
        }
        if pointer != "/body":
            item["terminal_text"] = original[-14:]
        else:
            start = original.index("Supplied title")
            item["authored_text_regions"] = [
                {"start": start, "end": len(original), "text": original[start:]}
            ]
        result.append(item)
    return result


def all_text_receipt(logical):
    plan = requests.boundary_plan(logical)
    assert plan is not None
    parts = []
    summaries = []
    description = text.resolve(logical, "/metadata/description")
    for scope in plan["partitions"]:
        old_request = limits.analysis_body(logical, plan, scope, True)
        old_observed = Client().execute(old_request)
        analysis = limits.matching_analysis(old_observed, logical, plan, scope).model_copy(
            update={"unresolved": ["Original metadata terminal is unresolved."]}
        )
        old_observed = evidence(old_request, analysis.model_dump())
        value = validation_value(plan, scope, analysis)
        value.pop("assigned_scope_approved")
        value.pop("whole_document_admission_approved")
        value["known_source_limitations"] = [
            {
                "category": "source_edge_clipping",
                "unresolved_indices": [0],
                "regions": [],
                "reason": "Original metadata ends here; its continuation remains unknown.",
            }
        ]
        old_validation = evidence(limits.validation_body(logical, plan, scope, analysis), value)
        prior = limits.Part(
            analysis=old_observed, validation=old_validation, mode="source-limitations"
        )
        next_request = all_text.analysis_body(logical, plan, scope, prior)
        observed = evidence(next_request, analysis.model_dump())
        region = {
            "pointer": "/metadata/description",
            "value_sha256": hashlib.sha256(description.encode()).hexdigest(),
            "start": len(description) - 1,
            "end": len(description),
            "text": description[-1:],
        }
        value["known_source_limitations"][0]["text_regions"] = [region]
        checked = text.SourceValidation.model_validate(value)
        text.validate(checked, analysis, plan, scope, logical)
        request = all_text.validation_body(
            logical, plan, scope, prior, analysis, source_bindings(logical)
        )
        validated = evidence(request, value)
        part = all_text.Part(
            analysis=observed, validation=validated, previous_scope=prior, mode="source-limitations"
        )
        parts.append(part)
        summaries.append(core._summary(part, analysis, checked))
    final = all_text.final_body(logical, plan, summaries)
    return evidence(final, {"identity": "article", "retained_facts": ["TLS"]}).model_copy(
        update={
            "source_boundary": all_text.Proof(
                version=all_text.VERSION,
                logical_request=logical,
                coverage_plan=plan,
                parts=parts,
                contract_sha256=all_text.contract(),
            ).model_dump()
        }
    )


def test_every_partition_replays_exact_original_text_and_native_evidence(text_scope):
    logical, *_ = text_scope
    receipt = all_text_receipt(logical)
    assert all_text.replay(receipt) == logical
    assert core.source_logical_request(receipt) == logical
    assert core.validate_boundary_evidence(receipt) == logical


@pytest.mark.parametrize(
    "mutation", ["contract", "coverage", "source", "parent", "actual", "final", "native"]
)
def test_full_text_source_proof_rejects_changed_original_or_final(text_scope, mutation):
    logical, *_ = text_scope
    receipt = all_text_receipt(logical)
    assert all_text.replay(receipt) == logical
    changed = receipt.model_copy(deep=True)
    proof = changed.source_boundary
    if mutation == "contract":
        proof["contract_sha256"] = "0" * 64
    elif mutation == "coverage":
        proof["parts"].pop()
    elif mutation == "source":
        proof["logical_request"]["instructions"] += "changed"
    elif mutation == "parent":
        proof["parts"][0]["previous_scope"]["validation"]["request"]["instructions"] += "changed"
    elif mutation == "actual":
        proof["parts"][0]["validation"]["request"]["instructions"] += "changed"
    elif mutation == "final":
        changed.request["instructions"] += "changed"
    else:
        proof["parts"][0]["analysis"]["request"]["input"][0]["content"][2]["image_url"] = (
            body(1)["input"][0]["content"][2]["image_url"] + "changed"
        )
    with pytest.raises(ValueError):
        core.validate_boundary_evidence(changed)


def test_boolean_is_not_an_original_text_character_count(text_scope):
    logical, *_ = text_scope
    payload = json.loads(logical["input"][0]["content"][0]["text"])
    payload["metadata"]["description"] = "["
    payload["binding"]["metadata"]["description"] = "["
    payload["fields"]["metadata/description"] = "["
    logical["input"][0]["content"][0]["text"] = json.dumps(payload, ensure_ascii=False)
    bindings = source_bindings(logical)
    text.check_bindings(logical, bindings)
    next(item for item in bindings if item["pointer"] == "/metadata/description")["length"] = True
    with pytest.raises(ValueError):
        text.check_bindings(logical, bindings)


def test_complete_source_replays_historical_final_input_representation(text_scope):
    logical, *_ = text_scope
    receipt = all_text_receipt(logical)
    actual = text.legacy_final_request(receipt.request)
    payload = json.loads(actual["input"][0]["content"][0]["text"])
    assert payload["_source_native_boundary_review"]["version"] == "source-native-boundaries/1"
    value = receipt.model_copy(
        update={"request": actual, "request_sha256": requests.request_hash(actual)}
    )
    assert core.validate_boundary_evidence(value) == logical
    changed = value.model_copy(deep=True)
    content = json.loads(changed.request["input"][0]["content"][0]["text"])
    content["_source_native_boundary_review"]["version"] = "unsupported"
    changed.request["input"][0]["content"][0]["text"] = json.dumps(
        content, sort_keys=True, ensure_ascii=False
    )
    changed.request_sha256 = requests.request_hash(changed.request)
    with pytest.raises(ValueError):
        core.validate_boundary_evidence(changed)


@pytest.mark.parametrize("mutation", ["missing", "ambiguous"])
def test_legacy_final_requires_one_original_boundary_payload(text_scope, mutation):
    logical, *_ = text_scope
    receipt = all_text_receipt(logical)
    request = deepcopy(receipt.request)
    original = request["input"][0]["content"][0]
    if mutation == "missing":
        original["text"] = "{}"
    else:
        request["input"][0]["content"].append(deepcopy(original))
    with pytest.raises(ValueError, match="ambiguous typed source final input"):
        text.legacy_final_request(request)
