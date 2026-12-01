"""CLI output remains scoped and released section selections retain original evidence."""

import copy
import json

import pytest
import test_curation_section_validation as fixtures
from typer.testing import CliRunner

import html_to_markdown.curation_section_validation as section
from html_to_markdown.cli import app
from html_to_markdown.curation import json_bytes
from html_to_markdown.curation_renewal_review import fact_blocks
from html_to_markdown.curation_section_validation import (
    _execution_digest,
    _final_controller_digest,
    _scope_request,
    _source,
)
from html_to_markdown.enrichment.analysis import sha
from html_to_markdown.enrichment.gates import request_hash


def test_transport_preparation_cli_outputs_only_safe_json_summary(tmp_path, monkeypatch):
    private = {
        "binding_sha256": "a" * 64,
        "original_iteration_continued": True,
        "additional_editor_corrections": 0,
        "publication_approved": False,
        "selected_initial_transport": {"private_evidence": "not a public receipt"},
    }
    calls = []
    monkeypatch.setattr(
        "html_to_markdown.curation_transport_cli.prepare_transport_continuation",
        lambda *args: calls.append(args) or private,
    )
    result = CliRunner().invoke(
        app,
        [
            "prepare-curation-transport",
            "--output",
            str(tmp_path / "output"),
            "--original-binding",
            "b" * 64,
            "--native-queue",
            str(tmp_path),
            "--native-job",
            "c" * 64 + "/000001",
        ],
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {
        key: private[key] for key in private if key != "selected_initial_transport"
    }
    assert len(calls) == 1


def historical(body, directory, *, complete=True):
    context, candidate = _source(body)
    groups = section.assignments(context)
    selection = {
        "version": section.VERSION,
        "assignment_strategy": "adjacent-sections/1",
        "original_request_sha256": request_hash(body),
        "execution_sha256": _execution_digest(capacity_predecessor=True),
        "candidate_sha256": candidate["output_sha256"],
        "assignments_sha256": sha(json_bytes(groups)),
        "new_editor_proposals": 0,
    }
    target = directory / sha(json_bytes(selection))
    target.mkdir(parents=True)
    (target / "selection.json").write_bytes(json_bytes(selection))
    client = fixtures.Client()
    for index, group in enumerate(groups):
        scoped = _scope_request(body, group, {**selection, "section": index}, legacy_capacity=True)
        response = client.execute(scoped)
        (target / f"section-{index:04d}.json").write_bytes(
            json_bytes(response.model_dump(mode="json"))
        )
    if complete:
        facts = []
        for path in sorted(target.glob("section-*.json")):
            evidence = json.loads(path.read_bytes())
            result = json.loads(evidence["response"]["output"][0]["content"][0]["text"])
            facts.extend(result["facts"])
        final = _scope_request(
            body,
            [],
            {
                **selection,
                "final_document_review": True,
                "final_controller_sha256": _final_controller_digest(
                    section.CAPACITY_PREDECESSOR["curation_section_validation.py"]
                ),
            },
            facts,
            legacy_capacity=True,
        )
        response = client.execute(final)
        (target / "final.json").write_bytes(json_bytes(response.model_dump(mode="json")))
    return target


def test_released_packed_section_and_final_requests_replay_without_inference(tmp_path):
    _, body = fixtures.inputs()
    before = copy.deepcopy(body)
    target = historical(body, tmp_path)
    preserved = {path: path.read_bytes() for path in target.iterdir()}
    result = section.validate_sections(body, tmp_path)
    assert result["selection"]["execution_sha256"] == _execution_digest(capacity_predecessor=True)
    assert result["validation"]["approved"]
    assert body == before
    assert all(path.read_bytes() == raw for path, raw in preserved.items())
    assert section.validate_sections(body, tmp_path) == result


def test_partial_released_sections_need_only_the_current_final_review(tmp_path):
    _, body = fixtures.inputs()
    target = historical(body, tmp_path, complete=False)
    preserved = {path: path.read_bytes() for path in target.iterdir()}
    client = fixtures.Client()
    result = section.validate_sections(body, tmp_path, client)
    assert result["validation"]["approved"]
    assert len(client.calls) == 1
    assert all(path.read_bytes() == raw for path, raw in preserved.items())


def test_changed_predecessor_code_cannot_select_historical_sections(tmp_path, monkeypatch):
    _, body = fixtures.inputs()
    historical(body, tmp_path)
    monkeypatch.setitem(section.CAPACITY_PREDECESSOR, "curation_renewal_review.py", "0" * 64)
    with pytest.raises(ValueError, match="unavailable"):
        section.validate_sections(body, tmp_path)


def test_new_scoped_fact_assignments_keep_all_complete_fact_occurrences():
    context, body = fixtures.inputs()
    addresses = [
        b["address"]
        for b in fact_blocks(context["blocks"])
        if b["kind"] not in {"section", "heading", "hr"}
    ]
    selected = addresses[:2]
    scoped = _scope_request(body, selected, {"section": 0})
    restored, _ = _source(scoped)
    assert restored["blocks"] == context["blocks"]
    assert len(
        scoped["text"]["format"]["schema"]["$defs"]["FactV2"]["properties"]["source_address"][
            "enum"
        ]
    ) == len(selected)
