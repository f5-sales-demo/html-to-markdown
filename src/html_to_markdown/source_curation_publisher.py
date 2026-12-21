"""Publisher evidence for an exact independently reviewed curation profile."""

from typing import Annotated, Any

from pydantic import AnyHttpUrl, Field

from .curation import CurationPolicy, canonical
from .enrichment.analysis import sha
from .enrichment.contracts import StrictModel

Sha256 = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class PublisherExcerpt(StrictModel):
    line: int = Field(gt=0)
    sha256: Sha256
    text: str = Field(min_length=1)


class PublisherCapture(StrictModel):
    url: AnyHttpUrl
    captured_sha256: Sha256
    excerpts: list[PublisherExcerpt] = Field(min_length=1)


class PublisherEvidence(StrictModel):
    review_sha256: Sha256
    sources: list[PublisherCapture] = Field(min_length=1)


def bound_publisher_evidence(
    policy: CurationPolicy, url: str, body: str, audit: dict[str, Any]
) -> dict[str, Any] | None:
    """Attach captured excerpts only to the exact profiled stage and final text."""
    if policy.terraform is None:
        return None
    identity = canonical(url)
    profile = policy.terraform.topic.get("profiles", {}).get(identity)
    if profile is None or "publisher_evidence" not in profile:
        return None
    if sha(body.encode()) != profile.get("output_sha256"):
        return None
    topics = audit.get("topics", {})
    stages = [
        stage
        for row in topics.get("documents", [])
        if canonical(row["url"]) == identity and row["disposition"] == "keep"
        for stage in row["stages"]
        if stage["topic"] == "terraform-provider-current"
    ]
    if (
        topics.get("policy_sha256") != policy.sha256
        or len(stages) != 1
        or stages[0]["input_sha256"] != profile["input_sha256"]
        or stages[0]["output_sha256"] != profile["output_sha256"]
    ):
        return None

    evidence = PublisherEvidence.model_validate(profile["publisher_evidence"])
    for capture in evidence.sources:
        lines = {excerpt.line for excerpt in capture.excerpts}
        if (
            capture.url.scheme != "https"
            or len(lines) != len(capture.excerpts)
            or any(sha(excerpt.text.encode()) != excerpt.sha256 for excerpt in capture.excerpts)
        ):
            raise ValueError("invalid scoped publisher excerpt provenance")
    return evidence.model_dump(mode="json")
