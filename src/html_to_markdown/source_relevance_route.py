"""Bound full admission to an unchanged independent relevant-source decision."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import Field

from .content_inventory import atomic_private
from .curation import json_bytes
from .enrichment.analysis import sha
from .enrichment.contracts import ResponseEvidence, StrictModel
from .source_boundary_review import source_logical_request
from .source_exclusion import (
    PHASE,
    FullSourceAdmissionRequired,
    exclusion_request,
    privacy_history,
    review_exclusion,
    validate_exclusion,
)
from .source_model_policy_replay import replay_request
from .source_review import RelevanceDecision

KEY = "full_source_relevance"
MAX_HISTORY_BYTES = 64 * 1024 * 1024


class HistoryReference(StrictModel):
    path: str = Field(pattern=r"^relevance-routing/[0-9a-f]{64}\.json$")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class RelevanceRoute(StrictModel):
    schema_version: int = Field(strict=True, ge=1, le=1)
    source_binding_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    relevance_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    evidence_request_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    evidence_response_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    private_history: HistoryReference


def history_path(output: Path, reference: HistoryReference) -> Path:
    from .source_delivery import reject_linked_path  # pylint: disable=import-outside-toplevel

    if reference.path != "relevance-routing/" + reference.sha256 + ".json":
        raise ValueError("independent relevance history path changed")
    path = output / reference.path
    reject_linked_path(path)
    return path


def read_history(output: Path, reference: HistoryReference) -> tuple[bytes, dict[str, Any]]:
    if reference.path != "relevance-routing/" + reference.sha256 + ".json":
        raise ValueError("independent relevance history path changed")
    path = history_path(output, reference)
    if path.stat().st_size > MAX_HISTORY_BYTES:
        raise ValueError("independent relevance history exceeds metadata bound")
    raw = path.read_bytes()
    if sha(raw) != reference.sha256:
        raise ValueError("independent relevance privacy history changed")
    value = json.loads(raw)
    if not isinstance(value, dict) or not isinstance(value.get("phases"), dict):
        raise ValueError("invalid independent relevance privacy history")
    return raw, value


def copy_relevance_history(output: Path, destination: Path, saved: dict[str, Any]) -> None:
    if KEY in saved:
        proof = RelevanceRoute.model_validate(saved[KEY])
        raw, _ = read_history(output, proof.private_history)
        atomic_private(destination / proof.private_history.path, raw)


def check_privacy_history(previous: dict[str, Any], current: dict[str, Any]) -> None:
    old_feedback, feedback = (
        previous.get("privacy_feedback", []),
        current.get("privacy_feedback", []),
    )
    if (
        not isinstance(old_feedback, list)
        or not isinstance(feedback, list)
        or feedback[: len(old_feedback)] != old_feedback
    ):
        raise ValueError("independent relevance cannot weaken original privacy feedback")
    if previous.get("privacy_exhausted") and not current.get("privacy_exhausted"):
        raise ValueError("independent relevance cannot reset exhausted privacy")


# Keep exact critic replay, history custody and the existing source route in one scope.
# pylint: disable-next=too-many-arguments,too-many-locals


def route_relevance(
    saved: dict[str, Any],
    context: dict[str, Any],
    visual: list[dict[str, Any]],
    relevance: RelevanceDecision,
    output: Path,
    record: Path,
    client: Any,
) -> dict[str, Any] | None:
    if KEY not in saved:
        try:
            return review_exclusion(saved, context, visual, relevance, output, record, client)
        except FullSourceAdmissionRequired:
            history = json_bytes(privacy_history(saved))
            reference = HistoryReference(
                path="relevance-routing/" + sha(history) + ".json", sha256=sha(history)
            )
            target = history_path(output, reference)
            if target.exists():
                read_history(output, reference)
            else:
                atomic_private(target, history)
            evidence = ResponseEvidence.model_validate(saved["phases"][PHASE])
            proof = RelevanceRoute(
                schema_version=1,
                source_binding_sha256=context["binding_sha256"],
                relevance_sha256=sha(json_bytes(relevance.model_dump())),
                evidence_request_sha256=evidence.request_sha256,
                evidence_response_sha256=evidence.response_sha256,
                private_history=reference,
            )
            saved[KEY] = proof.model_dump()
            atomic_private(record, json_bytes(saved))
    proof = RelevanceRoute.model_validate(saved[KEY])
    _, previous = read_history(output, proof.private_history)
    check_privacy_history(previous, saved)
    evidence = ResponseEvidence.model_validate(saved["phases"][PHASE])
    if (
        proof.source_binding_sha256 != context["binding_sha256"]
        or proof.relevance_sha256 != sha(json_bytes(relevance.model_dump()))
        or proof.evidence_request_sha256 != evidence.request_sha256
        or proof.evidence_response_sha256 != evidence.response_sha256
    ):
        raise ValueError("independent full-source relevance evidence changed")
    body = exclusion_request(
        context, visual, relevance, saved, private_history_digest=proof.private_history.sha256
    )
    replay_request(body, source_logical_request(evidence))
    try:
        validate_exclusion(evidence, body, context)
    except FullSourceAdmissionRequired as required:
        context[KEY] = {
            "proof_sha256": sha(json_bytes(proof.model_dump())),
            "decision": required.decision.model_dump(),
        }
        return None
    raise ValueError("full source admission requires independent relevant content")
