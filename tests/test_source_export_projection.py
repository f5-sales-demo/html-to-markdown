"""Protect reviewed publication projections without editing original source records."""

import copy
import json
from urllib.parse import quote

import pytest
from test_source_existing_context import call, prepared

from html_to_markdown import source_candidate
from html_to_markdown.curation_renewal_policy import policy_files
from html_to_markdown.enrichment.analysis import sha
from html_to_markdown.source_existing_context import compile_source_proposal
from html_to_markdown.source_export_projection import (
    POLICY_KEY,
    existing_review_omissions,
    existing_review_view,
    project_source_export,
)


def evidence(body, start, end, replacement, item):
    return {
        "capture_html_sha256": item["source_html_sha256"],
        "input_body_sha256": sha(body),
        "output_body_sha256": sha(body[:start] + replacement + body[end:]),
        "independent_review_sha256": sha("fixture proof"),
        "edits": [
            {
                "start": start,
                "end": end,
                "span_sha256": sha(body[start:end]),
                "replacement": replacement,
            }
        ],
    }


def test_ordinary_existing_source_compile_applies_reviewed_export(capture, tmp_path, monkeypatch):
    current, original, old, _ = prepared(capture, tmp_path)
    qualified = call(capture, current, original)
    before = current.read_bytes(), original.read_bytes(), copy.deepcopy(qualified)
    stock, _, _, _ = compile_source_proposal(
        capture, tmp_path / "stock", current, original, qualified
    )
    body = stock["body"]
    start = body.index("\n") + 1
    replacement = "\nExport note for the reviewed fixture.\n"
    item = old["item"]
    active = copy.copy(source_candidate.load_curation_policy())
    active.raw = {
        **active.raw,
        POLICY_KEY: {item["identity"]: evidence(body, start, start, replacement, item)},
    }
    monkeypatch.setattr(source_candidate, "load_curation_policy", lambda: active)
    candidate, _, proposal, files = compile_source_proposal(
        capture, tmp_path / "projected", current, original, qualified
    )
    assert candidate["body"] == body[:start] + replacement + body[start:]
    assert {name: sha(data) for name, data in files.items()} == candidate["file_hashes"]
    assert proposal.binding_sha256 == old["binding_sha256"]
    assert (current.read_bytes(), original.read_bytes(), qualified) == before
    assert not qualified["admission_approved"] and qualified["new_editor_allowances"] == 0
    assert POLICY_KEY.encode() in policy_files(active.raw)["curation_policy.json"]


@pytest.mark.parametrize("changed", ["source", "body", "span", "order", "output", "review"])
def test_projection_fails_closed_for_different_evidence(changed):
    body = "one example value and example text"
    item = {"identity": "docs-cloud-f5-com:example", "source_html_sha256": sha("source")}
    rule = evidence(body, 4, 17, "placeholder", item)
    policy = {POLICY_KEY: {item["identity"]: rule}}
    if changed == "source":
        item["source_html_sha256"] = sha("new source")
    elif changed == "body":
        body += " extra"
    elif changed == "span":
        rule["edits"][0]["span_sha256"] = sha("other span")
    elif changed == "order":
        rule["edits"].append(rule["edits"][0])
    elif changed == "output":
        rule["output_body_sha256"] = sha("other output")
    else:
        rule["independent_review_sha256"] = "not a digest"
    with pytest.raises(ValueError, match="reviewed source export|independent_review_sha256"):
        project_source_export(body, item, policy)


def test_projection_does_not_affect_unspecified_sources():
    body = "Exact original markdown"
    assert project_source_export(body, {}, {}) == body
    assert (
        project_source_export(body, {"identity": "unrelated"}, {POLICY_KEY: {"specified": {}}})
        == body
    )


def test_existing_review_withholds_exact_literal_and_encoded_forms():
    value = "string:///private-example+payload="
    body = f"Original value: {value}"
    item = {"identity": "docs-cloud-f5-com:example", "source_html_sha256": sha("original")}
    rule = evidence(body, body.index(value), len(body), "VALUE_OMITTED", item)
    rule["edits"][0]["withhold_in_existing_source_review"] = True
    omitted = existing_review_omissions(body, item, {POLICY_KEY: {item["identity"]: rule}})
    direct = {
        "instructions": "Read the original\nPrompt version: source-admission/1",
        "input": [
            {
                "type": "input_text",
                "text": json.dumps({"source": body, "url": quote(value, safe="")}),
            }
        ],
    }
    revised = existing_review_view(direct, omitted)
    response = json.loads(revised["input"][0]["text"])
    assert value in direct["input"][0]["text"]
    assert response == {
        "source": "Original value: [example value withheld]",
        "url": "[example value withheld]",
    }
    assert "Do not request or classify those original values." in revised["instructions"]
    assert revised["instructions"].endswith("\nPrompt version: source-admission/1")
    assert existing_review_view(direct, ()) is direct


def test_scope_cannot_withhold_a_value_that_remains_in_export():
    value = "PUBLICATION_VALUE"
    body = f"{value} and again {value}"
    item = {"identity": "docs-cloud-f5-com:example", "source_html_sha256": sha("original")}
    rule = evidence(body, 0, len(value), "omitted", item)
    rule["edits"][0]["withhold_in_existing_source_review"] = True
    with pytest.raises(ValueError, match="does not fully omit"):
        existing_review_omissions(body, item, {POLICY_KEY: {item["identity"]: rule}})


@pytest.mark.parametrize(
    "bad_footer", ["Missing version", "Read.\nPrompt version: source-admission/1 stray note"]
)
def test_withheld_request_requires_intact_native_prompt_version(bad_footer):
    with pytest.raises(ValueError, match="valid prompt-version footer"):
        existing_review_view({"instructions": bad_footer, "input": []}, ("fixture literal",))
