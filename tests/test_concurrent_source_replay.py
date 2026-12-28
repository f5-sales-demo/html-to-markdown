"""Independent article replay stays complete, isolated, deterministic and bounded."""

import json
import threading
import time
from collections import Counter
from copy import deepcopy
from pathlib import Path
from shutil import copyfile

import pytest

from html_to_markdown import source_review_jobs as jobs
from html_to_markdown.content_policy import load_content_policy
from html_to_markdown.curation import historical_curation_replay, json_bytes, load_curation_policy
from html_to_markdown.enrichment.analysis import sha


def prepared(tmp_path, count=12):
    output = tmp_path / "review"
    output.mkdir()
    inventory = []
    for i in range(count):
        body = f"# Article {i}\n\nKeep port {8443 + i}.\n"
        relative = f"content/docs-cloud-f5-com/fixture-{i}/index.md"
        path = output / "reviewed" / relative
        path.parent.mkdir(parents=True)
        path.write_text(body)
        record = {
            "disposition": "accepted",
            "binding": {"request_context_sha256": "a" * 64},
            "item": {"identity": str(i), "media": []},
            "file_hashes": {"articles/" + relative: sha(body)},
        }
        name = f"documents/{i}.json"
        saved = output / name
        saved.parent.mkdir(exist_ok=True)
        saved.write_bytes(json_bytes(record))
        inventory.append({"path": name})
    (output / "review-inventory.json").write_bytes(json_bytes({"documents": inventory}))
    return output


def test_independent_replay_progress_is_bounded_to_four_jobs(tmp_path, monkeypatch):
    output = prepared(tmp_path)
    guard = threading.Lock()
    ready = threading.Event()
    calls = Counter()
    active = 0
    maximum = 0
    scratch_paths = set()

    def replay(capture, scratch, path, phase, client):
        nonlocal active, maximum
        assert phase == "replay" and client is None
        saved = json.loads(path.read_bytes())
        identity = saved["item"]["identity"]
        with guard:
            active += 1
            maximum = max(maximum, active)
            calls[identity] += 1
            assert scratch not in scratch_paths
            scratch_paths.add(scratch)
            if active == 4:
                ready.set()
        try:
            assert ready.wait(2), "Four independent article replays never progressed concurrently"
            time.sleep(0.02)
            return deepcopy(saved)
        finally:
            with guard:
                active -= 1

    monkeypatch.setattr(jobs, "review_one", replay)
    original = {
        p.relative_to(output).as_posix(): p.read_bytes() for p in output.rglob("*") if p.is_file()
    }
    result = jobs.verify_reviews(tmp_path / output.name, output)
    assert maximum == 4 and set(calls.values()) == {1} and len(calls) == 12
    assert len(result["accepted_files"]) == 12
    assert all((output / name).read_bytes() == data for name, data in original.items())
    assert not any(p.exists() for p in scratch_paths)


def test_concurrent_results_match_sequential_receipt_bytes(tmp_path, monkeypatch):
    output = prepared(tmp_path)
    monkeypatch.setattr(
        jobs,
        "review_one",
        lambda capture, scratch, path, phase, client: json.loads(path.read_bytes()),
    )
    result = jobs.verify_reviews(tmp_path, output)
    expected = {}
    for item in json.loads((output / "review-inventory.json").read_bytes())["documents"]:
        saved = json.loads((output / item["path"]).read_bytes())
        expected.update(
            {name.removeprefix("articles/"): pin for name, pin in saved["file_hashes"].items()}
        )
    assert json_bytes(result) == json_bytes(
        {
            "accepted_files": expected,
            "inventory_sha256": sha((output / "review-inventory.json").read_bytes()),
        }
    )


@pytest.mark.parametrize("failure", ["changed_replay", "changed_output"])
def test_failure_cannot_produce_an_accepted_receipt_or_repair_originals(
    tmp_path, monkeypatch, failure
):
    output = prepared(tmp_path)
    original = {
        p.relative_to(output).as_posix(): p.read_bytes() for p in output.rglob("*") if p.is_file()
    }

    def replay(capture, scratch, path, phase, client):
        saved = json.loads(path.read_bytes())
        if saved["item"]["identity"] == "3" and failure == "changed_replay":
            saved["binding"]["request_context_sha256"] = "b" * 64
        return saved

    monkeypatch.setattr(jobs, "review_one", replay)
    if failure == "changed_output":
        path = output / "reviewed/content/docs-cloud-f5-com/fixture-3/index.md"
        path.write_text(path.read_text().replace("8446", "80"))
        original[path.relative_to(output).as_posix()] = path.read_bytes()
    with pytest.raises(ValueError, match="differs|changed"):
        jobs.verify_reviews(tmp_path, output)
    assert all((output / name).read_bytes() == data for name, data in original.items())


def test_sealed_replay_uses_only_the_exact_receipt_bound_historical_policy(tmp_path, monkeypatch):
    output = prepared(tmp_path, count=3)
    historical = "858065850536674ffd98ac60d146fee1d6210ec6bd86d5490ff3f05be165cac7"
    current = load_curation_policy().sha256
    assert current != historical
    sealed = {}
    for i, policy in enumerate((historical, current, "b" * 64)):
        name = f"documents/{i}.json"
        path = output / name
        saved = json.loads(path.read_bytes())
        saved["binding"]["curation_policy_sha256"] = policy
        path.write_bytes(json_bytes(saved))
        sealed[name] = sha(path.read_bytes())

    observed = {}

    def replay(capture, scratch, path, phase, client):
        assert phase == "replay" and client is None
        saved = json.loads(path.read_bytes())
        active = load_curation_policy().sha256
        assert load_content_policy().topic_policy.sha256 == active
        observed[saved["item"]["identity"]] = active
        return saved

    monkeypatch.setattr(jobs, "review_one", replay)
    jobs.verify_reviews(tmp_path, output)
    assert observed == {"0": current, "1": current, "2": current}
    jobs.verify_reviews(tmp_path, output, sealed_records=sealed)
    assert observed == {"0": historical, "1": current, "2": current}
    assert load_curation_policy().sha256 == current

    observed.clear()
    sealed["documents/0.json"] = "f" * 64
    with pytest.raises(ValueError, match="source admission decision changed"):
        jobs.verify_reviews(tmp_path, output, sealed_records=sealed)
    assert "0" not in observed


def test_historical_v117_replay_restores_its_original_linked_catalogs():
    active = load_curation_policy()
    historical = "1cd767cdd822846761d988c9b48472731af75b4de87977c49e1e6be62dbae6eb"
    assert active.sha256 != historical
    with historical_curation_replay(historical):
        prior = load_curation_policy()
        assert prior.sha256 == historical
        assert len(active.excluded - prior.excluded) == 5
        assert prior.excluded <= active.excluded
        for topic in ("legacy-retired", "appstack-retired", "vesctl-retired"):
            old = next(entry for entry in prior.topics if entry["id"] == topic)
            current = next(entry for entry in active.topics if entry["id"] == topic)
            assert old["review_catalog"]["sha256"] != current["review_catalog"]["sha256"]
            assert old["documents"] != current["documents"]
    assert load_curation_policy() is active


def test_historical_api_policy_cache_does_not_cross_replay_scope(tmp_path):
    historical = "858065850536674ffd98ac60d146fee1d6210ec6bd86d5490ff3f05be165cac7"
    current = load_curation_policy().sha256
    policy = Path(load_content_policy.__code__.co_filename).with_name("content_policy.json")
    catalog_name = json.loads(policy.read_bytes())["catalog"]["path"]
    copyfile(policy.with_name(catalog_name), tmp_path / catalog_name)
    cold_cache = tmp_path / "cold.json"
    warm_cache = tmp_path / "warm.json"
    copyfile(policy, cold_cache)
    copyfile(policy, warm_cache)
    live = load_content_policy(warm_cache)
    with historical_curation_replay(historical):
        assert load_content_policy(cold_cache).topic_policy.sha256 == historical
        assert load_content_policy(warm_cache).topic_policy.sha256 == historical
    assert load_content_policy(cold_cache).topic_policy.sha256 == current
    assert load_content_policy(warm_cache) is live
    assert live.topic_policy.sha256 == current


def test_receipt_pinned_api_replay_uses_the_released_catalog_only_for_matching_records(
    tmp_path, monkeypatch
):
    output = prepared(tmp_path, count=4)
    historical = "4ec401731fd4e6d6175d80298f346c712f2fc9f2d65937ff7f9391fc2ba397dd"
    archived_catalog = "c620dccc21247efb9b9ecf3cac2ff2d2be3ba04fa6a449291790d05607296929"
    previously_active = "638b5261033852dffa210a2d9cb8d804e6f635e9377fa14e249b1d861ab9490b"
    prior_catalog = "ccf688ebacd74197e862d8c709b35d590fa88f9e82db1a423f8241d5638f0ec4"
    active = load_content_policy()
    assert active.policy_digest not in {historical, previously_active}
    sealed = {}
    for i, pin in enumerate((historical, previously_active, active.policy_digest, "b" * 64)):
        name = f"documents/{i}.json"
        path = output / name
        record = json.loads(path.read_bytes())
        record["binding"]["api_policy_sha256"] = pin
        path.write_bytes(json_bytes(record))
        sealed[name] = sha(path.read_bytes())

    observed = {}

    def replay(capture, scratch, path, phase, client):
        assert phase == "replay" and client is None
        saved = json.loads(path.read_bytes())
        policy = load_content_policy()
        observed[saved["item"]["identity"]] = (policy.policy_digest, policy.catalog_digest)
        return saved

    monkeypatch.setattr(jobs, "review_one", replay)
    live = active.policy_digest, active.catalog_digest
    jobs.verify_reviews(tmp_path, output)
    assert observed == dict.fromkeys(("0", "1", "2", "3"), live)
    jobs.verify_reviews(tmp_path, output, sealed_records=sealed)
    assert observed == {
        "0": (historical, archived_catalog),
        "1": (previously_active, prior_catalog),
        "2": live,
        "3": live,
    }
    assert load_content_policy() is active

    observed.clear()
    sealed["documents/0.json"] = "f" * 64
    with pytest.raises(ValueError, match="source admission decision changed"):
        jobs.verify_reviews(tmp_path, output, sealed_records=sealed)
    assert "0" not in observed
