"""Exact original model evidence for bounded complete-source text and structure review."""

from __future__ import annotations

import json
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple

from .curation import json_bytes
from .enrichment.analysis import sha
from .enrichment.codex_client import is_transient_error
from .enrichment.contracts import EDITOR_MODEL, VALIDATOR_MODEL, ResponseEvidence, StrictModel
from .enrichment.gates import parse_response, request_hash
from .private_storage import atomic_write
from .source_model_policy_replay import replay_request
from .source_text_requests import (
    VERSION,
    TextAnalysis,
    TextCoherence,
    TextValidation,
    check_analysis,
    check_coherence,
    check_validation,
    coherence_request,
    final_request,
    scope_request,
    text_plan,
)


class TextCallbacks(NamedTuple):
    native: Callable[..., ResponseEvidence]
    part: Callable[..., Any]
    validate: Callable[..., dict[str, Any]]
    visual_groups: Callable[..., list[list[str]]]


class TextPartEvidence(StrictModel):
    analysis: ResponseEvidence
    validation: ResponseEvidence


class TextProof(StrictModel):
    version: str
    logical_request: dict[str, Any]
    coverage_plan: dict[str, Any]
    parts: list[TextPartEvidence]
    coherence: TextPartEvidence
    boundary: dict[str, Any] | None = None


def _preserve(path: Path, value: dict[str, Any]) -> None:
    if path.is_symlink() or any(p.is_symlink() for p in path.parents):
        raise ValueError("unsafe complete source text evidence path")
    raw = json_bytes(value)
    if path.exists():
        if path.read_bytes() != raw:
            raise ValueError("preserved complete source text evidence changed")
    else:
        atomic_write(path, raw)


def _summary(part: TextPartEvidence, analysis: Any, validation: Any) -> dict[str, Any]:
    return {
        "analysis": analysis.model_dump(),
        "validation": validation.model_dump(),
        "analysis_request_sha256": part.analysis.request_sha256,
        "analysis_response_sha256": part.analysis.response_sha256,
        "validation_request_sha256": part.validation.request_sha256,
        "validation_response_sha256": part.validation.response_sha256,
    }


def _review_scopes(
    body: dict[str, Any],
    plan: dict[str, Any],
    client: Any,
    directory: Path,
    run_part: Callable[..., Any],
) -> tuple[list[TextPartEvidence], list[dict[str, Any]]]:
    prepared = [scope_request(body, plan, scope) for scope in plan["parts"]]
    parts, summaries = [], []
    for scope, proposed in zip(plan["parts"], prepared, strict=True):
        prefix = directory / str(scope["index"])
        editor, analysis = run_part(
            prefix / "analysis.json",
            proposed,
            client,
            TextAnalysis,
            partial(check_analysis, body=body, plan=plan, scope=scope),
        )
        validator, validation = run_part(
            prefix / "validation.json",
            scope_request(body, plan, scope, analysis),
            client,
            TextValidation,
            partial(check_validation, analysis=analysis, scope=scope),
        )
        part = TextPartEvidence(analysis=editor, validation=validator)
        parts.append(part)
        summaries.append(_summary(part, analysis, validation))
    return parts, summaries


def _review_coherence(
    body: dict[str, Any],
    plan: dict[str, Any],
    summaries: list[dict[str, Any]],
    client: Any,
    directory: Path,
    run_part: Callable[..., Any],
) -> tuple[TextPartEvidence, dict[str, Any]]:
    editor, analysis = run_part(
        directory / "coherence-analysis.json",
        coherence_request(body, plan, summaries),
        client,
        TextCoherence,
        partial(check_coherence, plan=plan, summaries=summaries),
    )
    validator, validation = run_part(
        directory / "coherence-validation.json",
        coherence_request(body, plan, summaries, analysis),
        client,
        TextCoherence,
        partial(check_coherence, plan=plan, summaries=summaries),
    )
    part = TextPartEvidence(analysis=editor, validation=validator)
    return part, _summary(part, analysis, validation)


def execute_text_request(
    body: dict[str, Any],
    plan: dict[str, Any],
    client: Any,
    checkpoint: Path,
    callbacks: TextCallbacks,
) -> ResponseEvidence:
    directory = checkpoint / VERSION.replace("/", "-")
    _preserve(directory / "logical-request.json", body)
    _preserve(directory / "coverage-plan.json", plan)
    terminal = directory / "final-response.json"
    if terminal.exists():
        saved = ResponseEvidence.model_validate_json(terminal.read_bytes())
        if validate_text_evidence(saved, callbacks.validate, callbacks.visual_groups) != body:
            raise ValueError("preserved complete source final belongs to changed input")
        if not saved.error or not is_transient_error(saved.error):
            return saved
    parts, summaries = _review_scopes(body, plan, client, directory, callbacks.part)
    coherence, observations = _review_coherence(
        body, plan, summaries, client, directory, callbacks.part
    )
    actual = callbacks.native(
        final_request(body, plan, summaries, observations, callbacks.visual_groups(body)),
        client,
        directory / "native-final",
    )
    proof = TextProof(
        version=VERSION,
        logical_request=body,
        coverage_plan=plan,
        parts=parts,
        coherence=coherence,
        boundary=actual.source_boundary,
    )
    result = actual.model_copy(update={"source_boundary": proof.model_dump(mode="json")})
    raw = json_bytes(result.model_dump(mode="json"))
    if terminal.exists() and terminal.read_bytes() != raw:
        previous = terminal.read_bytes()
        _preserve(directory / "history" / (sha(previous) + ".json"), json.loads(previous))
    atomic_write(terminal, raw)
    return result


def validate_text_evidence(
    evidence: ResponseEvidence,
    validate_nested: Callable[..., dict[str, Any]],
    visual_groups: Callable[..., list[list[str]]],
) -> dict[str, Any]:
    proof = TextProof.model_validate(evidence.source_boundary)
    if proof.version != VERSION:
        raise ValueError("unsupported complete source text proof version")
    body, plan = proof.logical_request, text_plan(proof.logical_request)
    if plan is None or plan != proof.coverage_plan or len(proof.parts) != len(plan["parts"]):
        raise ValueError("complete source text plan or ordered coverage changed")
    summaries = []
    for scope, part in zip(plan["parts"], proof.parts, strict=True):
        if part.analysis.source_boundary is not None or part.validation.source_boundary is not None:
            raise ValueError("source text scope cannot claim another aggregate")
        proposed = replay_request(scope_request(body, plan, scope), part.analysis.request)
        analysis = parse_response(part.analysis, TextAnalysis, EDITOR_MODEL, request_hash(proposed))
        check_analysis(analysis, body, plan, scope)
        checked = replay_request(
            scope_request(body, plan, scope, analysis), part.validation.request
        )
        validation = parse_response(
            part.validation, TextValidation, VALIDATOR_MODEL, request_hash(checked)
        )
        check_validation(validation, analysis, scope)
        summaries.append(_summary(part, analysis, validation))
    part = proof.coherence
    if part.analysis.source_boundary is not None or part.validation.source_boundary is not None:
        raise ValueError("source text coherence cannot claim another aggregate")
    proposed = replay_request(coherence_request(body, plan, summaries), part.analysis.request)
    analysis = parse_response(part.analysis, TextCoherence, EDITOR_MODEL, request_hash(proposed))
    check_coherence(analysis, plan, summaries)
    checked = replay_request(
        coherence_request(body, plan, summaries, analysis), part.validation.request
    )
    validation = parse_response(
        part.validation, TextCoherence, VALIDATOR_MODEL, request_hash(checked)
    )
    check_coherence(validation, plan, summaries)
    actual = final_request(
        body, plan, summaries, _summary(part, analysis, validation), visual_groups(body)
    )
    if proof.boundary is None:
        actual = replay_request(actual, evidence.request)
        if evidence.request_sha256 != request_hash(actual):
            raise ValueError("actual complete source final changed or is rebound")
    else:
        nested = validate_nested(evidence.model_copy(update={"source_boundary": proof.boundary}))
        replay_request(actual, nested)
    return body
