"""Bounded complete source review must preserve scope and real native character limits."""

import copy
import json

import pytest

import html_to_markdown.source_text_requests as requests
from html_to_markdown.enrichment.contracts import EDITOR_MODEL, StrictModel
from html_to_markdown.enrichment.requests import request
from html_to_markdown.source_input_pool import pack
from html_to_markdown.source_text_requests import (
    TextAnalysis,
    TextLiteral,
    TextValidation,
    check_analysis,
    check_validation,
    final_request,
    project_shared_request,
    scope_request,
    text_plan,
)


class Decision(StrictModel):
    approved: bool


def original(lines=18000):
    body = "".join(f"technical step {i}: distinct exact value\n" for i in range(lines))
    return request(
        EDITOR_MODEL,
        "Complete source privacy criteria",
        {
            "body": body,
            "html": "<p>" + body.replace("\n", "</p><p>") + "</p>",
            "fields": {"body": body},
            "structural_addresses": [
                {"id": i, "text": f"technical step {i}", "order": i} for i in range(200)
            ],
            "metadata": {"account": "example", "credential": "never waive"},
        },
        Decision,
    )


def test_small_request_is_exact_and_projection_retains_original_values():
    small = request(EDITOR_MODEL, "criteria", {"body": "short"}, Decision)
    assert project_shared_request(small) is None
    body = original()
    before = copy.deepcopy(body)
    projected = project_shared_request(body)
    assert projected is not None
    assert body == before
    assert projected["model"] == body["model"]
    assert projected["reasoning"] == body["reasoning"]
    assert projected["text"] == body["text"]


def test_complete_plan_has_ordered_unique_scopes_and_all_native_parts_fit():
    body = original()
    plan = text_plan(body)
    assert plan is not None
    assert plan["logical_request_sha256"]
    assert len(plan["parts"]) > 1
    for scope in plan["parts"]:
        prepared = scope_request(body, plan, scope)
        assert len(prepared["input"][0]["content"][0]["text"]) < 1048576
        assert prepared["model"] == body["model"]
        assert prepared["reasoning"] == body["reasoning"]
    for mutate in [
        lambda p: p["parts"].pop(),
        lambda p: p["parts"].reverse(),
        lambda p: p["parts"].append(p["parts"][0]),
        lambda p: p["parts"][0].update(scope_sha256="0" * 64),
    ]:
        altered = copy.deepcopy(plan)
        mutate(altered)
        with pytest.raises(ValueError):
            scope_request(body, altered, altered["parts"][0])


def test_incomplete_refused_stale_and_conflicting_observations_reject():
    body = original()
    plan = text_plan(body)
    scope = plan["parts"][0]
    good = TextAnalysis(
        scope_sha256=scope["scope_sha256"],
        complete_assigned_input_reviewed=True,
        technical_facts=[],
        literal_values=[],
        relationships=[],
        unresolved=[],
    )
    check_analysis(good, body, plan, scope)
    for change in [
        {"scope_sha256": "bad"},
        {"complete_assigned_input_reviewed": False},
        {"unresolved": ["cannot inspect"]},
    ]:
        with pytest.raises(ValueError):
            check_analysis(good.model_copy(update=change), body, plan, scope)
    bad = TextValidation(
        scope_sha256=scope["scope_sha256"],
        analysis_sha256="wrong",
        approved=True,
        complete_assigned_input_reviewed=True,
        complete_occurrence_coverage=True,
        all_necessary_facts_captured=True,
        technical_structure_preserved=True,
        failures=[],
        unresolved=[],
    )
    with pytest.raises(ValueError):
        check_validation(bad, good, scope)


def test_final_requires_complete_ordered_validated_summaries():
    body = original()
    plan = text_plan(body)
    with pytest.raises(ValueError):
        final_request(body, plan, [], None)


def test_cross_scope_literal_gets_exact_adjoining_context(monkeypatch):

    monkeypatch.setattr(requests, "LIMIT", 50000)
    monkeypatch.setattr(requests, "SCOPE_BUDGET", 5000)
    text = "x" * 4092 + "LEFTRIGHT" + "c" * 80000
    body = request(EDITOR_MODEL, "Inspect complete source", {"body": text}, Decision)
    plan = text_plan(body)
    encoded = pack(json.loads(body["input"][0]["content"][0]["text"]))
    first = next(i for i, raw in enumerate(encoded["texts"]) if raw.endswith("LEFT"))
    second = next(i for i, raw in enumerate(encoded["texts"]) if raw.startswith("RIGHT"))
    scope = next(p for p in plan["parts"] if first in p["indices"])
    assert second not in scope["indices"]
    prepared = scope_request(body, plan, scope)
    supplied = json.loads(prepared["input"][0]["content"][0]["text"])
    assert supplied["adjoining_context_only_units"][str(second)] == encoded["texts"][second]
    literal = TextLiteral(
        sequence=0,
        offset=0,
        family="texts",
        unit=first,
        continuation_units=[second],
        value="LEFTRIGHT",
        location="body:4092:4100",
        context="Complete literal crosses the original string unit boundary",
    )
    analysis = TextAnalysis(
        scope_sha256=scope["scope_sha256"],
        complete_assigned_input_reviewed=True,
        technical_facts=[],
        literal_values=[literal],
        relationships=["Exact original ordered concatenation preserved"],
        unresolved=[],
    )
    check_analysis(analysis, body, plan, scope)
    changed = analysis.model_copy(deep=True)
    changed.literal_values[0].continuation_units = [first]
    with pytest.raises(ValueError):
        check_analysis(changed, body, plan, scope)


def test_repeated_string_placements_are_all_scoped_once(monkeypatch):
    monkeypatch.setattr(requests, "LIMIT", 50000)
    monkeypatch.setattr(requests, "SCOPE_BUDGET", 5000)
    text = "x" * 4092 + "LEFTRIGHT" + "c" * 80000
    body = request(
        EDITOR_MODEL,
        "Review every original placement",
        {"body": text, "fields": {"body": text}},
        Decision,
    )
    plan = text_plan(body)
    occurrences = [
        (sequence, offset)
        for scope in plan["parts"]
        for sequence, start, end in scope["occurrence_ranges"]
        for offset in range(start, end)
    ]
    expected = 2 * ((len(text) + 4095) // 4096)
    assert len(occurrences) == len(set(occurrences)) == expected
    assert {o[0] for o in occurrences} == {0, 1}
    altered = copy.deepcopy(plan)
    altered["parts"][0]["occurrence_ranges"].pop()
    with pytest.raises(ValueError):
        scope_request(body, altered, altered["parts"][0])
