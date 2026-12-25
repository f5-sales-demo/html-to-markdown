"""Apply exact reviewed source export projections before ordinary admission checks."""

from __future__ import annotations

import html
import json
import re
from typing import TYPE_CHECKING, Annotated, Any
from urllib.parse import quote

from pydantic import Field

from .curation import json_bytes
from .enrichment.analysis import sha
from .enrichment.contracts import StrictModel

if TYPE_CHECKING:
    from .source_review import MediaChange

POLICY_KEY = "reviewed_source_exports"
MEDIA_POLICY_KEY = "reviewed_source_media_exports"
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class ExportEdit(StrictModel):
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    span_sha256: Digest
    replacement: str
    withhold_in_existing_source_review: bool = False


class ExportProjection(StrictModel):
    capture_html_sha256: Digest
    input_body_sha256: Digest
    output_body_sha256: Digest
    independent_review_sha256: Digest
    edits: list[ExportEdit] = Field(min_length=1)


class RetainedMediaSource(StrictModel):
    receipt_sha256: Digest
    article_sha256: Digest

    def matches(self, item: dict[str, Any], binding: dict[str, Any]) -> bool:
        article = binding.get("baseline_article")
        return (
            binding.get("input_kind") == "retained_verified_baseline"
            and isinstance(article, str)
            and item.get("published_path") == f"articles/{article}"
            and binding.get("baseline_receipt_sha256") == self.receipt_sha256
            and binding.get("baseline_article_sha256") == self.article_sha256
        )


class MediaLabelExport(StrictModel):
    capture_html_sha256: Digest | None = None
    retained_baseline: RetainedMediaSource | None = None
    source_media_sha256: Digest
    input_change_sha256: Digest
    output_media_sha256: Digest
    independent_review_sha256: Digest
    removed_label_indices: list[Annotated[int, Field(ge=0)]] = Field(default_factory=list)
    added_lower_edge: (
        Annotated[list[Annotated[int, Field(ge=0)]], Field(min_length=4, max_length=4)] | None
    ) = None

    def project(self, change: MediaChange) -> MediaChange:
        """Apply one pinned edit to the execution copy of an archived media change."""
        indices = self.removed_label_indices
        if (
            change.source_sha256 != self.source_media_sha256
            or sha(json_bytes(change.model_dump())) != self.input_change_sha256
        ):
            raise ValueError("reviewed media export transformation changed")
        if bool(indices) == (self.added_lower_edge is not None):
            raise ValueError("reviewed media export requires exactly one edit mode")
        if self.added_lower_edge is not None:
            return self._project_lower_edge(change, self.added_lower_edge)
        if indices != sorted(set(indices)) or indices[-1] >= len(change.labels):
            raise ValueError("reviewed media export label selection is invalid")
        removed = set(indices)
        return change.model_copy(
            update={
                "labels": [
                    label for index, label in enumerate(change.labels) if index not in removed
                ]
            }
        )

    @staticmethod
    def _project_lower_edge(change: MediaChange, strip: list[int]) -> MediaChange:
        left, top, right, bottom = strip
        labels = [label.rectangle for label in change.labels]
        if (
            change.frames
            or left >= right
            or top >= bottom
            or not any(x1 <= left and right <= x2 and top == y2 for x1, _, x2, y2 in labels)
        ):
            raise ValueError("reviewed media export strip is outside an exact label lower edge")
        if any(
            left < x2 and x1 < right and top < y2 and y1 < bottom
            for x1, y1, x2, y2 in [*labels, *change.rectangles]
        ):
            raise ValueError("reviewed media export strip overlaps a prior placement")
        return change.model_copy(update={"rectangles": [*change.rectangles, strip]})


def reviewed_media_export(
    item: dict[str, Any], policy: dict[str, Any], *, binding: dict[str, Any] | None = None
) -> MediaLabelExport | None:
    """Read a reviewed rule only for its exact frozen source and single placement."""
    configured = policy.get(MEDIA_POLICY_KEY, {})
    if not isinstance(configured, dict):
        raise ValueError("invalid reviewed media export registry")
    if not configured or item["identity"] not in configured:
        return None
    rule = MediaLabelExport.model_validate(configured[item["identity"]])
    if rule.capture_html_sha256 is not None:
        exact_source = (
            rule.retained_baseline is None
            and item.get("source_html_sha256") == rule.capture_html_sha256
        )
    else:
        exact_source = rule.retained_baseline is not None and rule.retained_baseline.matches(
            item, binding or {}
        )
    if not exact_source:
        raise ValueError("reviewed media export source binding changed")
    if sum(asset["sha256"] == rule.source_media_sha256 for asset in item["media"]) != 1:
        raise ValueError("reviewed media export placement changed")
    return rule


def _rule(item: dict[str, Any], policy: dict[str, Any]) -> ExportProjection | None:
    configured = policy.get(POLICY_KEY, {})
    if not isinstance(configured, dict):
        raise ValueError("invalid reviewed source export registry")
    if not configured or item["identity"] not in configured:
        return None
    rule = ExportProjection.model_validate(configured[item["identity"]])
    if item["source_html_sha256"] != rule.capture_html_sha256:
        raise ValueError("reviewed source export input changed")
    return rule


def _apply(body: str, rule: ExportProjection) -> str:
    if sha(body) != rule.input_body_sha256:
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


def project_source_export(body: str, item: dict[str, Any], policy: dict[str, Any]) -> str:
    """Check protected rules without changing source custody or conferring admission."""
    rule = _rule(item, policy)
    return body if rule is None else _apply(body, rule)


def existing_review_omissions(
    original_body: str, item: dict[str, Any], policy: dict[str, Any]
) -> tuple[str, ...]:
    """Locate only evidence-bound literals that the existing-source review need not see."""
    rule = _rule(item, policy)
    if rule is None or not any(edit.withhold_in_existing_source_review for edit in rule.edits):
        return ()
    projected = _apply(original_body, rule)
    omitted = tuple(
        original_body[edit.start : edit.end]
        for edit in rule.edits
        if edit.withhold_in_existing_source_review
    )
    if any(not value.strip() or value in projected for value in omitted):
        raise ValueError("reviewed source export does not fully omit the review literal")
    return omitted


def _scrub(value: Any, literals: tuple[str, ...]) -> Any:
    if isinstance(value, str):
        for original in literals:
            value = value.replace(original, "[example value withheld]")
        return value
    if isinstance(value, list):
        return [_scrub(item, literals) for item in value]
    if isinstance(value, dict):
        return {key: _scrub(item, literals) for key, item in value.items()}
    return value


def existing_review_view(body: dict[str, Any], omitted: tuple[str, ...]) -> dict[str, Any]:
    """Apply the same deterministic private view at request creation and replay."""
    if not omitted:
        return body
    forms = {
        form
        for value in omitted
        for form in (
            value,
            html.escape(value),
            quote(value, safe=""),
            json.dumps(value, ensure_ascii=True)[1:-1],
        )
    }
    revised: dict[str, Any] = _scrub(body, tuple(sorted(forms, key=lambda s: (-len(s), s))))
    instructions, marker, version = revised["instructions"].rpartition("\nPrompt version: ")
    if not marker or not re.fullmatch(r"[A-Za-z0-9_-]+/[0-9]+", version):
        raise ValueError("reviewed source export requires a valid prompt-version footer")
    note = (
        "\nThis source has an exact reviewed export projection. Values labeled "
        "'[example value withheld]' were intentionally omitted from the original review view. "
        "Do not request or classify those original values. Review all remaining evidence and the "
        "exact compiled output under the usual privacy and source-admission requirements."
    )
    revised["instructions"] = instructions + note + marker + version
    if any(value in str(revised) for value in forms):
        raise ValueError("reviewed source value remains in the private request")
    return revised
