"""Actual pixel fixtures exercise immutable nested and explicitly scoped replay."""

from __future__ import annotations

# Tests deliberately verify the complete native controller proof envelope.
# pylint: disable=protected-access,cyclic-import
import copy
import hashlib
import json

import pytest
from test_source_native_boundaries import Client, Probe, body, evidence

import html_to_markdown.enrichment.native_visuals as visuals
import html_to_markdown.source_boundary_requests as requests
import html_to_markdown.source_text_requests as text_requests
from html_to_markdown import source_boundary_review as core
from html_to_markdown import source_native_nested as nested
from html_to_markdown import source_native_scoped as scoped
from html_to_markdown.curation import json_bytes
from html_to_markdown.enrichment.contracts import ResponseEvidence
from html_to_markdown.source_text_requests import SHARED_VERSION, project_shared_request


@pytest.fixture
def fixture_limit(monkeypatch):
    monkeypatch.setattr(visuals, "MAX_DECODED_BYTES", 600)
    monkeypatch.setattr(requests, "MAX_DECODED_BYTES", 600)


def reviewed(module, *, nested_child=False):
    logical = body(4)
    payload = json.loads(logical["input"][0]["content"][0]["text"])
    payload["body"] = "Retain TLS and the exact numerical bound.\n" * 80
    logical["input"][0]["content"][0]["text"] = json.dumps(payload)
    plan = requests.boundary_plan(logical)
    parts, summaries = [], []
    for partition in plan["partitions"]:
        question = module.analysis_body(logical, plan, partition, True)
        observed = Client().execute(question)
        if nested_child:
            actual = project_shared_request(question)
            assert actual is not None
            value = json.loads(observed.response["output"][0]["content"][0]["text"])
            observed = evidence(actual, value)
            observed = observed.model_copy(
                update={
                    "source_boundary": core.InputProjectionProof(
                        version=SHARED_VERSION, logical_request=question, boundary=None
                    ).model_dump()
                }
            )
        analysis = module.matching_analysis(observed, logical, plan, partition)
        question = module.validation_body(logical, plan, partition, analysis)
        result = {
            "logical_request_sha256": plan["logical_request_sha256"],
            "partition_sha256": partition["partition_sha256"],
            "analysis_sha256": hashlib.sha256(json_bytes(analysis.model_dump())).hexdigest(),
            "covered_positions": [x["position"] for x in partition["positions"]],
            "approved": True,
            "complete_text_reviewed": True,
            "complete_assigned_visuals_reviewed": True,
            "all_necessary_facts_captured": True,
            "relationships_and_privacy_context_checked": True,
            "assigned_phase_checks": [
                {
                    "name": "source_evidence_complete",
                    "passed": True,
                    "reason": "Exact fixture scope checked",
                }
            ],
            "failures": [],
            "unresolved": [],
            "known_source_limitations": [],
            "all_uncertainty_accounted_for": True,
            "no_unexamined_content": True,
            "all_required_technical_relationships_verified": True,
            "no_unverified_candidate_changes": True,
            "publication_approved": False,
        }
        if module is scoped:
            result.update(assigned_scope_approved=True, whole_document_admission_approved=False)
        validation = module.SourceValidation.model_validate(result)
        module.validate_limits(validation, analysis, plan, partition, logical)
        checked = evidence(question, validation.model_dump())
        part = module.Part(analysis=observed, validation=checked, mode="source-limitations")
        parts.append(part)
        summaries.append(core._summary(part, analysis, validation))
    final_question = module.final_body(logical, plan, summaries)
    final = evidence(
        final_question, {"identity": "article", "retained_facts": ["TLS", "30 seconds"]}
    )
    proof = module.Proof(
        version=module.VERSION,
        logical_request=logical,
        coverage_plan=plan,
        parts=parts,
        contract_sha256=module.contract(),
    )
    return final.model_copy(update={"source_boundary": proof.model_dump()}), logical


@pytest.mark.parametrize("module", [nested, scoped])
def test_real_native_parts_and_final_response_replay(module, fixture_limit):
    receipt, logical = reviewed(module)
    assert module.replay(receipt) == logical
    assert core.source_logical_request(receipt) == logical
    assert core.validate_boundary_evidence(receipt) == logical
    result = core.parse_source_response(receipt, Probe, logical["model"], logical)
    assert result.identity == "article" and result.retained_facts == ["TLS", "30 seconds"]


@pytest.mark.parametrize("module", [nested, scoped])
def test_nested_complete_input_child_replays_without_rebinding(module, fixture_limit, monkeypatch):
    monkeypatch.setattr(text_requests, "LIMIT", 1000)
    receipt, logical = reviewed(module, nested_child=True)
    assert receipt.source_boundary["parts"][0]["analysis"]["source_boundary"]
    assert core.validate_boundary_evidence(receipt) == logical
    changed = receipt.model_copy(deep=True)
    changed.source_boundary["parts"][0]["analysis"]["source_boundary"]["logical_request"][
        "instructions"
    ] += "changed"
    with pytest.raises((ValueError, KeyError)):
        core.validate_boundary_evidence(changed)


@pytest.mark.parametrize("module", [nested, scoped])
@pytest.mark.parametrize(
    "mutation",
    [
        "contract",
        "coverage",
        "missing_part",
        "logical_pixel",
        "final_request",
        "validation_request",
    ],
)
def test_changed_bound_source_child_or_final_receipt_rejects(module, mutation, fixture_limit):
    receipt, _ = reviewed(module)
    changed = receipt.model_copy(deep=True)
    proof = changed.source_boundary
    if mutation == "contract":
        proof["contract_sha256"] = "0" * 64
    elif mutation == "coverage":
        proof["coverage_plan"]["positions"][0]["width"] += 1
    elif mutation == "missing_part":
        proof["parts"].pop()
    elif mutation == "logical_pixel":
        proof["logical_request"]["input"][0]["content"][2] = copy.deepcopy(
            proof["logical_request"]["input"][0]["content"][4]
        )
    elif mutation == "final_request":
        changed.request["instructions"] += "changed"
    else:
        proof["parts"][0]["validation"]["request"]["instructions"] += "changed"
    with pytest.raises((ValueError, KeyError)):
        core.validate_boundary_evidence(changed)


@pytest.mark.parametrize(
    "mutation",
    [
        "approved",
        "assigned_scope_approved",
        "whole_document_admission_approved",
        "publication_approved",
        "phase",
        "legacy",
    ],
)
def test_explicit_scope_rejects_unapproved_or_document_claims(mutation, fixture_limit):
    receipt, _ = reviewed(scoped)
    changed = receipt.model_copy(deep=True)
    part = changed.source_boundary["parts"][0]
    if mutation == "legacy":
        part["mode"] = "legacy"
    else:
        old = ResponseEvidence.model_validate(part["validation"])
        value = json.loads(old.response["output"][0]["content"][0]["text"])
        if mutation == "phase":
            value["assigned_phase_checks"][0]["passed"] = False
        else:
            value[mutation] = mutation in {
                "whole_document_admission_approved",
                "publication_approved",
            }
        part["validation"] = evidence(old.request, value).model_dump()
    with pytest.raises(ValueError):
        core.validate_boundary_evidence(changed)
