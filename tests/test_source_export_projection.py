"""Protect reviewed publication projections without editing original source records."""

import copy
import json
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

import pytest
from PIL import Image
from test_source_existing_context import call, prepared

from html_to_markdown import source_candidate
from html_to_markdown.curation import json_bytes
from html_to_markdown.curation_renewal_policy import policy_files
from html_to_markdown.enrichment.analysis import sha
from html_to_markdown.models import PageMetadata
from html_to_markdown.source_existing_context import compile_source_proposal
from html_to_markdown.source_export_projection import (
    MEDIA_POLICY_KEY,
    POLICY_KEY,
    existing_review_omissions,
    existing_review_view,
    project_source_export,
    reviewed_media_export,
)
from html_to_markdown.source_review import (
    Label,
    MediaChange,
    PrivacyDecision,
    SyntheticValue,
    preview_media,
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


MEDIA_ARTICLE = "content/my-f5-com/reviewed-media/index.md"


def retained_media_binding():
    return {
        "input_kind": "retained_verified_baseline",
        "baseline_article": MEDIA_ARTICLE,
        "baseline_receipt_sha256": sha("verified publication"),
        "baseline_article_sha256": sha("verified article"),
    }


def media_example(*, lower_edge=False):
    stream = BytesIO()
    Image.new("RGB", (240, 80), "gray").save(stream, format="PNG")
    raw = stream.getvalue()
    keep, omit = sha("preserved-label"), sha("blank-placeholder")
    change = MediaChange(
        source_sha256=sha(raw),
        rectangles=[],
        frames=[],
        strip_metadata=False,
        reason="Exact reviewed synthetic rows",
        labels=[
            Label(rectangle=[5, 5, 120, 35], source_value_sha256=keep, text="example.com", size=12),
            Label(
                rectangle=[5, 40, 120, 70], source_value_sha256=omit, text="synthetic user", size=12
            ),
        ],
    )
    item = {
        "identity": "my-f5-com:reviewed-media",
        "source_html_sha256": sha("frozen capture"),
        "media": [{"sha256": sha(raw)}],
        "published_path": f"articles/{MEDIA_ARTICLE}",
    }
    values = {keep: "example.com", omit: "synthetic user"}
    strip = [8, 35, 35, 39]
    if lower_edge:
        binding = retained_media_binding()
        fields = {
            "added_lower_edge": strip,
            "retained_baseline": {
                "receipt_sha256": binding["baseline_receipt_sha256"],
                "article_sha256": binding["baseline_article_sha256"],
            },
        }
        expected_change = change.model_copy(update={"rectangles": [strip]})
    else:
        fields = {
            "removed_label_indices": [1],
            "capture_html_sha256": item["source_html_sha256"],
        }
        expected_change = change.model_copy(update={"labels": change.labels[:1]})
    expected, _ = preview_media(raw, expected_change, values)
    policy = {
        MEDIA_POLICY_KEY: {
            item["identity"]: {
                "source_media_sha256": sha(raw),
                "input_change_sha256": sha(json_bytes(change.model_dump())),
                "output_media_sha256": sha(expected),
                "independent_review_sha256": sha("exact media review receipt"),
                **fields,
            }
        }
    }
    with Image.open(BytesIO(expected)) as after, Image.open(BytesIO(raw)) as original:
        if lower_edge:
            assert after.crop((8, 35, 35, 39)).getcolors() == [(108, (255, 255, 255))]
            unchanged_left = (0, 35, 8, 39)
            assert after.crop(unchanged_left).tobytes() == original.crop(unchanged_left).tobytes()
        else:
            removed_label = (5, 40, 120, 70)
            assert after.crop(removed_label).tobytes() == original.crop(removed_label).tobytes()
        assert after.crop((5, 5, 120, 35)).tobytes() != original.crop((5, 5, 120, 35)).tobytes()
    return raw, change, item, values, policy, expected


@pytest.mark.parametrize("changed", ["capture", "placement", "proposal", "index", "duplicate"])
def test_media_export_rejects_changed_exact_inputs(changed):
    _, change, item, _, policy, _ = media_example()
    row = policy[MEDIA_POLICY_KEY][item["identity"]]
    if changed == "capture":
        item["source_html_sha256"] = sha("other capture")
    elif changed == "placement":
        item["media"] *= 2
    elif changed == "proposal":
        change = change.model_copy(update={"reason": "different approved proposal"})
    elif changed == "index":
        row["removed_label_indices"] = [2]
    else:
        row["removed_label_indices"] = [1, 1]
    with pytest.raises(ValueError, match="reviewed media export"):
        rule = reviewed_media_export(item, policy)
        assert rule is not None
        rule.project(change)


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"added_lower_edge": None}, "exactly one edit mode"),
        ({"removed_label_indices": [1]}, "exactly one edit mode"),
        ({"added_lower_edge": [0, 35, 35, 39]}, "outside an exact label lower edge"),
        ({"added_lower_edge": [8, 36, 35, 39]}, "outside an exact label lower edge"),
        ({"added_lower_edge": [8, 35, 35, 42]}, "overlaps a prior placement"),
    ],
)
def test_media_export_rejects_unbound_edge(override, message):
    _, change, item, _, policy, _ = media_example(lower_edge=True)
    policy[MEDIA_POLICY_KEY][item["identity"]].update(override)
    rule = reviewed_media_export(item, policy, binding=retained_media_binding())
    assert rule is not None
    with pytest.raises(ValueError, match=message):
        rule.project(change)


@pytest.mark.parametrize(
    "field",
    ["baseline_article", "baseline_receipt_sha256", "baseline_article_sha256", "input_kind"],
)
def test_media_export_rejects_wrong_retained_source(field):
    _, _, item, _, policy, _ = media_example(lower_edge=True)
    binding = {**retained_media_binding(), field: "different"}
    with pytest.raises(ValueError, match="reviewed media export source binding changed"):
        reviewed_media_export(item, policy, binding=binding)


@pytest.mark.parametrize("lower_edge", [False, True])
@pytest.mark.parametrize("changed_output", [False, True])
def test_source_renderer_checks_projected_media_bytes_without_editing_proposal(
    tmp_path, monkeypatch, changed_output, lower_edge
):
    raw, change, item, values, policy, expected = media_example(lower_edge=lower_edge)
    media_path = "content/my-f5-com/reviewed-media/assets/original.png"
    path = tmp_path / "capture" / media_path
    path.parent.mkdir(parents=True)
    path.write_bytes(raw)
    item["article_path"] = item["published_path"] = (
        f"articles/{MEDIA_ARTICLE}" if lower_edge else MEDIA_ARTICLE
    )
    item["media"][0].update(
        path=media_path, media_type="image/png", url="https://my.f5.com/original.png"
    )
    context = {
        "identity": item["identity"],
        "binding": retained_media_binding(),
        "binding_sha256": sha("fixture binding"),
        "metadata": PageMetadata(
            sourceId="my-f5-com",
            title="Reviewed media",
            slug="reviewed-media",
            category="Guides",
            url="https://my.f5.com/reviewed-media",
        ).model_dump(mode="json"),
        "body": "# Reviewed media\n\n![Thumbnail](assets/original.png)\n",
        "findings": [],
        "media": {sha(raw): {"frame_count": 1}},
    }
    proposal = PrivacyDecision(
        identity=item["identity"],
        binding_sha256=context["binding_sha256"],
        findings=[],
        values=[
            SyntheticValue(source_sha256=key, replacement=value) for key, value in values.items()
        ],
        text_changes=[],
        media_changes=[change],
        unresolved=[],
    )
    before = copy.deepcopy(proposal.model_dump())
    active = copy.copy(source_candidate.load_curation_policy())
    active.raw = {**active.raw, **policy}
    if changed_output:
        policy[MEDIA_POLICY_KEY][item["identity"]]["output_media_sha256"] = sha("different PNG")
    monkeypatch.setattr(source_candidate, "load_curation_policy", lambda: active)

    def render():
        return source_candidate.render_source_proposal(
            tmp_path / "capture",
            tmp_path / "review",
            {"item": item},
            context,
            proposal,
            media_context=lambda *_args, **_kwargs: ([], {}, {}),
        )

    if changed_output:
        with pytest.raises(ValueError, match="reviewed media export output changed"):
            render()
    else:
        candidate, _, _, files = render()
        result = sha(expected)
        assert (
            files[str(Path(item["published_path"]).parent / "assets" / f"{result}.png")] == expected
        )
        assert f"assets/{result}.png" in candidate["body"]
        assert (
            candidate["reviewed_source_media_export"] == policy[MEDIA_POLICY_KEY][item["identity"]]
        )
        assert {name: sha(data) for name, data in files.items()} == candidate["file_hashes"]
        assert (
            json.loads(policy_files(active.raw)["curation_policy.json"])[MEDIA_POLICY_KEY]
            == policy[MEDIA_POLICY_KEY]
        )
    assert proposal.model_dump() == before and path.read_bytes() == raw
