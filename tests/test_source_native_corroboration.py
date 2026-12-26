"""Independently scoped evidence binds to the exact original text and pixels."""

import json

import pytest
import test_source_boundary_refinement as fixtures
from test_source_boundary_followup import seeded
from test_source_boundary_refinement import ProtocolClient
from test_source_native_boundaries import evidence, image_content

from html_to_markdown import source_boundary_review as core
from html_to_markdown import source_native_corroboration as corroboration
from html_to_markdown.curation import json_bytes
from html_to_markdown.enrichment.contracts import VALIDATOR_MODEL, ResponseEvidence, StrictModel
from html_to_markdown.enrichment.gates import request_hash
from html_to_markdown.enrichment.requests import request
from html_to_markdown.source_boundary_requests import boundary_plan


class ScopedReview(StrictModel):
    reviewed: bool


@pytest.fixture
def source(monkeypatch):
    original, _ = fixtures.source.__wrapped__(monkeypatch)
    content = original["input"][0]["content"][0]
    old = json.loads(content["text"])
    old["structural_addresses"] = [{"address": "b:0", "text": old["body"]}]
    content["text"] = json.dumps(old)
    return original, boundary_plan(original)


def scopes(original, plan, directory, *, changed_text=False, changed_image=False):
    scope = plan["partitions"][0]
    guard = scope["positions"][0]
    supplied = json.loads(original["input"][0]["content"][0]["text"])
    authored = request(
        VALIDATOR_MODEL,
        "Check authored scope.",
        {
            "author_scope_blocks": [
                {"address": "b:0", "wording": "changed" if changed_text else supplied["body"]}
            ]
        },
        ScopedReview,
        role="validator",
    )
    native = request(
        VALIDATOR_MODEL,
        "Check exact native figure.",
        {"image_identity": guard, "bounds": []},
        ScopedReview,
        role="validator",
    )
    full = original["input"][guard["item_index"]]["content"][guard["content_index"]]
    native["input"][0]["content"].append(image_content(99) if changed_image else full)
    earlier = directory / "native-validator-feedback-v1/0/validation.json"
    return corroboration.Scopes(
        logical_request_sha256=request_hash(original),
        partition_sha256=scope["partition_sha256"],
        rejected_validator_response_sha256=ResponseEvidence.model_validate_json(
            earlier.read_bytes()
        ).response_sha256,
        authored=evidence(authored, {"reviewed": True}),
        native=evidence(native, {"reviewed": True}),
    )


def stage_scopes(directory, staged):
    path = directory / "native-followup-evidence/0.json"
    path.parent.mkdir(mode=0o700)
    path.write_bytes(json_bytes(staged.model_dump(mode="json")))


@pytest.mark.parametrize("guarded", [False, True])
def test_corroboration_replays_exact_complete_source_with_older_siblings(source, tmp_path, guarded):
    original, plan = source
    for i, scope in enumerate(plan["partitions"]):
        seeded(original, plan, scope, tmp_path, failed=i == 0)
    newer = scopes(original, plan, tmp_path)
    if guarded:
        newer = corroboration.GuardedScopes(**newer.model_dump(), enforce_native_identities=True)
    stage_scopes(tmp_path, newer)
    old = {p: p.read_bytes() for p in tmp_path.rglob("*.json")}
    result = core.execute_source_request(original, ProtocolClient(), tmp_path)
    proof = result.source_boundary
    expected_version = corroboration.BOUNDED_VERSION if guarded else corroboration.VERSION
    assert proof["version"] == expected_version
    first = proof["parts"][0]["analysis"]["request"]["text"]["format"]["schema"]
    field = first["$defs"]["VisualFact"]["properties"]["content_sha256"]
    if guarded:
        assert field["enum"] == list(
            dict.fromkeys(p["content_sha256"] for p in plan["partitions"][0]["positions"])
        )
        changed_version = result.model_copy(deep=True)
        changed_version.source_boundary["version"] = corroboration.VERSION
        with pytest.raises(ValueError, match="complete source or proof changed"):
            core.validate_boundary_evidence(changed_version)
    else:
        assert "enum" not in field
    assert (
        core.source_logical_request(result) == core.validate_boundary_evidence(result) == original
    )
    assert all(p.read_bytes() == body for p, body in old.items())
    assert "corroboration" in proof["parts"][0]
    assert all("corroboration" not in part for part in proof["parts"][1:])
    changed = result.model_copy(deep=True)
    changed.source_boundary["parts"][0]["corroboration"]["authored"]["response_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="response digest mismatch"):
        core.validate_boundary_evidence(changed)


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("text", "authored excerpts changed"),
        ("pixels", "full native frame changed"),
        ("partition", "different retained evidence"),
    ],
)
def test_corroboration_fails_before_dispatch_on_unbound_evidence(source, tmp_path, case, reason):
    original, plan = source
    seeded(original, plan, plan["partitions"][0], tmp_path)
    newer = scopes(
        original, plan, tmp_path, changed_text=case == "text", changed_image=case == "pixels"
    )
    if case == "partition":
        newer.partition_sha256 = "0" * 64
    stage_scopes(tmp_path, newer)
    client = ProtocolClient()
    with pytest.raises(ValueError, match=reason):
        core.execute_source_request(original, client, tmp_path)
    assert not client.calls
