"""An initial native capacity failure can continue without changing original budgets."""

import copy
import json

import pytest
import test_curation_structural_projection as fixtures

from html_to_markdown.curation import json_bytes, load_curation_policy
from html_to_markdown.curation_input_capacity import native_characters
from html_to_markdown.curation_renewal import proposal_context
from html_to_markdown.curation_renewal_review import review_request
from html_to_markdown.curation_renewal_selection import select_renewal_context
from html_to_markdown.curation_transport_continuation import (
    _history_budget,
    _link_once,
    capacity_failure,
    prepare_transport_continuation,
    verify_transport_context,
)
from html_to_markdown.enrichment.analysis import sha
from html_to_markdown.enrichment.contracts import ResponseEvidence
from html_to_markdown.enrichment.gates import request_hash


def preserved(tmp_path, monkeypatch):
    output = tmp_path / "curation"
    queue = tmp_path / "queue"
    queue.mkdir()
    source, _ = fixtures.prepared("# Current\n\nKeep port 8443.\n")
    article = b"# Current\n\nKeep port 8443.\n"
    name = "articles/content/my-f5-com/K000123456/index.md"
    source = proposal_context(
        source["metadata"],
        source["body"],
        {},
        sha(json_bytes({name: sha(article)})),
        load_curation_policy().sha256,
        {"first": "complete observation " * 40000, "second": "complete observation " * 40000},
    )
    source["controller_sha256"] = "d" * 64
    source["binding_sha256"] = sha(
        json_bytes({k: v for k, v in source.items() if k != "binding_sha256"})
    )
    directory = output / source["binding_sha256"]
    path = directory / "inputs" / name
    path.parent.mkdir(parents=True)
    path.write_bytes(article)
    (directory / "context.json").write_bytes(json_bytes(source))
    (directory / "visual.json").write_bytes(b"[]\n")
    state = {"attempt": 0, "feedback": [], "status": "queued", "retryable": True}
    (directory / "state.json").write_bytes(json_bytes(state))
    body = review_request(source, [], legacy_capacity=True)
    editor = ResponseEvidence(
        request_sha256=request_hash(body),
        response_sha256=sha("{}"),
        model=body["model"],
        reasoning="high",
        prompt_version="curation-renewal/1",
        request=body,
        response={},
        error="Codex incomplete or failed response: ",
        transport="codex_litellm",
        runtime_version="codex-cli 0.172.0",
    )
    attempt = directory / "attempt-000"
    attempt.mkdir()
    (attempt / "editor.json").write_bytes(json_bytes(editor.model_dump(mode="json")))
    raw = {
        "returncode": 1,
        "stdout": '{"type":"thread.started","thread_id":"test"}\n',
        "stderr": "Error: turn/start failed, data: "
        + json.dumps(
            {
                "input_error_code": "input_too_large",
                "max_chars": 1048576,
                "actual_chars": native_characters(body),
            }
        ),
    }
    monkeypatch.setattr(
        "html_to_markdown.curation_transport_continuation._native_original",
        lambda *_: (raw, {"receipt_sha256": "a" * 64, "completed_sha256": "b" * 64}),
    )
    return output, queue, source, editor, raw


def prepare(tmp_path, monkeypatch):
    output, queue, source, editor, raw = preserved(tmp_path, monkeypatch)
    result = prepare_transport_continuation(
        output, source["binding_sha256"], queue, editor.request_sha256 + "/000001"
    )
    return output, queue, source, editor, raw, result


def test_actual_typed_rejection_before_inference_is_required(tmp_path, monkeypatch):
    _, _, _, editor, raw = preserved(tmp_path, monkeypatch)
    capacity_failure(editor, editor, raw)
    changed = copy.deepcopy(raw)
    changed["stdout"] += '{"type":"turn.started"}\n'
    with pytest.raises(ValueError, match="model activity"):
        capacity_failure(editor, editor, changed)


@pytest.mark.parametrize("change", ["quota", "small", "wrong_count", "success", "boolean"])
def test_other_native_results_cannot_grant_initial_continuation(tmp_path, monkeypatch, change):
    _, _, _, editor, raw = preserved(tmp_path, monkeypatch)
    altered = copy.deepcopy(raw)
    details = json.loads(altered["stderr"].split("data: ", 1)[1])
    if change == "quota":
        details["input_error_code"] = "insufficient_quota"
    elif change == "small":
        details["actual_chars"] = 1
    elif change == "wrong_count":
        details["actual_chars"] += 1
    elif change == "success":
        altered["returncode"] = 0
    else:
        altered["returncode"] = True
    altered["stderr"] = "Error: data: " + json.dumps(details)
    with pytest.raises(ValueError):
        capacity_failure(editor, editor, altered)


def test_prepare_preserves_originals_and_uses_shared_immutable_input_bytes(tmp_path, monkeypatch):
    output, queue, source, editor, _ = preserved(tmp_path, monkeypatch)
    original = output / source["binding_sha256"]
    before = {p.relative_to(original): p.read_bytes() for p in original.rglob("*") if p.is_file()}
    result = prepare_transport_continuation(
        output, source["binding_sha256"], queue, editor.request_sha256 + "/000001"
    )
    target = output / result["binding_sha256"]
    after = json.loads((target / "state.json").read_bytes())
    assert after["attempt"] == 0 and after["feedback"] == []
    assert result["additional_editor_corrections"] == 0
    assert not result["publication_approved"]
    assert before == {
        p.relative_to(original): p.read_bytes() for p in original.rglob("*") if p.is_file()
    }
    original_input = next((original / "inputs").rglob("index.md"))
    current_input = next((target / "inputs").rglob("index.md"))
    assert original_input.stat().st_ino == current_input.stat().st_ino
    current = json.loads((target / "context.json").read_bytes())
    base = proposal_context(
        source["metadata"],
        source["body"],
        source["media"],
        source["source_files_sha256"],
        source["policy_sha256"],
        source["evidence"],
    )
    assert select_renewal_context(base, output) == current
    monkeypatch.setenv("HTML_TO_MARKDOWN_INFERENCE_QUEUE", str(queue))
    verify_transport_context(output, current)


@pytest.mark.parametrize("marker", ["state", "reservation", "ready"])
def test_deleted_checkpoint_never_resets_an_editor_allowance(tmp_path, monkeypatch, marker):
    output, queue, source, editor, _, result = prepare(tmp_path, monkeypatch)
    target = output / result["binding_sha256"]
    if marker == "state":
        (target / "state.json").unlink()
    elif marker == "reservation":
        (output / "transport-continuations" / (source["binding_sha256"] + ".json")).unlink()
    else:
        (target / "attempt-000").mkdir()
        (output / "transport-continuations" / (source["binding_sha256"] + ".ready")).unlink()
    with pytest.raises(ValueError):
        prepare_transport_continuation(
            output, source["binding_sha256"], queue, editor.request_sha256 + "/000001"
        )


def test_lowered_attempt_counter_and_removed_feedback_are_rejected(tmp_path, monkeypatch):
    output, _, _, _, _, result = prepare(tmp_path, monkeypatch)
    target = output / result["binding_sha256"]
    state = json.loads((target / "state.json").read_bytes())
    (target / "attempt-001").mkdir()
    with pytest.raises(ValueError, match="counter was reset"):
        _history_budget(target, state)
    (target / "attempt-001").rmdir()
    old = {**state, "attempt": 1, "feedback": ["preserve the complete source"]}
    history = target / "history"
    history.mkdir()
    raw = json_bytes(old)
    (history / (sha(raw) + ".json")).write_bytes(raw)
    state["attempt"] = 1
    with pytest.raises(ValueError, match="feedback ledger was reset"):
        _history_budget(target, state)


def test_semantically_failed_original_or_completed_candidate_cannot_continue(tmp_path, monkeypatch):
    output, queue, source, editor, _ = preserved(tmp_path, monkeypatch)
    original = output / source["binding_sha256"]
    state = json.loads((original / "state.json").read_bytes())
    state.update(attempt=2, feedback=["actual preservation failure"])
    (original / "state.json").write_bytes(json_bytes(state))
    with pytest.raises(ValueError, match="unfinished initial"):
        prepare_transport_continuation(
            output, source["binding_sha256"], queue, editor.request_sha256 + "/000001"
        )

    state.update(attempt=0, feedback=[])
    (original / "state.json").write_bytes(json_bytes(state))
    (original / "attempt-000" / "candidate.json").write_text("{}")
    with pytest.raises(ValueError, match="completed original"):
        prepare_transport_continuation(
            output, source["binding_sha256"], queue, editor.request_sha256 + "/000001"
        )


def test_stronger_unchanged_source_history_prevents_initial_continuation(tmp_path, monkeypatch):
    output, queue, source, editor, _ = preserved(tmp_path, monkeypatch)
    stronger = copy.deepcopy(source)
    stronger["controller_sha256"] = "e" * 64
    stronger["binding_sha256"] = sha(
        json_bytes({key: value for key, value in stronger.items() if key != "binding_sha256"})
    )
    directory = output / stronger["binding_sha256"]
    directory.mkdir()
    (directory / "context.json").write_bytes(json_bytes(stronger))
    (directory / "state.json").write_bytes(
        json_bytes({"attempt": 2, "feedback": ["preservation failure"], "status": "queued"})
    )
    with pytest.raises(ValueError, match="stronger unchanged-source"):
        prepare_transport_continuation(
            output, source["binding_sha256"], queue, editor.request_sha256 + "/000001"
        )


def test_changed_original_source_bytes_prevent_continuation(tmp_path, monkeypatch):
    output, queue, source, editor, _ = preserved(tmp_path, monkeypatch)
    article = next((output / source["binding_sha256"] / "inputs").rglob("index.md"))
    article.write_bytes(b"changed source")
    with pytest.raises(ValueError, match="input files changed"):
        prepare_transport_continuation(
            output, source["binding_sha256"], queue, editor.request_sha256 + "/000001"
        )


def test_preparation_crash_resumes_same_reservation_before_any_model_request(tmp_path, monkeypatch):
    output, queue, source, editor, _ = preserved(tmp_path, monkeypatch)

    def storage_failure(*_):
        raise OSError("storage unavailable")

    monkeypatch.setattr(
        "html_to_markdown.curation_transport_continuation._link_once", storage_failure
    )
    with pytest.raises(OSError):
        prepare_transport_continuation(
            output, source["binding_sha256"], queue, editor.request_sha256 + "/000001"
        )
    ledger = output / "transport-continuations" / (source["binding_sha256"] + ".json")
    reserved = ledger.read_bytes()
    monkeypatch.setattr("html_to_markdown.curation_transport_continuation._link_once", _link_once)
    result = prepare_transport_continuation(
        output, source["binding_sha256"], queue, editor.request_sha256 + "/000001"
    )
    assert ledger.read_bytes() == reserved
    assert result["additional_editor_corrections"] == 0
    assert (
        json.loads((output / result["binding_sha256"] / "state.json").read_bytes())["attempt"] == 0
    )
