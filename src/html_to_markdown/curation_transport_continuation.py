"""Continue one verified pre-inference curation failure without renewing its editor allowance."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from .content_inventory import atomic_private
from .curation import json_bytes
from .curation_existing_validation import _original, _write_once
from .curation_input_capacity import indexed_input, native_characters
from .curation_renewal import proposal_context
from .curation_renewal_review import review_request
from .curation_renewal_selection import _core
from .curation_source_proof import current_source_evidence
from .enrichment.analysis import sha
from .enrichment.contracts import EDITOR_MODEL, ResponseEvidence
from .enrichment.gates import request_hash
from .inference_queue import result

OWNER = "curation-initial-transport/1"


def capacity_failure(
    original: ResponseEvidence, native: ResponseEvidence, raw: dict[str, Any]
) -> None:
    """Only a typed native input rejection before any model output qualifies."""
    if (
        original != native
        or original.error is None
        or original.model != EDITOR_MODEL
        or original.reasoning != "high"
    ):
        raise ValueError("original curation transport is not a pre-inference capacity failure")
    if (
        original.response != {}
        or not isinstance(raw.get("returncode"), int)
        or isinstance(raw["returncode"], bool)
        or raw["returncode"] != 1
    ):
        raise ValueError("original curation transport is not a pre-inference capacity failure")
    if not isinstance(raw.get("stdout"), str) or not isinstance(raw.get("stderr"), str):
        raise ValueError("original native input rejection lacks complete raw text")
    match = re.search(r"data:\s*(\{.*\})\s*$", raw.get("stderr", ""))
    if not match:
        raise ValueError("original native input rejection evidence is unavailable")
    details = json.loads(match.group(1))
    if (
        details.get("input_error_code") != "input_too_large"
        or details.get("max_chars") != 1048576
        or not isinstance(details.get("actual_chars"), int)
        or details["actual_chars"] <= 1048576
        or details["actual_chars"] != native_characters(original.request)
    ):
        raise ValueError("original native rejection is not the qualified character limit")
    events = [json.loads(line) for line in raw.get("stdout", "").splitlines() if line.strip()]
    if not events or any(
        not isinstance(event, dict) or event.get("type") != "thread.started" for event in events
    ):
        raise ValueError("native model activity or unknown output prevents an initial continuation")


def _native_original(
    queue: Path, job: str, editor: ResponseEvidence
) -> tuple[dict[str, Any], dict[str, str]]:
    if job.split("/", 1)[0] != editor.request_sha256:
        raise ValueError("native job addresses a different original editor request")
    native = result(queue, job)
    if native is None:
        raise ValueError("original native receipt is not terminal and verified")
    directory = queue / job
    receipt_path = directory / "receipt.json"
    receipt = json.loads(receipt_path.read_bytes())
    archive = receipt["archive_sha256"]
    state = json.loads((directory / "state.json").read_bytes())
    if (
        not isinstance(archive, str)
        or not re.fullmatch(r"[0-9a-f]{64}", archive)
        or (state.get("payload") != "uploads/" + archive)
    ):
        raise ValueError("original native upload custody changed")
    upload = directory / "uploads" / archive
    paths = [
        name
        for name in receipt["evidence_file_sha256"]
        if re.fullmatch(r"journal/" + editor.request_sha256 + r"\.completed-[0-9]{3}\.json", name)
    ]
    if len(paths) != 1:
        raise ValueError("initial transport requires exactly one preserved native attempt")
    completed = upload / paths[0]
    raw_bytes = completed.read_bytes()
    if sha(raw_bytes) != receipt["evidence_file_sha256"][paths[0]]:
        raise ValueError("original native completed checkpoint changed")
    checkpoint = json.loads(raw_bytes)
    request_file = upload / "journal" / (editor.request_sha256 + ".request.json")
    attempt_file = upload / paths[0].replace(".completed-", ".attempt-")
    attempt = json.loads(attempt_file.read_bytes())
    if checkpoint["evidence"] != editor.model_dump(mode="json", exclude={"request"}) or (
        checkpoint["request_file_sha256"] != sha(request_file.read_bytes())
        or attempt["evidence"] != editor.model_dump(mode="json")
        or attempt["raw"] != checkpoint["raw"]
    ):
        raise ValueError("original native raw attempt addresses a different editor request")
    raw = checkpoint["raw"]
    capacity_failure(editor, native, raw)
    return raw, {
        "receipt_sha256": sha(receipt_path.read_bytes()),
        "completed_sha256": sha(raw_bytes),
    }


def _link_once(original: Path, destination: Path) -> None:
    if destination.is_symlink() or any(path.is_symlink() for path in destination.parents):
        raise ValueError("unsafe linked continuation input")
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if destination.exists():
        if destination.read_bytes() != original.read_bytes():
            raise ValueError("continuation complete source input changed")
        return
    os.link(original, destination)


def _preserved_state(state: dict[str, Any], origin: dict[str, Any]) -> None:
    if (
        state.get("selected_initial_transport") != origin
        or not isinstance(state.get("attempt"), int)
        or isinstance(state["attempt"], bool)
        or not 0 <= state["attempt"] <= 3
    ):
        raise ValueError("continued initial editor ledger changed or is unavailable")
    if (
        not isinstance(state.get("feedback"), list)
        or any(not isinstance(value, str) for value in state["feedback"])
        or state.get("status") not in {"queued", "independently_validated"}
    ):
        raise ValueError("continued initial editor ledger changed or is unavailable")


def _history_budget(target: Path, state: dict[str, Any]) -> None:
    """Completed corrections and feedback cannot be reset by replacing a state file."""
    attempts = [
        int(path.name.removeprefix("attempt-")) for path in target.glob("attempt-[0-9][0-9][0-9]")
    ]
    if attempts and max(attempts) > state["attempt"]:
        raise ValueError("continued editor attempt counter was reset")
    for path in (target / "history").glob("*.json"):
        raw = path.read_bytes()
        if path.is_symlink() or path.parent.is_symlink() or sha(raw) != path.stem:
            raise ValueError("continued editor history custody changed")
        previous = json.loads(raw)
        if not isinstance(previous, dict):
            raise ValueError("invalid continued editor history")
        if "attempt" not in previous or "feedback" not in previous:
            continue
        _preserved_state(previous, state["selected_initial_transport"])
        if (
            previous["attempt"] > state["attempt"]
            or state["feedback"][: len(previous["feedback"])] != previous["feedback"]
        ):
            raise ValueError("continued editor correction or feedback ledger was reset")


def _census_history(
    output: Path, context: dict[str, Any], current: dict[str, Any], original: Path, target: Path
) -> None:
    """A stronger unchanged-source history cannot be replaced by an initial transport."""
    for path in sorted(output.glob("*/context.json")):
        observed = json.loads(path.read_bytes())
        if _core(observed) not in (_core(context), _core(current)):
            continue
        if (
            path.is_symlink()
            or path.parent.is_symlink()
            or sha(json_bytes({k: v for k, v in observed.items() if k != "binding_sha256"}))
            != path.parent.name
        ):
            raise ValueError("unchanged-source curation history custody changed")
        if path.parent not in {original, target} and (
            (path.parent / "state.json").exists() or any(path.parent.glob("attempt-*/editor.json"))
        ):
            raise ValueError("stronger unchanged-source editor history requires separate selection")


def _reserve_current(
    output: Path,
    current: dict[str, Any],
    origin: dict[str, Any],
    *,
    visual: list[dict[str, Any]],
    queue: Path,
) -> tuple[Path, bytes]:
    """Persist one immutable reservation and detect deleted completed checkpoints."""
    target = output / current["binding_sha256"]
    ledger_path = output / "transport-continuations" / (origin["original_binding_sha256"] + ".json")
    ready_path = ledger_path.with_suffix(".ready")
    if ledger_path.is_symlink() or ledger_path.parent.is_symlink() or ready_path.is_symlink():
        raise ValueError("unsafe initial transport reservation")
    reserved = {
        "owner": OWNER,
        "purpose": "preserve the original initial iteration and all corrections",
        "release_condition": "current curation/corpus acceptance and original audit retention",
        "origin": origin,
        "current_binding_sha256": current["binding_sha256"],
    }
    if ledger_path.exists():
        ledger = json.loads(ledger_path.read_bytes())
        if ledger != reserved:
            raise ValueError("initial transport continuation reservation changed")
        if ready_path.exists() and not (target / "state.json").is_file():
            raise ValueError("reserved continued editor ledger was deleted; no allowance reset")
        if not ready_path.exists() and any(target.glob("attempt-*")):
            raise ValueError("prepared continuation checkpoint was deleted")
    else:
        if ready_path.exists() or (target / "state.json").exists() or any(target.glob("attempt-*")):
            raise ValueError("continued editor reservation is unavailable")
        current_request = review_request(current, visual)
        if any((queue / request_hash(current_request)).glob("*/state.json")):
            raise ValueError("continued native transport exists without its original reservation")
        atomic_private(ledger_path, json_bytes(reserved))
    ready_bytes = sha(json_bytes(reserved)).encode("ascii") + b"\n"
    if ready_path.exists() and ready_path.read_bytes() != ready_bytes:
        raise ValueError("prepared continuation checkpoint changed")
    return ready_path, ready_bytes


# Keep complete original, current, custody and externally reserved ledger checks together.
# pylint: disable-next=too-many-locals
def prepare_transport_continuation(
    output: Path, original_pin: str, queue: Path, job: str
) -> dict[str, Any]:
    for root in (output, queue):
        if root.is_symlink() or any(path.is_symlink() for path in root.parents):
            raise ValueError("unsafe initial transport root")
    original, context, state = _original(output, original_pin)
    if (
        state.get("attempt") != 0
        or state.get("feedback") != []
        or (state.get("status") != "queued" or state.get("retryable") is not True)
    ):
        raise ValueError("only an unchanged unfinished initial editor transport may continue")
    editors = list(original.glob("attempt-*/editor.json"))
    if (
        len(editors) != 1
        or editors[0].parent.name != "attempt-000"
        or any(original.glob("attempt-*/history/*.json"))
        or any(original.glob("attempt-*/candidate.json"))
        or any(original.glob("attempt-*/validator.json"))
    ):
        raise ValueError("stronger or completed original editor history prevents continuation")
    editor_raw = editors[0].read_bytes()
    editor = ResponseEvidence.model_validate_json(editor_raw)
    visual = json.loads((original / "visual.json").read_bytes())
    expected = review_request(context, visual, legacy_capacity=not indexed_input(editor.request))
    if editor.request != expected or editor.request_sha256 != request_hash(expected):
        raise ValueError("original initial editor request uses different complete inputs")
    _, native_pins = _native_original(queue, job, editor)
    origin = {
        "version": OWNER,
        "original_binding_sha256": original_pin,
        "original_context_sha256": sha((original / "context.json").read_bytes()),
        "original_state_sha256": sha((original / "state.json").read_bytes()),
        "original_editor_sha256": sha(editor_raw),
        "original_request_sha256": editor.request_sha256,
        "native_job": job,
        **native_pins,
        "original_attempt": 0,
        "original_feedback": [],
        "additional_editor_corrections": 0,
        "new_logical_editor_iterations": 0,
        "selection_controller_sha256": sha(Path(__file__).read_bytes()),
    }
    current = proposal_context(
        context["metadata"],
        context["body"],
        context["media"],
        context["source_files_sha256"],
        context["policy_sha256"],
        {**current_source_evidence(output, context), "selected_initial_transport": origin},
    )
    target = output / current["binding_sha256"]
    _census_history(output, context, current, original, target)
    ready_path, ready_bytes = _reserve_current(output, current, origin, visual=visual, queue=queue)
    _write_once(target / "context.json", json_bytes(current))
    _write_once(target / "visual.json", (original / "visual.json").read_bytes())
    for path in sorted((original / "inputs").rglob("*")):
        if path.is_file():
            _link_once(path, target / "inputs" / path.relative_to(original / "inputs"))
    state_path = target / "state.json"
    if state_path.exists():
        continued = json.loads(state_path.read_bytes())
        _preserved_state(continued, origin)
        _history_budget(target, continued)
    else:
        if any(target.glob("attempt-*")):
            raise ValueError("continued editor attempts have no preserved ledger")
        continued = {**state, "selected_initial_transport": origin}
        _preserved_state(continued, origin)
        _write_once(state_path, json_bytes(continued))
    if (
        sha((original / "context.json").read_bytes()) != origin["original_context_sha256"]
        or sha((original / "state.json").read_bytes()) != origin["original_state_sha256"]
        or sha(editors[0].read_bytes()) != origin["original_editor_sha256"]
    ):
        raise ValueError("original initial editor custody changed during preparation")
    _original(output, original_pin)
    _write_once(ready_path, ready_bytes)
    return {
        "identity": current["identity"],
        "binding_sha256": current["binding_sha256"],
        "selected_initial_transport": origin,
        "original_iteration_continued": True,
        "additional_editor_corrections": 0,
        "publication_approved": False,
    }


def verify_transport_context(output: Path, context: dict[str, Any]) -> None:
    """Model execution and replay both reverify the actual original reservation and ledger."""
    origin = context.get("evidence", {}).get("selected_initial_transport")
    if not origin:
        return
    queue = Path(os.environ.get("HTML_TO_MARKDOWN_INFERENCE_QUEUE", ""))
    if not queue.is_absolute():
        raise ValueError("initial continuation needs its verified native queue")
    prepared = prepare_transport_continuation(
        output, origin["original_binding_sha256"], queue, origin["native_job"]
    )
    if prepared["binding_sha256"] != context["binding_sha256"]:
        raise ValueError("continued editor context changed")
