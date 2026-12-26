"""Resumable complete source review with actual, independently checked native responses."""

from __future__ import annotations

import json
from functools import partial
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from pydantic import BaseModel, ConfigDict

from .curation import json_bytes
from .curation_input_capacity import native_characters
from .curation_input_pool import restore
from .enrichment.analysis import sha
from .enrichment.codex_client import is_transient_error
from .enrichment.contracts import EDITOR_MODEL, VALIDATOR_MODEL, ResponseEvidence, StrictModel
from .enrichment.gates import parse_response, request_hash
from .errors import TransportFailure
from .native_validation_capacity import logical_leaf_request, parse_leaf, project_validation
from .private_storage import atomic_write
from .source_address_projection import MARKER as ADDRESS_MARKER
from .source_address_projection import VERSION as ADDRESS_VERSION
from .source_address_projection import project_address_request
from .source_boundary_requests import (
    MARKER,
    VERSION,
    BoundaryAnalysis,
    BoundaryValidation,
    _groups,
    boundary_plan,
    final_request,
    image_positions,
    partition_request,
    phase_checks,
)
from .source_input_projection import MARKER as INPUT_MARKER
from .source_input_projection import VERSION as INPUT_VERSION
from .source_input_projection import project_source_request
from .source_metadata_boundaries import (
    MARKER as METADATA_MARKER,
)
from .source_metadata_boundaries import (
    VERSION as METADATA_VERSION,
)
from .source_metadata_boundaries import (
    MetadataProof,
    execute_metadata_request,
    metadata_plan,
    validate_metadata_evidence,
)
from .source_model_policy_replay import replay_request
from .source_provenance_projection import (
    MARKER as PROVENANCE_MARKER,
)
from .source_provenance_projection import (
    VERSION as PROVENANCE_VERSION,
)
from .source_provenance_projection import (
    project_provenance_request,
)
from .source_text_boundaries import (
    TextCallbacks,
    TextProof,
    execute_text_request,
    validate_text_evidence,
)
from .source_text_requests import MARKER as TEXT_MARKER
from .source_text_requests import SHARED_VERSION, project_shared_request, text_plan
from .source_text_requests import VERSION as TEXT_VERSION


class InputProjectionProof(StrictModel):
    version: str
    logical_request: dict[str, Any]
    boundary: dict[str, Any] | None = None


class BoundaryPartEvidence(StrictModel):
    analysis: ResponseEvidence
    validation: ResponseEvidence


class BoundaryProof(StrictModel):
    version: str
    logical_request: dict[str, Any]
    coverage_plan: dict[str, Any]
    parts: list[BoundaryPartEvidence]


class _RawDecision(BaseModel):
    model_config = ConfigDict(extra="allow")


class BoundaryTransportFailure(TransportFailure):
    """Retain the actual failed part without pretending the logical request was invoked."""

    def __init__(self, evidence: ResponseEvidence):
        super().__init__("native source boundary transport failed; exact part evidence preserved")
        self.evidence = evidence
        self.retryable = is_transient_error(evidence.error)


class BoundaryPending(StrictModel):
    version: str
    logical_request_sha256: str
    failed_part_request_sha256: str
    failed_part_response_sha256: str
    error: str
    retryable: bool


def has_retryable_boundary(saved: dict[str, Any]) -> bool:
    for raw in saved.get("boundary_pending", {}).values():
        pending = BoundaryPending.model_validate(raw)
        if pending.version != VERSION:
            raise ValueError("unsupported pending native source boundary contract")
        if pending.retryable:
            return True
    return False


# Each version keeps its sealed logical input; complete replay remains mandatory separately.
# Proof versions have distinct historical request contracts.
# pylint: disable-next=too-many-return-statements,too-many-branches
def source_logical_request(evidence: ResponseEvidence) -> dict[str, Any]:
    if evidence.source_boundary and evidence.source_boundary.get("version") in {
        "source-native-boundaries/12",
        "source-native-boundaries/13",
    }:
        from . import source_native_corroboration  # pylint: disable=import-outside-toplevel

        return source_native_corroboration.Proof.model_validate(
            evidence.source_boundary
        ).logical_request
    if (
        evidence.source_boundary
        and evidence.source_boundary.get("version") == "source-native-boundaries/11"
    ):
        from . import source_boundary_recovery  # pylint: disable=import-outside-toplevel

        return source_boundary_recovery.Proof.model_validate(
            evidence.source_boundary
        ).logical_request
    if (
        evidence.source_boundary
        and evidence.source_boundary.get("version") == "source-native-boundaries/10"
    ):
        # pylint: disable-next=import-outside-toplevel
        from .source_native_all_text import Proof as AllTextProof

        return AllTextProof.model_validate(evidence.source_boundary).logical_request
    if (
        evidence.source_boundary
        and evidence.source_boundary.get("version") == "source-native-boundaries/9"
    ):
        # pylint: disable-next=import-outside-toplevel
        from .source_native_text_locations import Proof as TextSourceProof

        return TextSourceProof.model_validate(evidence.source_boundary).logical_request
    if (
        evidence.source_boundary
        and evidence.source_boundary.get("version") == "source-native-boundaries/5"
    ):
        # pylint: disable-next=import-outside-toplevel
        from .source_native_phase_manifests import Proof as PhaseProof

        return PhaseProof.model_validate(evidence.source_boundary).logical_request
    if (
        evidence.source_boundary
        and evidence.source_boundary.get("version") == "source-native-boundaries/8"
    ):
        # pylint: disable-next=import-outside-toplevel
        from .source_native_region_feedback import Proof as RegionProof

        return RegionProof.model_validate(evidence.source_boundary).logical_request
    if (
        evidence.source_boundary
        and evidence.source_boundary.get("version") == "source-shared-input/2"
    ):
        return InputProjectionProof.model_validate(evidence.source_boundary).logical_request
    if evidence.source_boundary and evidence.source_boundary.get("version") in {
        "source-native-boundaries/6",
        "source-native-boundaries/7",
    }:
        from . import (  # pylint: disable=import-outside-toplevel
            source_native_nested,
            source_native_scoped,
        )

        if evidence.source_boundary["version"] == "source-native-boundaries/6":
            return source_native_nested.Proof.model_validate(
                evidence.source_boundary
            ).logical_request
        return source_native_scoped.Proof.model_validate(evidence.source_boundary).logical_request
    if (
        evidence.source_boundary
        and evidence.source_boundary.get("version") == "source-native-boundaries/4"
    ):
        from .source_boundary_followup import (  # pylint: disable=import-outside-toplevel
            Proof as FollowupLogicalProof,  # pylint: disable=import-outside-toplevel
        )

        return FollowupLogicalProof.model_validate(evidence.source_boundary).logical_request
    if (
        evidence.source_boundary
        and evidence.source_boundary.get("version") == "source-native-boundaries/3"
    ):
        from .source_boundary_refinement import (  # pylint: disable=import-outside-toplevel
            Proof as RefinementLogicalProof,  # pylint: disable=import-outside-toplevel
        )

        return RefinementLogicalProof.model_validate(evidence.source_boundary).logical_request
    if (
        evidence.source_boundary
        and evidence.source_boundary.get("version") == "source-native-boundaries/2"
    ):
        from .source_boundary_limitations import Proof  # pylint: disable=import-outside-toplevel

        return Proof.model_validate(evidence.source_boundary).logical_request
    if evidence.source_boundary is not None:
        if evidence.source_boundary.get("version") == TEXT_VERSION:
            return TextProof.model_validate(evidence.source_boundary).logical_request
        if evidence.source_boundary.get("version") == METADATA_VERSION:
            return MetadataProof.model_validate(evidence.source_boundary).logical_request
        if evidence.source_boundary.get("version") in {
            INPUT_VERSION,
            PROVENANCE_VERSION,
            ADDRESS_VERSION,
            SHARED_VERSION,
        }:
            return InputProjectionProof.model_validate(evidence.source_boundary).logical_request
        proof = BoundaryProof.model_validate(evidence.source_boundary)
        if proof.version != VERSION:
            raise ValueError("unsupported source native boundary proof version")
        return proof.logical_request
    return evidence.request


def _check_analysis(value: BoundaryAnalysis, plan: dict[str, Any], part: dict[str, Any]) -> None:
    expected = part["positions"]
    guards = (
        value.logical_request_sha256 == plan["logical_request_sha256"],
        value.partition_sha256 == part["partition_sha256"],
        value.complete_text_reviewed,
        not value.unresolved,
        len(value.visuals) == len(expected),
    )
    if not all(guards):
        raise ValueError("native source boundary analysis lacks complete bound coverage")
    for visual, position in zip(value.visuals, expected, strict=True):
        complete = all(
            (
                visual.position == position["position"],
                visual.content_sha256 == position["content_sha256"],
                visual.description.strip(),
                visual.complete_visual_reviewed,
                not visual.uncertain,
                all(
                    text.strip()
                    for text in [
                        *visual.visible_text,
                        *visual.technical_facts,
                        *visual.privacy_context,
                    ]
                ),
            )
        )
        if not complete:
            raise ValueError("native source boundary visual facts are incomplete or stale")


def _check_validation(
    value: BoundaryValidation,
    analysis: BoundaryAnalysis,
    plan: dict[str, Any],
    part: dict[str, Any],
    body: dict[str, Any],
) -> None:
    guards = (
        value.logical_request_sha256 == plan["logical_request_sha256"],
        value.partition_sha256 == part["partition_sha256"],
        value.analysis_sha256 == sha(json_bytes(analysis.model_dump())),
        value.covered_positions == [position["position"] for position in part["positions"]],
        all(
            (
                value.approved,
                value.complete_text_reviewed,
                value.complete_assigned_visuals_reviewed,
                value.all_necessary_facts_captured,
                value.relationships_and_privacy_context_checked,
            )
        ),
        not value.failures,
        not value.unresolved,
        [check.name for check in value.assigned_phase_checks] == phase_checks(body),
        all(check.passed and check.reason.strip() for check in value.assigned_phase_checks),
    )
    if not all(guards):
        prefix = (
            "privacy proposal " if body["text"]["format"]["name"] == "admissionvalidation" else ""
        )
        details = [
            *value.failures,
            *value.unresolved,
            *[check.reason for check in value.assigned_phase_checks if not check.passed],
        ]
        raise ValueError(
            prefix
            + "independent native source boundary preservation validation failed: "
            + "; ".join(details)
        )


def _summary(
    part: BoundaryPartEvidence, analysis: BoundaryAnalysis, validation: BoundaryValidation
) -> dict[str, Any]:
    return {
        "analysis": analysis.model_dump(),
        "validation": validation.model_dump(),
        "analysis_request_sha256": part.analysis.request_sha256,
        "analysis_response_sha256": part.analysis.response_sha256,
        "validation_request_sha256": part.validation.request_sha256,
        "validation_response_sha256": part.validation.response_sha256,
    }


# Each sealed proof format retains its explicit historical replay path.
# pylint: disable-next=too-many-return-statements
# Version-specific proof contracts remain explicit.
# pylint: disable-next=too-many-branches,too-many-return-statements,too-many-locals
def validate_boundary_evidence(evidence: ResponseEvidence) -> dict[str, Any]:
    """Reconstruct every leaf request and final actual request; no response is rebound."""
    if evidence.source_boundary and evidence.source_boundary.get("version") in {
        "source-native-boundaries/12",
        "source-native-boundaries/13",
    }:
        from . import source_native_corroboration  # pylint: disable=import-outside-toplevel

        return source_native_corroboration.replay(evidence)
    if (
        evidence.source_boundary
        and evidence.source_boundary.get("version") == "source-native-boundaries/11"
    ):
        from . import source_boundary_recovery  # pylint: disable=import-outside-toplevel

        return source_boundary_recovery.replay(evidence)
    if (
        evidence.source_boundary
        and evidence.source_boundary.get("version") == "source-native-boundaries/10"
    ):
        # pylint: disable-next=import-outside-toplevel
        from .source_native_all_text import replay as replay_all_text

        return replay_all_text(evidence)
    if (
        evidence.source_boundary
        and evidence.source_boundary.get("version") == "source-native-boundaries/9"
    ):
        # pylint: disable-next=import-outside-toplevel
        from .source_native_text_locations import replay as replay_text_source

        return replay_text_source(evidence)
    if (
        evidence.source_boundary
        and evidence.source_boundary.get("version") == "source-native-boundaries/5"
    ):
        # pylint: disable-next=import-outside-toplevel
        from .source_native_phase_manifests import replay as replay_phase

        return replay_phase(evidence)
    if (
        evidence.source_boundary
        and evidence.source_boundary.get("version") == "source-native-boundaries/8"
    ):
        # pylint: disable-next=import-outside-toplevel
        from .source_native_region_feedback import replay as replay_region

        return replay_region(evidence)
    if (
        evidence.source_boundary
        and evidence.source_boundary.get("version") == "source-shared-input/2"
    ):
        # pylint: disable-next=import-outside-toplevel
        from .source_shared_serialized import replay as replay_serialized

        return replay_serialized(evidence)
    if evidence.source_boundary and evidence.source_boundary.get("version") in {
        "source-native-boundaries/6",
        "source-native-boundaries/7",
    }:
        from . import (  # pylint: disable=import-outside-toplevel
            source_native_nested,
            source_native_scoped,
        )

        if evidence.source_boundary["version"] == "source-native-boundaries/6":
            return source_native_nested.replay(evidence)
        return source_native_scoped.replay(evidence)
    if (
        evidence.source_boundary
        and evidence.source_boundary.get("version") == "source-native-boundaries/4"
    ):
        from .source_boundary_followup import replay  # pylint: disable=import-outside-toplevel

        return replay(evidence)
    if (
        evidence.source_boundary
        and evidence.source_boundary.get("version") == "source-native-boundaries/3"
    ):
        from .source_boundary_refinement import replay  # pylint: disable=import-outside-toplevel

        return replay(evidence)
    if (
        evidence.source_boundary
        and evidence.source_boundary.get("version") == "source-native-boundaries/2"
    ):
        from .source_boundary_limitations import replay  # pylint: disable=import-outside-toplevel

        return replay(evidence)
    if evidence.source_boundary and evidence.source_boundary.get("version") == TEXT_VERSION:
        return validate_text_evidence(evidence, validate_boundary_evidence, _text_visual_groups)
    if evidence.source_boundary and evidence.source_boundary.get("version") == METADATA_VERSION:
        return validate_metadata_evidence(evidence, validate_boundary_evidence)
    if evidence.source_boundary and evidence.source_boundary.get("version") in {
        INPUT_VERSION,
        PROVENANCE_VERSION,
        ADDRESS_VERSION,
        SHARED_VERSION,
    }:
        projected = InputProjectionProof.model_validate(evidence.source_boundary)
        project = (
            project_provenance_request
            if projected.version == PROVENANCE_VERSION
            else project_address_request
            if projected.version == ADDRESS_VERSION
            else project_shared_request
            if projected.version == SHARED_VERSION
            else project_source_request
        )
        actual = project(projected.logical_request)
        if actual is None:
            raise ValueError("source projection proof does not contain a projectable request")
        if projected.boundary is None:
            actual = replay_request(actual, evidence.request)
            if evidence.request_sha256 != request_hash(actual):
                raise ValueError("actual projected source request changed or is rebound")
        else:
            nested = evidence.model_copy(update={"source_boundary": projected.boundary})
            replay_request(actual, validate_boundary_evidence(nested))
        return projected.logical_request
    proof = BoundaryProof.model_validate(evidence.source_boundary)
    if proof.version != VERSION:
        raise ValueError("unsupported source native boundary proof version")
    body = proof.logical_request
    plan = boundary_plan(body)
    if plan is None or plan != proof.coverage_plan or len(proof.parts) != len(plan["partitions"]):
        raise ValueError("source native boundary plan or complete coverage changed")
    summaries = []
    for part, scope in zip(proof.parts, plan["partitions"], strict=True):
        if part.analysis.source_boundary is not None or part.validation.source_boundary is not None:
            raise ValueError("source boundary leaf evidence cannot contain another aggregate")
        proposal_body = replay_request(partition_request(body, plan, scope), part.analysis.request)
        analysis = parse_response(
            part.analysis, BoundaryAnalysis, EDITOR_MODEL, request_hash(proposal_body)
        )
        _check_analysis(analysis, plan, scope)
        validation_body = replay_request(
            partition_request(body, plan, scope, analysis), part.validation.request
        )
        validation = parse_response(
            part.validation, BoundaryValidation, VALIDATOR_MODEL, request_hash(validation_body)
        )
        _check_validation(validation, analysis, plan, scope, body)
        summaries.append(_summary(part, analysis, validation))
    final = replay_request(final_request(body, plan, summaries), evidence.request)
    if evidence.request_sha256 != request_hash(final):
        raise ValueError("actual final source boundary request changed or is rebound")
    return body


def parse_source_response(
    evidence: ResponseEvidence,
    schema: type[BaseModel],
    model: str,
    expected_request_hash: str | dict[str, Any],
) -> Any:
    if isinstance(expected_request_hash, dict):
        expected = replay_request(expected_request_hash, source_logical_request(evidence))
        expected_request_hash = request_hash(expected)
    if evidence.source_boundary is None:
        for message in evidence.request.get("input", []):
            for content in message.get("content", []):
                if content.get("type") != "input_text":
                    continue
                try:
                    payload = json.loads(content["text"])
                except ValueError:
                    continue
                if (
                    isinstance(payload, dict)
                    and payload.get("representation") == "complete-curation-input/1"
                ):
                    payload = restore(payload)
                if (
                    isinstance(payload, dict)
                    and payload.get("version") == "complete-source-input/1"
                ):
                    raise ValueError("shared source response is missing complete logical proof")
                if isinstance(payload, dict) and any(
                    marker in payload
                    for marker in (
                        MARKER,
                        INPUT_MARKER,
                        METADATA_MARKER,
                        PROVENANCE_MARKER,
                        ADDRESS_MARKER,
                        TEXT_MARKER,
                    )
                ):
                    raise ValueError(
                        "final source response is missing its complete boundary evidence"
                    )
        return parse_response(evidence, schema, model, expected_request_hash)
    logical = validate_boundary_evidence(evidence)
    if request_hash(logical) != expected_request_hash:
        raise ValueError("stale complete logical source boundary request")
    plain = evidence.model_copy(update={"source_boundary": None})
    return parse_response(plain, schema, model, evidence.request_sha256)


def _retire(path: Path, client: Any, evidence: ResponseEvidence) -> None:
    raw = path.read_bytes()
    atomic_write(path.parent / "history" / (sha(raw) + ".json"), raw)
    invalidate = getattr(client, "invalidate", None)
    if invalidate is not None and evidence.error is None:
        invalidate(evidence)


def _part_response(
    path: Path,
    body: dict[str, Any],
    client: Any,
    schema: type[BaseModel],
    check: Any,
) -> tuple[ResponseEvidence, Any]:
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise ValueError("unsafe source boundary checkpoint path")
    if path.exists():
        previous = ResponseEvidence.model_validate_json(path.read_bytes())
        if logical_leaf_request(previous) != body:
            raise ValueError("source boundary checkpoint addresses different complete input")
        if previous.error and not is_transient_error(previous.error):
            raise BoundaryTransportFailure(previous)
        try:
            value = parse_leaf(previous, schema, body)
            check(value)
            return previous, value
        except ValueError:
            if client is None:
                raise
            _retire(path, client, previous)
    if client is None:
        raise ValueError("complete native source part evidence is unavailable")
    projected = project_validation(body)
    if projected is None:
        _check_input_size(body, path.parent)
        evidence = ResponseEvidence.model_validate(client.execute(body))
    else:
        _check_input_size(projected, path.parent)
        evidence = _execute_shared_source(
            body,
            projected,
            client,
            path.parent / "validation-input" / request_hash(body),
            version=projected["metadata"]["source_shared_input"],
        )
    atomic_write(path, json_bytes(evidence.model_dump(mode="json")))
    if evidence.error:
        raise BoundaryTransportFailure(evidence)
    try:
        value = parse_leaf(evidence, schema, body)
        check(value)
    except ValueError:
        _retire(path, client, evidence)
        raise
    return evidence, value


def _review_partition(
    body: dict[str, Any],
    plan: dict[str, Any],
    part: dict[str, Any],
    client: Any,
    checkpoint: Path,
) -> tuple[BoundaryPartEvidence, dict[str, Any]]:
    prefix = checkpoint / str(part["index"])
    proposal_body = partition_request(body, plan, part)
    editor, analysis = _part_response(
        prefix / "analysis.json",
        proposal_body,
        client,
        BoundaryAnalysis,
        partial(_check_analysis, plan=plan, part=part),
    )
    validator_body = partition_request(body, plan, part, analysis)
    validator, validation = _part_response(
        prefix / "validation.json",
        validator_body,
        client,
        BoundaryValidation,
        partial(_check_validation, analysis=analysis, plan=plan, part=part, body=body),
    )
    evidence = BoundaryPartEvidence(analysis=editor, validation=validator)
    return evidence, _summary(evidence, analysis, validation)


def _check_input_size(body: dict[str, Any], checkpoint: Path) -> None:
    texts = [
        content["text"]
        for message in body.get("input", [])
        for content in message.get("content", [])
        if content.get("type") == "input_text"
    ]
    characters = len("\n\n".join(texts))
    if characters <= 1048576:
        return
    if checkpoint.is_symlink() or any(parent.is_symlink() for parent in checkpoint.parents):
        raise ValueError("unsafe source input limit checkpoint")
    checkpoint.mkdir(mode=0o700, parents=True, exist_ok=True)
    raw = json_bytes(body)
    original = checkpoint / "input-limit-request.json"
    if original.exists() and original.read_bytes() != raw:
        raise ValueError("preserved oversized source request changed")
    if not original.exists():
        atomic_write(original, raw)
    atomic_write(
        checkpoint / "input-limit.json",
        json_bytes(
            {
                "request_sha256": request_hash(body),
                "characters": characters,
                "maximum_characters": 1048576,
                "inference_invoked": False,
            }
        ),
    )
    raise ValueError("complete source input exceeds native character limit; full input preserved")


def execute_source_request(body: dict[str, Any], client: Any, checkpoint: Path) -> ResponseEvidence:
    supplied = json.loads(body["input"][0]["content"][0]["text"])
    if isinstance(supplied, dict) and (
        TEXT_MARKER in supplied or supplied.get("version") == "complete-source-input/1"
    ):
        raise ValueError("complete source representation cannot originate in document context")
    projected = project_address_request(body)
    projection_version = ADDRESS_VERSION
    if projected is None:
        projected = project_provenance_request(body)
        projection_version = PROVENANCE_VERSION
    if projected is None:
        projected = project_source_request(body)
        projection_version = INPUT_VERSION
    if projected is None:
        return _execute_native_source_request(body, client, checkpoint)
    directory = checkpoint / projection_version.replace("/", "-")
    if directory.is_symlink() or any(parent.is_symlink() for parent in directory.parents):
        raise ValueError("unsafe projected source checkpoint path")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name, data in (("logical-request.json", body), ("projected-request.json", projected)):
        path = directory / name
        raw = json_bytes(data)
        if path.exists() and path.read_bytes() != raw:
            raise ValueError("preserved projected source request changed")
        if not path.exists():
            atomic_write(path, raw)
    actual = (
        execute_source_request(projected, client, directory / "native")
        if projection_version in {PROVENANCE_VERSION, INPUT_VERSION}
        else _execute_native_source_request(projected, client, directory / "native")
    )
    proof = InputProjectionProof(
        version=projection_version, logical_request=body, boundary=actual.source_boundary
    )
    result = actual.model_copy(update={"source_boundary": proof.model_dump(mode="json")})
    atomic_write(directory / "final-response.json", json_bytes(result.model_dump(mode="json")))
    return result


def _has_text_marker(body: dict[str, Any]) -> bool:
    return TEXT_MARKER in json.loads(body["input"][0]["content"][0]["text"])


def _text_visual_groups(body: dict[str, Any]) -> list[list[str]]:
    return [[p["position"] for p in group] for group in _groups(body, image_positions(body))]


def _execute_shared_source(
    body: dict[str, Any],
    shared: dict[str, Any],
    client: Any,
    checkpoint: Path,
    *,
    version: str = SHARED_VERSION,
) -> ResponseEvidence:
    directory = checkpoint / version.replace("/", "-")
    if directory.is_symlink() or any(p.is_symlink() for p in directory.parents):
        raise ValueError("unsafe shared source checkpoint")
    for name, data in (("logical-request.json", body), ("shared-request.json", shared)):
        raw = json_bytes(data)
        path = directory / name
        if path.exists() and path.read_bytes() != raw:
            raise ValueError("preserved shared source input changed")
        if not path.exists():
            atomic_write(path, raw)
    actual = _execute_native_source_request(shared, client, directory / "native")
    shared_proof = InputProjectionProof(
        version=version, logical_request=body, boundary=actual.source_boundary
    )
    result = actual.model_copy(update={"source_boundary": shared_proof.model_dump(mode="json")})
    atomic_write(directory / "final-response.json", json_bytes(result.model_dump(mode="json")))
    return result


# All native proof versions share the same complete-source execution envelope.
# Explicit dispatch preserves the separate historical execution contracts.
# pylint: disable-next=too-many-locals,too-many-return-statements
def _execute_native_source_request(
    body: dict[str, Any], client: Any, checkpoint: Path
) -> ResponseEvidence:
    shared = project_shared_request(body)
    if shared is not None and native_characters(shared, allow_image_boundaries=True) <= 1048576:
        return _execute_shared_source(body, shared, client, checkpoint)
    # pylint: disable-next=import-outside-toplevel
    from .source_shared_serialized import VERSION as SERIALIZED_VERSION

    # pylint: disable-next=import-outside-toplevel
    from .source_shared_serialized import project as project_serialized

    serialized = project_serialized(body)
    if serialized is not None:
        return _execute_shared_source(
            body, serialized, client, checkpoint, version=SERIALIZED_VERSION
        )
    if not _has_text_marker(body):
        text = text_plan(body)
        if text is not None:
            return execute_text_request(
                body,
                text,
                client,
                checkpoint,
                TextCallbacks(
                    _execute_native_source_request,
                    _part_response,
                    validate_boundary_evidence,
                    _text_visual_groups,
                ),
            )
    metadata = metadata_plan(body)
    if metadata is not None:
        return execute_metadata_request(
            body, metadata, client, checkpoint, _execute_native_source_request, _part_response
        )
    _check_input_size(body, checkpoint)
    plan = boundary_plan(body)
    if plan is None:
        return ResponseEvidence.model_validate(client.execute(body))
    if checkpoint.is_symlink() or any(parent.is_symlink() for parent in checkpoint.parents):
        raise ValueError("unsafe source native boundary journal")
    checkpoint.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name, data in (("logical-request.json", body), ("coverage-plan.json", plan)):
        path = checkpoint / name
        raw = json_bytes(data)
        if path.exists() and path.read_bytes() != raw:
            raise ValueError("preserved complete source boundary request changed")
        if not path.exists():
            atomic_write(path, raw)
    from . import source_boundary_recovery  # pylint: disable=import-outside-toplevel

    recovery_input = checkpoint / source_boundary_recovery.INPUT
    if recovery_input.exists() or recovery_input.is_symlink():
        return source_boundary_recovery.review(body, plan, client, checkpoint)
    from .source_boundary_followup import (  # pylint: disable=import-outside-toplevel
        Part as FollowupPart,
    )
    from .source_boundary_followup import (  # pylint: disable=import-outside-toplevel
        Proof as FollowupProof,
    )
    from .source_boundary_followup import (  # pylint: disable=import-outside-toplevel
        contract as followup_contract,
    )
    from .source_boundary_followup import (  # pylint: disable=import-outside-toplevel
        review_part,
    )
    from .source_boundary_limitations import (  # pylint: disable=import-outside-toplevel
        Proof,
        contract,
    )

    # pylint: disable-next=import-outside-toplevel
    from .source_boundary_limitations import (
        final_body as limited_final,  # pylint: disable=import-outside-toplevel
    )
    from .source_boundary_refinement import (  # pylint: disable=import-outside-toplevel
        Part as RefinedPart,
    )
    from .source_boundary_refinement import (  # pylint: disable=import-outside-toplevel
        Proof as RefinedProof,  # pylint: disable=import-outside-toplevel
    )
    from .source_boundary_refinement import (  # pylint: disable=import-outside-toplevel
        contract as refined_contract,  # pylint: disable=import-outside-toplevel
    )

    parts = []
    summaries = []
    for part in plan["partitions"]:
        evidence, summary = review_part(body, plan, part, client, checkpoint)
        parts.append(evidence)
        summaries.append(summary)
    limited = any(
        part.mode != "legacy"
        or part.analysis.request != partition_request(body, plan, scope)
        or part.validation.source_boundary is not None
        for part, scope in zip(parts, plan["partitions"], strict=True)
    )
    final_body = (
        limited_final(body, plan, summaries) if limited else final_request(body, plan, summaries)
    )
    _check_input_size(final_body, checkpoint)
    final = ResponseEvidence.model_validate(client.execute(final_body))
    if any(isinstance(part, FollowupPart) for part in parts):
        from . import source_native_corroboration  # pylint: disable=import-outside-toplevel

        followed_proof = source_native_corroboration.aggregate(body, plan, parts) or FollowupProof(
            version="source-native-boundaries/4",
            logical_request=body,
            coverage_plan=plan,
            parts=[
                FollowupPart.model_validate(part.model_dump())
                if isinstance(part, FollowupPart)
                else RefinedPart.model_validate(part.model_dump())
                for part in parts
            ],
            contract_sha256=followup_contract(),
        )
        result = final.model_copy(
            update={"source_boundary": followed_proof.model_dump(mode="json")}
        )
        atomic_write(checkpoint / "final-response.json", json_bytes(result.model_dump(mode="json")))
        return result
    refined = any(isinstance(part, RefinedPart) for part in parts)
    if refined:
        refined_proof = RefinedProof(
            version="source-native-boundaries/3",
            logical_request=body,
            coverage_plan=plan,
            parts=[RefinedPart.model_validate(part.model_dump()) for part in parts],
            contract_sha256=refined_contract(),
        )
        result = final.model_copy(update={"source_boundary": refined_proof.model_dump(mode="json")})
        atomic_write(checkpoint / "final-response.json", json_bytes(result.model_dump(mode="json")))
        return result
    proof = (
        Proof(
            version="source-native-boundaries/2",
            logical_request=body,
            coverage_plan=plan,
            parts=parts,
            contract_sha256=contract(),
        )
        if limited
        else BoundaryProof(
            version=VERSION,
            logical_request=body,
            coverage_plan=plan,
            parts=[
                BoundaryPartEvidence(analysis=part.analysis, validation=part.validation)
                for part in parts
            ],
        )
    )
    result = final.model_copy(update={"source_boundary": proof.model_dump(mode="json")})
    atomic_write(checkpoint / "final-response.json", json_bytes(result.model_dump(mode="json")))
    return result


def execute_cached_source(path: Path, body: dict[str, Any], client: Any) -> ResponseEvidence:
    """Source/baseline callers keep their existing evidence path and full offline contract."""
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise ValueError("unsafe source review evidence path")
    if path.exists():
        saved = ResponseEvidence.model_validate_json(path.read_bytes())
        replay_request(body, source_logical_request(saved))
        if not saved.error:
            value = parse_source_response(saved, _RawDecision, body["model"], body)
            Draft202012Validator(body["text"]["format"]["schema"]).validate(value.model_dump())
            return saved
    if client is None:
        raise ValueError("complete source review evidence is unavailable")
    evidence = execute_source_request(
        body, client, path.parent / "native-boundaries" / request_hash(body)
    )
    if path.exists():
        _retire(path, client, ResponseEvidence.model_validate_json(path.read_bytes()))
    atomic_write(path, json_bytes(evidence.model_dump(mode="json")))
    if evidence.error:
        raise TransportFailure(
            "source review transport failed; complete private evidence preserved"
        )
    return evidence


def execute_source_phase(
    body: dict[str, Any],
    client: Any,
    checkpoint: Path,
    record: Path,
    phase: str,
    state: dict[str, Any] | None = None,
) -> ResponseEvidence:
    saved = json.loads(record.read_bytes())
    if phase in saved.get("boundary_pending", {}):
        atomic_write(
            record.parent.parent / "history" / (sha(record.read_bytes()) + ".json"),
            record.read_bytes(),
        )
        saved["boundary_pending"].pop(phase)
        if state is not None:
            state["boundary_pending"] = saved["boundary_pending"]
        atomic_write(record, json_bytes(saved))
    try:
        return execute_source_request(body, client, checkpoint)
    except BoundaryTransportFailure as failure:
        saved = json.loads(record.read_bytes())
        pending = BoundaryPending(
            version=VERSION,
            logical_request_sha256=request_hash(body),
            failed_part_request_sha256=failure.evidence.request_sha256,
            failed_part_response_sha256=failure.evidence.response_sha256,
            error=failure.evidence.error or "incomplete native response",
            retryable=failure.retryable,
        )
        saved.setdefault("boundary_pending", {})[phase] = pending.model_dump()
        atomic_write(record, json_bytes(saved))
        raise
