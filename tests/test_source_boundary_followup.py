"""Newly returned source failures require distinct bounded evidence and exact replay."""

import json

import pytest
import test_source_boundary_refinement as fixtures
from test_source_boundary_refinement import ProtocolClient, prior

from html_to_markdown import source_boundary_followup as followup
from html_to_markdown import source_boundary_refinement as previous
from html_to_markdown import source_boundary_review as core
from html_to_markdown.curation import json_bytes


@pytest.fixture
def source(monkeypatch):
    return fixtures.source.__wrapped__(monkeypatch)


def seeded(original, plan, scope, directory, *, failed=True, refined=True):
    analysis, validation = prior(original, plan, scope)
    root = directory / "native-source-limitations-v2" / str(scope["index"])
    root.mkdir(parents=True)
    (root / "scope-analysis.json").write_bytes(json_bytes(analysis.model_dump(mode="json")))
    (root / "scope-validation.json").write_bytes(json_bytes(validation.model_dump(mode="json")))
    if not refined:
        return
    client = ProtocolClient(fail=failed)
    if failed:
        with pytest.raises(ValueError):
            previous.review_refinement(
                original, plan, scope, client, directory, analysis, validation
            )
    else:
        previous.review_refinement(original, plan, scope, client, directory, analysis, validation)


@pytest.mark.parametrize("projected_observation", [False, True])
def test_returned_feedback_followup_preserves_history_and_replays(
    source, tmp_path, monkeypatch, projected_observation
):
    original, plan = source
    if projected_observation:
        monkeypatch.setattr(
            followup, "analysis_body", fixtures.expanded_observation(followup.analysis_body)
        )
    for scope in plan["partitions"]:
        seeded(original, plan, scope, tmp_path)
    prior_files = {p: p.read_bytes() for p in tmp_path.rglob("*.json")}
    client = ProtocolClient()
    result = core.execute_source_request(original, client, tmp_path)
    assert result.source_boundary["version"] == followup.VERSION
    assert core.validate_boundary_evidence(result) == original
    assert core.source_logical_request(result) == original
    assert all(p.read_bytes() == value for p, value in prior_files.items())
    for part in result.source_boundary["parts"]:
        if projected_observation:
            assert part["analysis"]["source_boundary"]["version"] == "source-shared-input/1"
        assert part["previous_refinement"]["validation"]
        assert "Exact newly returned feedback" in part["analysis"]["request"]["instructions"]
    count = len(client.calls)
    for scope in plan["partitions"]:
        followup.review_part(original, plan, scope, client, tmp_path)
    assert len(client.calls) == count
    for fault in ("contract", "source", "prior", "coverage", "actual"):
        changed = result.model_copy(deep=True)
        proof = changed.source_boundary
        if fault == "contract":
            proof["contract_sha256"] = "0" * 64
        elif fault == "source":
            proof["logical_request"]["instructions"] += "Changed source."
        elif fault == "prior":
            proof["parts"][0]["previous_refinement"] = proof["parts"][1]["previous_refinement"]
        elif fault == "coverage":
            proof["parts"].pop()
        else:
            proof["parts"][0]["analysis"]["request_sha256"] = "0" * 64
        with pytest.raises(ValueError):
            core.validate_boundary_evidence(changed)


def test_failed_followup_never_repeats_unchanged_inference(source, tmp_path):
    original, plan = source
    scope = plan["partitions"][0]
    seeded(original, plan, scope, tmp_path)
    client = ProtocolClient(fail=True)
    with pytest.raises(ValueError):
        followup.review_part(original, plan, scope, client, tmp_path)
    count = len(client.calls)
    with pytest.raises(ValueError):
        followup.review_part(original, plan, scope, client, tmp_path)
    assert len(client.calls) == count
    assert (tmp_path / "native-validator-feedback-v2/0/validation.json").is_file()


def test_successful_v3_part_keeps_its_original_evidence(source, tmp_path):
    original, plan = source
    scope = plan["partitions"][0]
    seeded(original, plan, scope, tmp_path, failed=False)
    client = ProtocolClient()
    part, _ = followup.review_part(original, plan, scope, client, tmp_path)
    assert isinstance(part, previous.Part) and not isinstance(part, followup.Part)
    assert not client.calls


def test_direct_failed_source_validation_gets_distinct_followup(source, tmp_path):
    original, plan = source
    for scope in plan["partitions"]:
        seeded(original, plan, scope, tmp_path, refined=False)
        followup.prepare_direct_followup(original, plan, scope, tmp_path)
    original_files = {p: p.read_bytes() for p in tmp_path.rglob("*.json")}
    result = core.execute_source_request(original, ProtocolClient(), tmp_path)
    assert result.source_boundary["version"] == followup.VERSION
    assert core.validate_boundary_evidence(result) == original
    assert core.source_logical_request(result) == original
    assert all(p.read_bytes() == value for p, value in original_files.items())
    assert all(
        part["previous_refinement"]["prior_analysis"] is None
        for part in result.source_boundary["parts"]
    )


def test_direct_followup_input_is_bound_and_idempotent(source, tmp_path):
    original, plan = source
    scope = plan["partitions"][0]
    seeded(original, plan, scope, tmp_path, refined=False)
    path = followup.prepare_direct_followup(original, plan, scope, tmp_path)
    raw = path.read_bytes()
    assert followup.prepare_direct_followup(original, plan, scope, tmp_path) == path
    assert path.read_bytes() == raw
    value = json.loads(raw)
    value["logical_request_sha256"] = "0" * 64
    path.write_bytes(json_bytes(value))
    client = ProtocolClient()
    with pytest.raises(ValueError, match="different complete input"):
        followup.review_part(original, plan, scope, client, tmp_path)
    assert not client.calls
