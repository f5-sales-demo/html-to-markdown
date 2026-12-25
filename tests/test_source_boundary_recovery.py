"""A new pixel locator never grants an unchanged retry or source approval."""

import json

import pytest
from test_source_boundary_followup import seeded
from test_source_boundary_refinement import ProtocolClient
from test_source_boundary_refinement import source as fixture

from html_to_markdown import source_boundary_followup as followup
from html_to_markdown import source_boundary_recovery as recovery
from html_to_markdown import source_boundary_review as core


@pytest.fixture
def source(monkeypatch):
    return fixture.__wrapped__(monkeypatch)


def setup_archive(source, directory, *, fail_siblings=False):
    body, plan = source
    target = plan["partitions"][-1]
    for part in plan["partitions"]:
        seeded(body, plan, part, directory, refined=False)
        followup.prepare_direct_followup(body, plan, part, directory)
        client = ProtocolClient(fail=fail_siblings or part == target)
        if client.fail:
            with pytest.raises(ValueError, match="source-limitations checks failed"):
                followup.review_part(body, plan, part, client, directory)
        else:
            followup.review_part(body, plan, part, client, directory)
    return body, plan, target


def test_recovery_replays_archived_siblings_and_preserves_failed_part(source, tmp_path):
    body, _, target = setup_archive(source, tmp_path)
    original = {path: path.read_bytes() for path in tmp_path.rglob("*.json")}
    position = target["positions"][0]["position"]
    recovery.prepare_region_recovery(body, tmp_path, target["index"], [(position, (1, 1, 4, 4))])
    client = ProtocolClient()
    result = core.execute_source_request(body, client, tmp_path)
    assert len(client.calls) == 3
    assert result.source_boundary["version"] == recovery.VERSION
    assert core.validate_boundary_evidence(result) == body
    assert core.source_logical_request(result) == body
    assert all(path.read_bytes() == value for path, value in original.items())
    assert core.execute_source_request(body, None, tmp_path) == result
    changed = result.model_copy(deep=True)
    changed.source_boundary["recovery"]["regions"][0]["pixels_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="region pixels changed"):
        core.validate_boundary_evidence(changed)


def test_recovery_needs_original_region_and_all_other_partitions_passed(source, tmp_path):
    body, plan, target = setup_archive(source, tmp_path, fail_siblings=True)
    outside = plan["partitions"][0]["positions"][0]["position"]
    inside = target["positions"][0]["position"]
    assert target["index"] != 0
    with pytest.raises(ValueError, match="different partition"):
        recovery.prepare_region_recovery(body, tmp_path, target["index"], [(outside, (1, 1, 4, 4))])
    with pytest.raises(ValueError, match="passing archived siblings"):
        recovery.prepare_region_recovery(body, tmp_path, target["index"], [(inside, (1, 1, 4, 4))])
    assert not (tmp_path / recovery.INPUT).exists()


def test_failed_recovery_rejects_without_more_calls(source, tmp_path):
    body, _, target = setup_archive(source, tmp_path)
    position = target["positions"][0]["position"]
    seed = recovery.prepare_region_recovery(
        body, tmp_path, target["index"], [(position, (1, 1, 4, 4))]
    )
    client = ProtocolClient(fail=True)
    for _ in range(2):
        with pytest.raises(ValueError, match="source-limitations checks failed"):
            core.execute_source_request(body, client, tmp_path)
        assert len(client.calls) == 2
    with pytest.raises(ValueError, match="prepared source recovery changed"):
        recovery.prepare_region_recovery(
            body, tmp_path, target["index"], [(position, (2, 2, 5, 5))]
        )
    altered = json.loads(seed.read_bytes())
    altered["archive_sha256"] = "0" * 64
    seed.write_text(json.dumps(altered))
    with pytest.raises(ValueError, match="archive or full input changed"):
        core.execute_source_request(body, client, tmp_path)
    assert len(client.calls) == 2
