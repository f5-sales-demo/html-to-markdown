"""Regression checks for exclusive checkpoint admission and lossless executor metadata."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts/checkpoint_source_handoff.py"
SPEC = importlib.util.spec_from_file_location("checkpoint_source_handoff", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
handoff = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(handoff)


def manifest() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "owner": handoff.OWNER,
        "batch_size": 8,
        "recurring_triggers": False,
        handoff.CONTEXT: "a" * 64,
        "controller_sha256": "c" * 64,
        "worker_root": "/worker",
        "queue_root": "/queue",
        "policy": {"model_policy_version": "3", "curation_sha256": "d" * 64},
        "sources": {
            name: {"identities": [name + ":a"], "inventory_sha256": "e" * 64}
            for name in ["docs", "community", "myf5", "www"]
        },
    }


def pair() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    before = manifest()
    after = deepcopy(before)
    after[handoff.CONTEXT] = "b" * 64
    return before, after, {"request_context_sha256": "a" * 64, "software_tag": "v1.14.59"}


def test_transition_preserves_every_capture_and_policy_pin() -> None:
    before, after, previous = pair()
    original = deepcopy(before)
    receipt = handoff.transition(before, after, previous)
    assert before == original
    reconstructed = dict(after, **{handoff.CONTEXT: receipt["previous_request_context_sha256"]})
    assert handoff.json_bytes(reconstructed) == handoff.json_bytes(before)
    assert receipt["changed_fields"] == [handoff.CONTEXT]
    assert receipt["allowances_reset"] is False
    assert receipt["publication_approved"] is False


@pytest.mark.parametrize(
    "field", ["worker_root", "queue_root", "controller_sha256", "policy", "sources"]
)
def test_transition_rejects_changes_outside_executor_context(field: str) -> None:
    before, after, previous = pair()
    after[field] = "changed"
    with pytest.raises(ValueError, match="only"):
        handoff.transition(before, after, previous)


@pytest.mark.parametrize(
    "change",
    [
        {"owner": "another-owner"},
        {"recurring_triggers": True},
        {"batch_size": 32},
        {"schema_version": 2},
    ],
)
def test_transition_rejects_unqualified_contract(change: dict[str, Any]) -> None:
    before, after, previous = pair()
    before.update(change)
    after.update(change)
    with pytest.raises(ValueError):
        handoff.transition(before, after, previous)


def test_transition_rejects_unknown_previous_context() -> None:
    before, after, previous = pair()
    previous["request_context_sha256"] = "f" * 64
    with pytest.raises(ValueError, match="not qualified"):
        handoff.transition(before, after, previous)


def test_checkpoint_requires_all_pending_batches_to_be_saved() -> None:
    assert not handoff.checkpoint({"sources": {}})
    assert not handoff.checkpoint({"sources": {"docs": {"pending_batch": ["a"]}}})
    assert handoff.checkpoint({"sources": {"docs": {"pending_batch": []}}})


def test_configuration_recovery_never_persists_credentials() -> None:
    selected = handoff.source_environment(
        {
            "HTML_TO_MARKDOWN_INFERENCE_QUEUE": "/queue",
            "HTML_TO_MARKDOWN_POLICY_REPOSITORY": "/repository",
            "AWS_SECRET_ACCESS_KEY": "private",
            "HTML_TO_MARKDOWN_API_TOKEN": "private",
        }
    )
    assert selected == {
        "HTML_TO_MARKDOWN_INFERENCE_QUEUE": "/queue",
        "HTML_TO_MARKDOWN_POLICY_REPOSITORY": "/repository",
    }
    with pytest.raises(ValueError, match="absolute"):
        handoff.source_environment({"HTML_TO_MARKDOWN_INFERENCE_QUEUE": "relative"})


def test_commit_resumes_after_intent_without_resetting_ledger(tmp_path: Path) -> None:
    before, after, previous = pair()
    receipt = handoff.transition(before, after, previous)
    state = {"batches": 37, "sources": {"docs": {"visited": ["a"], "pending_batch": ["b"]}}}
    handoff.save(tmp_path / "review-state.private.json", state)
    handoff.save(tmp_path / "frozen-inputs.private.json", before)
    handoff.commit_transition(tmp_path, after, receipt)
    handoff.commit_transition(tmp_path, after, receipt)
    assert handoff.read(tmp_path / "review-state.private.json") == state
    assert handoff.read(tmp_path / "frozen-inputs.private.json") == after
    assert handoff.read(tmp_path / "executor-transition-committed.private.json") == receipt


def test_commit_rejects_changed_original_manifest(tmp_path: Path) -> None:
    before, after, previous = pair()
    receipt = handoff.transition(before, after, previous)
    before["worker_root"] = "/other"
    handoff.save(tmp_path / "frozen-inputs.private.json", before)
    with pytest.raises(ValueError, match="changed"):
        handoff.commit_transition(tmp_path, after, receipt)
    assert not (tmp_path / "executor-transition-intent.private.json").exists()


def test_recovery_requires_original_owner_and_retains_pending_work(tmp_path: Path) -> None:
    impossible_pid = 999999999
    with pytest.raises(ValueError, match="without"):
        handoff.recover_owner(tmp_path, impossible_pid)
    intent = {
        "owner": handoff.OWNER,
        "old_pid": impossible_pid,
        "original_argv": ["/software/v1.14.59/venv/bin/python", "-B", "/controller"],
        "source_environment": {"HTML_TO_MARKDOWN_INFERENCE_QUEUE": "/queue"},
    }
    handoff.save(tmp_path / "executor-transition-intent.private.json", intent)
    argv, environment, identity = handoff.recover_owner(tmp_path, impossible_pid)
    assert argv == intent["original_argv"] and environment == intent["source_environment"]
    assert identity is None
    intent["owner"] = "other"
    handoff.save(tmp_path / "executor-transition-intent.private.json", intent)
    with pytest.raises(ValueError, match="another owner"):
        handoff.recover_owner(tmp_path, impossible_pid)


FAKE_WORKER = r"""
import fcntl,json,os,sys,time
from pathlib import Path
from typing import Any, Iterator
root=Path(sys.argv[1]);queue=root/'queue'
def save(name,value):
 p=root/name;t=p.with_suffix('.pending');t.write_text(json.dumps(value));t.replace(p)
save('review-state.private.json',{'batches':0,'sources':{'docs':{'visited':[],'pending_batch':['a']}}})
with (queue/'orchestrator.lock').open('a+b') as lock:
 fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 (root/'ready').touch()
 while not (root/'finish').exists():time.sleep(.01)
 (root/'model-call-count').write_text('1')
save('review-state.private.json',{'batches':1,'sources':{'docs':{'visited':['a'],'pending_batch':[]}}})
time.sleep(.5)
save('review-state.private.json',{'batches':1,'sources':{'docs':{'visited':['a'],'pending_batch':['b']}}})
try:
 with (queue/'orchestrator.lock').open('a+b') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  (root/'model-call-count').write_text('2')
except BlockingIOError:
 (root/'admission-barrier-exit').touch()
 sys.exit(3)
"""


@contextmanager
def fake_worker(root: Path) -> Iterator[subprocess.Popen[bytes]]:
    worker = subprocess.Popen([sys.executable, "-B", "-c", FAKE_WORKER, str(root)])
    try:
        yield worker
    finally:
        (root / "finish").touch()
        try:
            worker.wait(timeout=5)
        except subprocess.TimeoutExpired:
            worker.terminate()
            worker.wait(timeout=5)


@pytest.mark.skipif(sys.platform != "linux", reason="production process identity uses /proc")
def test_admission_lease_waits_for_saved_batch_and_blocks_next_model_call(tmp_path: Path) -> None:
    queue = tmp_path / "queue"
    queue.mkdir()
    with fake_worker(tmp_path) as worker:
        deadline = time.monotonic() + 5
        while not (tmp_path / "ready").exists():
            assert time.monotonic() < deadline
            time.sleep(0.01)
        identity = handoff.process(worker.pid)
        # No signal is sent to the owner: it completes its existing work normally.
        with pytest.raises(TimeoutError):
            list(handoff.await_boundary(tmp_path, queue, worker.pid, identity, 0.05))
        timer = threading.Timer(0.1, (tmp_path / "finish").touch)
        timer.start()
        try:
            for completed in handoff.await_boundary(tmp_path, queue, worker.pid, identity, 5):
                assert completed["batches"] == 1
                assert worker.wait(timeout=5) == 3
                assert (tmp_path / "admission-barrier-exit").exists()
                assert (tmp_path / "model-call-count").read_text() == "1"
                state = handoff.read(tmp_path / "review-state.private.json")
                assert state["sources"]["docs"] == {"visited": ["a"], "pending_batch": ["b"]}
        finally:
            timer.join()


@pytest.mark.skipif(sys.platform != "linux", reason="production process identity uses /proc")
def test_admission_lease_rejects_outstanding_native_request(tmp_path: Path) -> None:
    queue = tmp_path / "queue"
    pending = queue / "job" / "request"
    pending.mkdir(parents=True)
    handoff.save(pending / "state.json", {"state": "claimed"})
    with fake_worker(tmp_path) as worker:
        deadline = time.monotonic() + 5
        while not (tmp_path / "ready").exists():
            assert time.monotonic() < deadline
            time.sleep(0.01)
        identity = handoff.process(worker.pid)
        timer = threading.Timer(0.1, (tmp_path / "finish").touch)
        timer.start()
        try:
            with pytest.raises(ValueError, match="outstanding"):
                list(handoff.await_boundary(tmp_path, queue, worker.pid, identity, 5))
        finally:
            timer.join()
            worker.wait(timeout=5)
    with handoff.lease(queue / "orchestrator.lock"):
        pass


def test_lock_rejects_nonregular_or_linked_paths(tmp_path: Path) -> None:
    regular = tmp_path / "regular"
    regular.touch()
    with handoff.lease(regular), pytest.raises(BlockingIOError), handoff.lease(regular):
        pass
    linked = tmp_path / "linked"
    linked.symlink_to(regular)
    with pytest.raises(ValueError), handoff.lease(linked):
        pass
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    with pytest.raises(ValueError, match="regular"), handoff.lease(fifo):
        pass


@pytest.mark.parametrize(
    "saved",
    [
        {"batches": -1, "sources": {}},
        {"batches": 1, "sources": {"foreign": {"visited": []}}},
        {"batches": 1, "sources": {"docs": {"visited": ["docs:a", "docs:a"]}}},
        {"batches": 1, "sources": {"docs": {"visited": ["unknown"]}}},
        {"batches": 1, "sources": {"docs": {"visited": ["docs:a"], "pending_batch": ["docs:a"]}}},
        {"batches": 1, "sources": {"docs": {"visited": [], "pending_batch": ["unknown"]}}},
    ],
)
def test_invalid_saved_ledger_is_never_committed(saved: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        handoff.validate_ledger(manifest(), saved)


def test_original_manifest_recovery_after_atomic_replace(tmp_path: Path) -> None:
    before, after, previous = pair()
    receipt = handoff.transition(before, after, previous)
    handoff.save(tmp_path / "executor-transition-intent.private.json", receipt)
    handoff.save(tmp_path / "frozen-inputs.private.json", after)
    assert handoff.original_manifest(tmp_path, before[handoff.CONTEXT]) == before
    after["worker_root"] = "/unobserved"
    handoff.save(tmp_path / "frozen-inputs.private.json", after)
    with pytest.raises(ValueError, match="changed"):
        handoff.original_manifest(tmp_path, before[handoff.CONTEXT])


def test_commit_recovers_failure_between_intent_and_manifest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before, after, previous = pair()
    receipt = handoff.transition(before, after, previous)
    handoff.save(tmp_path / "frozen-inputs.private.json", before)
    original_save = handoff.save

    def interrupted(path: Path, value: dict[str, Any]) -> None:
        if path.name == "frozen-inputs.private.json":
            raise OSError("task-owned injected interruption")
        original_save(path, value)

    with monkeypatch.context() as patch:
        patch.setattr(handoff, "save", interrupted)
        with pytest.raises(OSError):
            handoff.commit_transition(tmp_path, after, receipt)
    assert handoff.read(tmp_path / "frozen-inputs.private.json") == before
    assert handoff.read(tmp_path / "executor-transition-intent.private.json") == receipt
    handoff.commit_transition(tmp_path, after, receipt)
    assert handoff.read(tmp_path / "frozen-inputs.private.json") == after


@pytest.mark.skipif(sys.platform != "linux", reason="production process identity uses /proc")
def test_normal_exit_is_accepted_before_parent_reaps_process() -> None:
    with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(.05)"]) as worker:
        identity = handoff.process(worker.pid)
        time.sleep(0.1)
        assert handoff.has_exited(worker.pid, identity)


@pytest.mark.skipif(sys.platform != "linux", reason="production process identity uses /proc")
def test_process_reuse_is_rejected_without_sending_a_signal() -> None:
    with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(.2)"]) as worker:
        identity = handoff.process(worker.pid)
        with pytest.raises(ValueError, match="identity changed"):
            handoff.has_exited(worker.pid, (identity[0], "unrelated-start"))
