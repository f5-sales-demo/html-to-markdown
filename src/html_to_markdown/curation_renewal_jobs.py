"""Resumable private curation attempts; complete validated requests replay offline."""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .content_inventory import atomic_private
from .curation import json_bytes
from .curation_existing_validation import validate_existing_curation
from .curation_input_capacity import request_payload
from .curation_model_evidence import execute as _execute
from .curation_model_evidence import save as _save
from .curation_renewal import Proposal, compile_proposal, proposal_context
from .curation_renewal_media import candidate_visuals, source_media
from .curation_renewal_review import (
    RenewalValidation,
    ReviewCapacityRequired,
    review_request,
    verify_validation,
)
from .curation_section_validation import IncompleteValidation, validate_sections
from .curation_transport_continuation import verify_transport_context
from .enrichment.clients import client_for_host
from .enrichment.codex_client import CodexClient
from .enrichment.contracts import EDITOR_MODEL, VALIDATOR_MODEL, ResponseEvidence
from .enrichment.gates import request_hash
from .errors import TransportFailure
from .media_observation_jobs import RequestExecutor
from .reference_repair_review import validate_reference_repair
from .source_boundary_review import parse_source_response as parse_response
from .source_boundary_review import source_logical_request

__all__ = ["TransportFailure", "review_batch", "run_renewal", "replay_renewal", "_execute", "_save"]


def review_batch(
    output: Path, inventory: dict[str, Any], phase: str, journal: Path
) -> dict[str, Any]:
    """Progress independent documents while failed prerequisites stay visible."""
    if phase not in {"all", "replay"}:
        raise ValueError("renewal batch phase must be all or replay")
    ready = any("context_path" in item for item in inventory["documents"])
    client = (
        client_for_host(journal, concurrency=4, local_client=CodexClient)
        if phase == "all" and ready
        else None
    )

    def review_item(item: dict[str, Any]) -> dict[str, Any]:
        result = {"identity": item["identity"], "disposition": "queued"}
        if "context_path" not in item:
            return {**result, "reason": item.get("reason", "source_review_prerequisite_failed")}
        try:
            pin = item["binding_sha256"]
            if not re.fullmatch(r"[0-9a-f]{64}", pin):
                raise ValueError("unsafe renewal input identity")
            for key, filename in [("context_path", "context.json"), ("visual_path", "visual.json")]:
                if (
                    item[key] != pin + "/" + filename
                    or (output / item[key]).is_symlink()
                    or (output / pin).is_symlink()
                ):
                    raise ValueError("unsafe renewal input path")
            context = json.loads((output / item["context_path"]).read_bytes())
            visual = json.loads((output / item["visual_path"]).read_bytes())
            if client is None or context.get("evidence", {}).get("selected_existing_proposal"):
                replay_renewal(context, visual, output)
            else:
                run_renewal(context, visual, output, client)
            return {
                **result,
                "disposition": "independently_validated",
                "planner_validation_required": True,
            }
        except (ValueError, KeyError, OSError) as failure:
            return {
                **result,
                "reason": "renewal_review_failed",
                "error_class": type(failure).__name__,
            }

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            documents = list(pool.map(review_item, inventory["documents"]))
    finally:
        if client is not None:
            client.close()
    result = {
        "documents": documents,
        "independently_validated": sum(
            d["disposition"] == "independently_validated" for d in documents
        ),
        "exceptions": sum(d["disposition"] == "queued" for d in documents),
        "planner_validation_required": True,
        "phase": phase,
    }
    atomic_private(output / "renewal-report.json", json_bytes(result))
    return result


def _directory(context: dict[str, Any], output: Path, *, create: bool = True) -> Path:
    if not re.fullmatch(r"[0-9a-f]{64}", str(context.get("binding_sha256", ""))):
        raise ValueError("unsafe curation renewal binding identity")
    expected = proposal_context(
        context["metadata"],
        context["body"],
        context["media"],
        context["source_files_sha256"],
        context["policy_sha256"],
        context.get("evidence"),
    )
    if expected != context:
        raise ValueError("stale curation renewal context")
    directory = output / str(context["binding_sha256"])
    if create:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    elif not directory.is_dir():
        raise ValueError("curation renewal has no preserved review directory")
    path = directory / "context.json"
    if path.exists() and path.read_bytes() != json_bytes(context):
        raise ValueError("changed curation renewal context at an existing binding")
    if create:
        atomic_private(path, json_bytes(context))
    verify_transport_context(output, context)
    return directory


def replay_renewal(
    context: dict[str, Any], visual: list[dict[str, Any]], output: Path
) -> dict[str, Any]:
    directory = _directory(context, output, create=False)
    if context.get("evidence", {}).get("source_disposition_kind") == "source_relevance_exclusion":
        # pylint: disable-next=import-outside-toplevel
        from .baseline_dispositions import (
            replay_exclusion,  # pylint: disable=import-outside-toplevel
        )

        return replay_exclusion(context, output)
    state = json.loads((directory / "state.json").read_bytes())
    if state["status"] != "independently_validated":
        raise ValueError("curation renewal has no complete independent validation")
    if repair := state.get("source_reference_repair"):
        selected = validate_reference_repair(output, repair["binding_sha256"])
        if selected["binding_sha256"] != context["binding_sha256"] or (
            (directory / "validated.json").read_bytes() != json_bytes(selected)
        ):
            raise ValueError("source-reference repair curation replay changed")
        return selected
    if origin := state.get("selected_existing_proposal"):
        selected = validate_existing_curation(
            output, origin["original_binding_sha256"], origin["original_attempt"]
        )
        if selected["binding_sha256"] != context["binding_sha256"] or (
            (directory / "validated.json").read_bytes() != json_bytes(selected)
        ):
            raise ValueError("selected existing curation replay changed")
        return selected
    attempt = directory / f"attempt-{state['attempt']:03d}"
    editor = ResponseEvidence.model_validate_json((attempt / "editor.json").read_bytes())
    legacy_masks = (
        "Retirement mask scope version 2:" not in source_logical_request(editor)["instructions"]
    )
    editor_body = review_request(
        context, visual, feedback=state["feedback"], legacy_masks=legacy_masks
    )
    proposal = parse_response(
        editor,
        Proposal,
        EDITOR_MODEL,
        request_hash(editor_body),
    )
    raw_media = (
        source_media(context, directory)
        if any(t.masks for topic in proposal.topics for t in topic.media)
        else {}
    )
    candidate = compile_proposal(context, proposal.model_dump(exclude_unset=True), raw_media)
    validation_body = review_request(
        context,
        visual + candidate_visuals(candidate, raw_media),
        candidate,
        state["feedback"],
        legacy_masks=legacy_masks,
    )
    sectioned = None
    if (attempt / "section-validation").is_dir():
        sectioned = validate_sections(validation_body, attempt / "section-validation")
        validation = RenewalValidation.model_validate(sectioned["validation"])
    else:
        validation = parse_response(
            ResponseEvidence.model_validate_json((attempt / "validator.json").read_bytes()),
            RenewalValidation,
            VALIDATOR_MODEL,
            request_hash(validation_body),
        )
    verify_validation(context, candidate, validation.model_dump())
    result = {
        "identity": context["identity"],
        "binding_sha256": context["binding_sha256"],
        "candidate": candidate,
        "preservation": validation.model_dump(),
        "independently_validated": True,
        "planner_validation_required": True,
        "editor_request_sha256": request_hash(editor_body),
        "validator_request_sha256": request_hash(validation_body),
    }
    if sectioned is not None:
        result["section_validation"] = sectioned
    if (directory / "validated.json").read_bytes() != json_bytes(result):
        raise ValueError("curation renewal replay result changed")
    return result


def _candidate_validation(
    body: dict[str, Any], attempt: Path, client: RequestExecutor
) -> tuple[RenewalValidation, dict[str, Any] | None, list[ResponseEvidence]]:
    payload = request_payload(body)
    if sum(b["kind"] not in {"section", "heading", "hr"} for b in payload["blocks"]) > 96:
        sectioned = validate_sections(body, attempt / "section-validation", client)
        return RenewalValidation.model_validate(sectioned["validation"]), sectioned, []
    evidence = _execute(attempt / "validator.json", body, client)
    value = parse_response(evidence, RenewalValidation, VALIDATOR_MODEL, request_hash(body))
    return value, None, [evidence]


# A bounded attempt preserves complete editor and independent validator evidence.
# pylint: disable-next=too-many-locals
def run_renewal(
    context: dict[str, Any],
    visual: list[dict[str, Any]],
    output: Path,
    client: RequestExecutor,
) -> dict[str, Any]:
    directory = _directory(context, output)
    if context.get("evidence", {}).get("source_disposition_kind") == "source_relevance_exclusion":
        return replay_renewal(context, visual, output)
    state_path = directory / "state.json"
    state: dict[str, Any] = (
        json.loads(state_path.read_bytes())
        if state_path.exists()
        else {"attempt": 0, "feedback": [], "status": "queued"}
    )
    if state["status"] == "independently_validated":
        return replay_renewal(context, visual, output)
    while state["attempt"] < 3:
        attempt = directory / f"attempt-{state['attempt']:03d}"
        attempt.mkdir(mode=0o700, exist_ok=True)
        evidence = []
        proposal = None
        validation = None
        sectioned = None
        try:
            editor_body = review_request(
                context, visual, feedback=state["feedback"], legacy_masks=False
            )
            editor = _execute(attempt / "editor.json", editor_body, client)
            evidence.append(editor)
            proposal = parse_response(editor, Proposal, EDITOR_MODEL, request_hash(editor_body))
            raw_media = (
                source_media(context, directory)
                if any(t.masks for topic in proposal.topics for t in topic.media)
                else {}
            )
            candidate = compile_proposal(
                context, proposal.model_dump(exclude_unset=True), raw_media
            )
            _save(attempt / "candidate.json", candidate)
            validator_body = review_request(
                context,
                visual + candidate_visuals(candidate, raw_media),
                candidate,
                state["feedback"],
                legacy_masks=False,
            )
            validation, sectioned, checked = _candidate_validation(validator_body, attempt, client)
            evidence.extend(checked)
            verify_validation(context, candidate, validation.model_dump())
        except IncompleteValidation as failure:
            _save(attempt / "failure.json", {"error": str(failure)})
            state.update(status="queued", retryable=True)
            _save(state_path, state)
            raise
        except ReviewCapacityRequired as failure:
            _save(attempt / "failure.json", {"error": str(failure)})
            state.update(status="queued", retryable=False)
            _save(state_path, state)
            raise
        except TransportFailure:
            state.update(status="queued", retryable=True)
            _save(state_path, state)
            raise
        except ValueError as failure:
            _save(attempt / "failure.json", {"error": str(failure)})
            invalidator = getattr(client, "invalidate", None)
            if invalidator is not None:
                for response in evidence:
                    invalidator(response)
            details = proposal.unresolved if proposal is not None else []
            if validation is not None:
                details = [*details, *validation.failures, *validation.unresolved]
            state["feedback"] = [*state["feedback"], str(failure), *details]
            state.update(attempt=state["attempt"] + 1, status="queued", retryable=False)
            _save(state_path, state)
            continue
        result = {
            "identity": context["identity"],
            "binding_sha256": context["binding_sha256"],
            "candidate": candidate,
            "preservation": validation.model_dump(),
            "independently_validated": True,
            "planner_validation_required": True,
            "editor_request_sha256": request_hash(editor_body),
            "validator_request_sha256": request_hash(validator_body),
        }
        if sectioned is not None:
            result["section_validation"] = sectioned
        _save(directory / "validated.json", result)
        state.update(status="independently_validated", retryable=False)
        _save(state_path, state)
        return replay_renewal(context, visual, output)
    raise ValueError("curation renewal exhausted two corrected proposals; exception remains queued")
