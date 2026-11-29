"""A fixed refresh cannot silently rediscover, repeat, or approve exceptions."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "finite_source_review", Path(__file__).parents[1] / "scripts/finite_source_review.py"
)
assert SPEC is not None and SPEC.loader is not None
finite = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(finite)


def write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


@pytest.fixture
def source(tmp_path: Path) -> tuple[Path, Path]:
    capture, review = tmp_path / "capture", tmp_path / "review"
    entries = []
    for number in range(19):
        identity = f"community-f5-com:t/{number}"
        path = f"documents/{number}.json"
        write(
            review / path,
            {
                "item": {"identity": identity, "url": f"https://community.f5.com/t/{number}"},
                "binding_sha256": "a" * 64,
                "disposition": "queued",
                "reason": "admission_review_required",
                "phases": {},
            },
        )
        entries.append({"identity": identity, "path": path})
    write(review / "review-inventory.json", {"documents": entries})
    write(capture / "inventory.json", {"documents": entries})
    return capture, review


def test_fixed_batches_do_not_repeat_unchanged_retryable_candidates(
    source: tuple[Path, Path],
) -> None:
    _, review = source
    identities = {
        entry["identity"]
        for entry in finite.read_json(review / "review-inventory.json")["documents"]
    }
    visited: set[str] = set()
    sizes = []
    while batch := finite.next_batch(review, identities, visited):
        sizes.append(len(batch))
        for entry in batch:
            saved = finite.read_json(review / entry["path"])
            saved.update(retryable=True, attempted_binding_sha256=saved["binding_sha256"])
            write(review / entry["path"], saved)
        visited.update(entry["identity"] for entry in batch)
    assert sizes == [8, 8, 3]
    assert len(visited) == 19


def test_settled_and_exhausted_reviews_do_not_buy_another_attempt(
    source: tuple[Path, Path],
) -> None:
    _, review = source
    for number, disposition in ((0, "accepted"), (1, "policy_excluded"), (2, "queued")):
        path = review / f"documents/{number}.json"
        saved = finite.read_json(path)
        saved.update(disposition=disposition, attempted_binding_sha256=saved["binding_sha256"])
        if number == 2:
            saved.update(privacy_exhausted=True, privacy_feedback=["first", "second"])
        write(path, saved)
    batch = finite.next_batch(review, {f"community-f5-com:t/{n}" for n in range(19)}, set())
    assert not {"community-f5-com:t/0", "community-f5-com:t/1", "community-f5-com:t/2"} & {
        e["identity"] for e in batch
    }
    assert finite.read_json(review / "documents/2.json")["privacy_feedback"] == ["first", "second"]


def test_checkpoint_resume_does_not_reset_worklist(
    source: tuple[Path, Path], tmp_path: Path
) -> None:
    _, review = source
    identities = {f"community-f5-com:t/{n}" for n in range(19)}
    state = tmp_path / "state.json"
    visited = {e["identity"] for e in finite.next_batch(review, identities, set())}
    finite.save_json(state, {"visited": sorted(visited)})
    resumed = set(finite.read_json(state)["visited"])
    assert not resumed & {e["identity"] for e in finite.next_batch(review, identities, resumed)}


def test_restart_rejects_changed_frozen_inventory(source: tuple[Path, Path]) -> None:
    capture, _ = source
    pin = finite.file_digest(capture / "inventory.json")
    finite.verify_pin(capture / "inventory.json", pin)
    write(capture / "inventory.json", {"documents": []})
    with pytest.raises(ValueError, match="changed"):
        finite.verify_pin(capture / "inventory.json", pin)


def test_exception_accounting_covers_every_candidate_without_granting_approval(
    source: tuple[Path, Path],
) -> None:
    capture, review = source
    inventory = finite.read_json(capture / "inventory.json")
    inventory["documents"].append(
        {
            "identity": "community-f5-com:t/failed",
            "disposition": "capture_error",
            "reason": "unavailable",
        }
    )
    write(capture / "inventory.json", inventory)
    rows = finite.dispositions(capture, review)
    assert len(rows) == 20
    assert {r["outcome"] for r in rows} == {"unresolved_review_exception", "capture_access_failure"}
    assert all(r.get("publication_approved") is False for r in rows)


def test_lock_refuses_another_live_owner(tmp_path: Path) -> None:
    with (
        finite.owned_lock(tmp_path / "worker.lock"),
        pytest.raises(BlockingIOError),
        finite.owned_lock(tmp_path / "worker.lock"),
    ):
        pytest.fail("second owner entered")


def test_unsafe_inventory_record_cannot_escape_review_root(source: tuple[Path, Path]) -> None:
    _, review = source
    write(
        review / "review-inventory.json",
        {"documents": [{"identity": "community-f5-com:t/1", "path": "../outside.json"}]},
    )
    with pytest.raises(ValueError):
        finite.next_batch(review, {"community-f5-com:t/1"}, set())


@pytest.fixture
def corpus(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path, list[str]]:
    worker, queue, output = tmp_path / "worker", tmp_path / "queue", tmp_path / "run"
    cohorts = []
    for source in finite.SOURCE_ROOTS:
        cohort = "capture-fixed/" + source
        cohorts.append(cohort)
        directory = worker / cohort
        items = []
        entries = []
        for number in range(19):
            identity = source + ":t/" + str(number)
            item = {
                "identity": identity,
                "url": "https://example.com/" + str(number),
                "capture_complete": True,
            }
            items.append(item)
            relative = "documents/" + str(number) + ".json"
            entries.append({"identity": identity, "path": relative})
            write(
                directory / "review" / relative,
                {
                    "item": item,
                    "binding_sha256": "a" * 64,
                    "disposition": "queued",
                    "reason": "review_required",
                    "phases": {},
                },
            )
        write(
            directory / "capture/inventory.json",
            {
                "binding": {"source": source},
                "completeness": {"enumeration": True},
                "documents": items,
            },
        )
        write(directory / "review/review-inventory.json", {"documents": entries})
        write(queue / cohort / "capture-binding.json", {"source": source})
    monkeypatch.setattr(finite, "require_current_policy", lambda *args: "protected-main")
    monkeypatch.setattr(finite, "prepare_reviews", lambda *args: {})
    monkeypatch.setattr(finite, "seed_review_batch", lambda *args, **kwargs: {})

    def seal(capture: Path, review: Path, destination: Path) -> None:
        write(destination / "source-review-receipt.json", {"complete": True})

    monkeypatch.setattr(finite, "seal_source", seal)
    monkeypatch.setattr(finite, "receive_source_tree", lambda *args: None)
    return worker, queue, output, cohorts


def test_full_worklist_settles_with_exceptions_and_cannot_claim_deployment(
    corpus: tuple, monkeypatch: pytest.MonkeyPatch
) -> None:
    visits = []

    def review_batch(capture: Path, review: Path, **options: object) -> dict:
        selected = finite.select_records(review, options["limit"], options["priorities"])
        assert 0 < len(selected) <= 8
        for path in selected:
            saved = finite.read_json(path)
            visits.append(saved["item"]["identity"])
            saved.update(
                disposition="accepted" if path.name != "2.json" else "queued",
                attempted_binding_sha256=saved["binding_sha256"],
                retryable=path.name == "2.json",
            )
            write(path, saved)
        return {}

    monkeypatch.setattr(finite, "run_reviews", review_batch)
    state = finite.run_fixed_reviews(*corpus)
    assert state["state"] == "source_worklists_settled"
    assert state["publication_complete"] is False
    assert state["batches"] == 12
    assert len(visits) == len(set(visits)) == 76
    assert all(
        v["counts"] == {"included": 18, "unresolved_review_exception": 1}
        for v in state["sources"].values()
    )
    finite.run_fixed_reviews(*corpus)
    assert len(visits) == 76


def test_interrupted_batch_resumes_original_completed_decisions(
    corpus: tuple, monkeypatch: pytest.MonkeyPatch
) -> None:
    visits = []
    interrupted = False

    def review_batch(capture: Path, review: Path, **options: object) -> dict:
        nonlocal interrupted
        selected = finite.select_records(review, options["limit"], options["priorities"])
        for path in selected:
            saved = finite.read_json(path)
            visits.append(saved["item"]["identity"])
            saved.update(disposition="accepted", attempted_binding_sha256=saved["binding_sha256"])
            write(path, saved)
            if not interrupted:
                interrupted = True
                raise RuntimeError("simulated interrupted return")
        return {}

    monkeypatch.setattr(finite, "run_reviews", review_batch)
    with pytest.raises(RuntimeError, match="interrupted"):
        finite.run_fixed_reviews(*corpus)
    pending = finite.read_json(corpus[2] / "review-state.private.json")
    assert any(v.get("pending_batch") for v in pending["sources"].values())
    state = finite.run_fixed_reviews(*corpus)
    assert state["state"] == "source_worklists_settled"
    assert len(visits) == len(set(visits)) == 76


def test_failed_source_replay_remains_exception_while_other_sources_progress(
    corpus: tuple, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failed_seal(*args: object) -> None:
        raise ValueError("original source evidence failed replay")

    monkeypatch.setattr(finite, "seal_source", failed_seal)
    monkeypatch.setattr(finite, "run_reviews", lambda *args, **kwargs: {})
    state = finite.run_fixed_reviews(*corpus)
    assert all(v["state"] == "source_verification_exception" for v in state["sources"].values())
    assert all("included" not in v["counts"] for v in state["sources"].values())
    assert state["publication_complete"] is False


def test_changed_queue_binding_rejects_resume_before_inference(
    corpus: tuple, monkeypatch: pytest.MonkeyPatch
) -> None:
    worker, queue, output, cohorts = corpus
    finite.freeze(worker, queue, output, cohorts)
    write(queue / cohorts[0] / "capture-binding.json", {"changed": True})

    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("changed input reached inference")

    monkeypatch.setattr(finite, "run_reviews", forbidden)
    with pytest.raises(ValueError, match="changed"):
        finite.run_fixed_reviews(*corpus)


def test_main_refuses_live_owner_without_starting_duplicate(
    corpus: tuple, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    worker, queue, output, _ = corpus
    monkeypatch.setattr(finite.platform, "system", lambda: "Linux")
    monkeypatch.setattr(finite, "operation_mode", lambda path: "manual")
    monkeypatch.setenv("HTML_TO_MARKDOWN_INFERENCE_QUEUE", str(queue / "inference"))
    capacity_calls = []
    monkeypatch.setattr(
        finite.subprocess, "run", lambda command, **kwargs: capacity_calls.append(command)
    )

    def live_owner(*args: object) -> None:
        raise BlockingIOError("old owner still active")

    monkeypatch.setattr(finite, "run_fixed_reviews", live_owner)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "fixed",
            "--worker-root",
            str(worker),
            "--queue-root",
            str(queue),
            "--inference-queue",
            str(queue / "inference"),
            "--output",
            str(output),
            "--cohort",
            "capture-fixed/community-f5-com",
        ],
    )
    with pytest.raises(SystemExit) as failure:
        finite.main()
    assert failure.value.code == 75
    assert capacity_calls == [["/usr/local/libexec/html-to-markdown-data-capacity", "40"]]
    assert "workers_interrupted" in capsys.readouterr().out


def test_restart_rejects_worklist_expansion(corpus: tuple, monkeypatch: pytest.MonkeyPatch) -> None:
    worker, queue, output, cohorts = corpus
    finite.freeze(worker, queue, output, cohorts)
    write(
        output / "review-state.private.json",
        {
            "sources": {
                Path(cohorts[0]).name: {"state": "reviewing", "visited": ["unfrozen-identity"]}
            },
            "batches": 0,
        },
    )
    with pytest.raises(ValueError, match="outside frozen"):
        finite.run_fixed_reviews(*corpus)


def test_changed_policy_cannot_rebind_frozen_source_reviews(
    corpus: tuple, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(finite, "policy_pins", lambda: {"curation_sha256": "a" * 64}, raising=False)
    finite.freeze(*corpus)
    monkeypatch.setattr(finite, "policy_pins", lambda: {"curation_sha256": "b" * 64})
    with pytest.raises(ValueError, match="changed"):
        finite.freeze(*corpus)


def test_upstream_policy_failure_stops_before_review(
    corpus: tuple, monkeypatch: pytest.MonkeyPatch
) -> None:
    def incompatible(*args: object) -> None:
        raise ValueError("upstream policy requires compatible software")

    monkeypatch.setattr(finite, "require_current_policy", incompatible, raising=False)
    monkeypatch.setattr(finite, "run_reviews", lambda *args, **kwargs: {})
    with pytest.raises(ValueError, match="compatible"):
        finite.run_fixed_reviews(*corpus)


def test_protected_priorities_precede_other_published_work(source: tuple[Path, Path]) -> None:
    _, review = source
    protected = "community-f5-com:t/18"
    batch = finite.next_batch(
        review,
        {"community-f5-com:t/" + str(n) for n in range(19)},
        set(),
        finite.ReviewPriorities(identities=frozenset({protected})),
    )
    assert batch[0]["identity"] == protected
    assert len(batch) == 8


def test_priority_changes_reject_frozen_restart(corpus: tuple) -> None:
    first = finite.ReviewPriorities(identities=frozenset({"community-f5-com:t/1"}))
    changed = finite.ReviewPriorities(identities=frozenset({"community-f5-com:t/2"}))
    finite.freeze(*corpus, priorities=first)
    with pytest.raises(ValueError, match="changed"):
        finite.freeze(*corpus, priorities=changed)
