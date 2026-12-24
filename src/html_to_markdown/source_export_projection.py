"""Apply an exact reviewed source export projection before ordinary admission checks."""

from typing import Annotated, Any

from pydantic import Field

from .enrichment.analysis import sha
from .enrichment.contracts import StrictModel

POLICY_KEY = "reviewed_source_exports"
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class ExportEdit(StrictModel):
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    span_sha256: Digest
    replacement: str


class ExportProjection(StrictModel):
    capture_html_sha256: Digest
    input_body_sha256: Digest
    output_body_sha256: Digest
    independent_review_sha256: Digest
    edits: list[ExportEdit] = Field(min_length=1)


def project_source_export(body: str, item: dict[str, Any], policy: dict[str, Any]) -> str:
    """Check protected rules without changing source custody or conferring admission."""
    configured = policy.get(POLICY_KEY, {})
    if not isinstance(configured, dict):
        raise ValueError("invalid reviewed source export registry")
    if not configured:
        return body
    identity = item["identity"]
    if identity not in configured:
        return body
    rule = ExportProjection.model_validate(configured[identity])
    if (
        item["source_html_sha256"] != rule.capture_html_sha256
        or sha(body) != rule.input_body_sha256
    ):
        raise ValueError("reviewed source export input changed")
    fragments: list[str] = []
    cursor = 0
    previous_start = -1
    for edit in rule.edits:
        if (
            edit.start <= previous_start
            or edit.start < cursor
            or not edit.start <= edit.end <= len(body)
            or sha(body[edit.start : edit.end]) != edit.span_sha256
        ):
            raise ValueError("reviewed source export span changed or overlaps")
        fragments.extend((body[cursor : edit.start], edit.replacement))
        previous_start = edit.start
        cursor = edit.end
    fragments.append(body[cursor:])
    result = "".join(fragments)
    if sha(result) != rule.output_body_sha256 or result == body:
        raise ValueError("reviewed source export output changed")
    return result
