"""Distinct projected validation requests retain separate input custody."""

import json
from copy import deepcopy

from test_native_validation_capacity import Client, Decision, checked, original

from html_to_markdown.curation import json_bytes
from html_to_markdown.enrichment.gates import request_hash
from html_to_markdown.source_boundary_review import _part_response


def test_distinct_projected_leaves_preserve_prior_inputs_and_replay(tmp_path):
    first = original()
    second = deepcopy(first)
    second["instructions"] = second["instructions"].replace(
        "\nPrompt version:", "\nIndependent second source review.\nPrompt version:"
    )
    legacy = tmp_path / "validation-input/source-shared-input-1/logical-request.json"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(json_bytes({"retained_original_request": "separate older leaf"}))
    original_legacy = legacy.read_bytes()
    one = tmp_path / "one.json"
    two = tmp_path / "two.json"
    first_result, _ = _part_response(one, first, Client(), Decision, checked)
    first_bytes = one.read_bytes()
    first_inputs = tmp_path / "validation-input" / request_hash(first)
    retained = {p: p.read_bytes() for p in first_inputs.rglob("*") if p.is_file()}
    second_result, _ = _part_response(two, second, Client(), Decision, checked)
    assert legacy.read_bytes() == original_legacy
    assert one.read_bytes() == first_bytes
    assert all(p.read_bytes() == value for p, value in retained.items())
    assert first_inputs.is_dir()
    assert (tmp_path / "validation-input" / request_hash(second)).is_dir()
    assert _part_response(one, first, None, Decision, checked)[0] == first_result
    assert _part_response(two, second, None, Decision, checked)[0] == second_result
    assert first_result.request != second_result.request
    assert json.loads(legacy.read_bytes()) == {"retained_original_request": "separate older leaf"}
