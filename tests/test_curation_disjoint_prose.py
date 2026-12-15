"""Separate guarded deletions retain all intervening and adjacent source prose."""

from copy import deepcopy

import pytest
from test_curation_prose import BODY, RETIRED, decision, source

from html_to_markdown.curation import blocks, remove_blocks
from html_to_markdown.curation_renewal import compile_proposal, proposal_context
from html_to_markdown.enrichment.analysis import sha

SECOND = "Another retired delegation. "
MIDDLE = "Preserve Unicode Ω and the required ownership condition. "


def inputs():
    prior = source()
    body = BODY.replace(RETIRED, RETIRED + MIDDLE + SECOND)
    context = proposal_context(prior["metadata"], body, {}, "a" * 64, "b" * 64)
    proposal = decision(context)
    second = deepcopy(proposal["topics"][0]["removals"][0])
    second["prose_span"] = {"start": len(RETIRED + MIDDLE), "end": len(RETIRED + MIDDLE + SECOND)}
    proposal["topics"][0]["removals"].append(second)
    return context, proposal


def test_disjoint_ranges_compile_without_losing_intervening_source_or_proposal():
    context, proposal = inputs()
    before = deepcopy((context, proposal))
    candidate = compile_proposal(context, proposal)
    expected = context["body"].replace(RETIRED, "").replace(SECOND, "")
    assert candidate["body"] == expected and MIDDLE in expected
    assert (context, proposal) == before
    assert candidate["proposal"] == proposal
    assert len(candidate["stages"][0]["document"]["block_removals"]) == 2
    assert candidate == compile_proposal(context, proposal)


@pytest.mark.parametrize(
    "fault", ["duplicate", "partial", "nested", "whole", "source", "negative", "boolean", "outside"]
)
def test_actual_overlap_and_changed_prose_guards_still_reject(fault):
    context, proposal = inputs()
    removals = proposal["topics"][0]["removals"]
    first, second = removals
    if fault == "duplicate":
        second["prose_span"] = deepcopy(first["prose_span"])
    elif fault == "partial":
        second["prose_span"]["start"] = len(RETIRED) - 1
    elif fault == "nested":
        second["prose_span"] = {"start": 1, "end": len(RETIRED) - 1}
    elif fault == "whole":
        second.pop("prose_span")
    elif fault == "source":
        second["source_sha256"] = "f" * 64
    else:
        second["prose_span"]["start"] = {"negative": -1, "boolean": False, "outside": 10000}[fault]
    with pytest.raises(ValueError):
        compile_proposal(context, proposal)


def test_direct_prose_compiler_checks_effective_offsets_in_reversed_order():
    context, proposal = inputs()
    block = next(b for b in blocks(context["body"]) if b.kind == "paragraph" and RETIRED in b.text)
    rules = []
    for removal in reversed(proposal["topics"][0]["removals"]):
        span = removal["prose_span"]
        rules.append(
            {
                "location": block.location,
                "sha256": block.sha256,
                "prose_span": {**span, "sha256": sha(block.text[span["start"] : span["end"]])},
            }
        )
    assert remove_blocks(context["body"], rules) == context["body"].replace(RETIRED, "").replace(
        SECOND, ""
    )
