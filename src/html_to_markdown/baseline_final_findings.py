"""Classify unmatched retained-candidate findings without altering original phases."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .enrichment.codex_client import is_transient_error
from .enrichment.contracts import EDITOR_MODEL, ResponseEvidence
from .enrichment.gates import request_hash
from .errors import TransportFailure
from .source_boundary_review import execute_cached_source, parse_source_response
from .source_phase_bindings import privacy_context
from .source_review import FindingDecision, PrivacyDecision
from .source_review_jobs import _compile
from .source_review_reconciliation import (
    VERSION_TWO,
    FinalClassification,
    check_classification,
    final_request,
    replay_classification,
)


def _classification(path: Path, body: dict[str, Any], client: Any) -> ResponseEvidence:
    """A retained semantic rejection never creates an unchanged inference request."""
    rejected = list(path.parent.glob(path.stem + ".rejected-*"))
    if path.exists():
        if path.is_symlink():
            raise ValueError("unsafe retained final classification")
        saved = ResponseEvidence.model_validate_json(path.read_bytes())
        if saved.error and not is_transient_error(saved.error):
            raise TransportFailure("retained final classification has a terminal failure")
    elif rejected:
        if len(rejected) != 1 or rejected[0].is_symlink():
            raise ValueError("ambiguous retained final classification rejection")
        return ResponseEvidence.model_validate_json(rejected[0].read_bytes())
    return execute_cached_source(path, body, client)


def compile_retained(
    capture: Path,
    output: Path,
    saved: dict[str, Any],
    context: dict[str, Any],
    visual: list[dict[str, Any]],
    proposal: PrivacyDecision,
    client: Any,
) -> tuple[dict[str, Any], list[dict[str, Any]], PrivacyDecision, dict[str, bytes]]:
    """Keep original bytes and phases; supplemental evidence only classifies findings."""
    candidate, candidate_visual, projected, files = _compile(
        capture, output, saved, context, proposal
    )
    supplemental = saved.get("existing_final_classification_evidence")
    if supplemental is None and not any(
        choice.disposition == "unresolved" for choice in projected.findings
    ):
        return candidate, candidate_visual, projected, files
    private = privacy_context(context)
    complete_visual = visual + candidate_visual
    if supplemental is None:
        body = final_request(
            private,
            candidate,
            complete_visual,
            saved.get("privacy_feedback"),
            proposal=proposal,
            version=VERSION_TWO,
        )
        path = (
            output
            / "existing-final-findings"
            / context["binding_sha256"]
            / (request_hash(body) + ".json")
        )
        evidence = _classification(path, body, client)
        try:
            value = parse_source_response(evidence, FinalClassification, EDITOR_MODEL, body)
            check_classification(private, candidate, value)
        except ValueError:
            if path.exists():
                from .enrichment.analysis import sha  # pylint: disable=import-outside-toplevel

                path.rename(path.with_suffix(".rejected-" + sha(path.read_bytes())))
            raise
        supplemental = evidence.model_dump(mode="json")
    effective = {**saved, "phases": {**saved["phases"], "privacy_reconciliation": supplemental}}
    candidate = replay_classification(effective, private, candidate, complete_visual, proposal)
    saved["existing_final_classification_evidence"] = supplemental
    projected = proposal.model_copy(
        update={
            "findings": [
                FindingDecision.model_validate(choice) for choice in candidate["finding_decisions"]
            ]
        }
    )
    return candidate, candidate_visual, projected, files
