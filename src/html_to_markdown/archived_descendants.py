"""Bound stale archive inputs during article-scoped baseline selection."""

from collections import defaultdict
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from .curation import (
    CurationPolicy,
    _topic_inputs,
    _TopicInput,
    canonical,
    media_inventory,
    retirement_preflight,
)
from .vesctl_curation import VesctlFilter, VesctlResult, destinations


def _publisher_dependencies(
    links: list[str], omitted: dict[str, set[Path]], policy: CurationPolicy
) -> set[Path]:
    targets: set[Path] = set()
    for link in links:
        parsed = urlsplit(link)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or policy.excludes(link):
            return set()
        resolved = omitted.get(canonical(link))
        if not resolved:
            return set()
        targets.update(resolved)
    return targets


def _local_targets(output: Path, path: Path, links: set[str]) -> set[Path]:
    targets: set[Path] = set()
    for link in links:
        parsed = urlsplit(link)
        if parsed.scheme or parsed.netloc or not parsed.path:
            continue
        relative = unquote(parsed.path)
        origin = output if relative.startswith("content/") else path.parent
        target = (origin / relative).resolve()
        targets.update((target, target / "index.md"))
    return targets


def _retired_body_or_media(policy: CurationPolicy, path: Path, source: str, body: str) -> bool:
    if policy.retired(body, url=source):
        return True
    return any(
        policy.media_review(topic, item["sha256"] or "", source, path).get("disposition")
        == "remove"
        for item in media_inventory(path, body)
        for topic in ("legacy-retired", "appstack-retired", "vesctl-retired")
    )


def _stale_paths(
    originals: list[_TopicInput],
    policy: CurationPolicy,
    engine: VesctlFilter,
    retired: set[Path],
    plans: dict[Path, VesctlResult],
) -> set[Path]:
    omitted: dict[str, set[Path]] = defaultdict(set)
    for path, metadata, _ in originals:
        if plans[path].omit:
            source = str(metadata["url"])
            omitted[canonical(source)].add(path)
            omitted[canonical(str(metadata.get("canonical_url") or source))].add(path)

    stale: set[Path] = set()
    dependencies: dict[Path, set[Path]] = {}
    for path, metadata, body in originals:
        plan = plans[path]
        if not plan.omit or path in retired or len(plan.findings) != 1:
            continue
        source = str(metadata["url"])
        if policy.excludes(source) or policy.excludes(str(metadata.get("canonical_url") or source)):
            continue
        if _retired_body_or_media(policy, path, source, body):
            continue
        finding = plan.findings[0]
        if finding["reason"] == "unreviewed_changed_dependency":
            identity = engine.canonical(source)
            decision = engine.decisions.get(engine.aliases.get(identity, identity))
            if decision and decision["disposition"] == "keep" and decision.get("source_sha256"):
                stale.add(path)
        elif finding["reason"] == "unresolved_authored_dependencies":
            resolved = _publisher_dependencies(finding["urls"], omitted, policy)
            if resolved:
                dependencies[path] = resolved

    while resolved_paths := {
        path for path, targets in dependencies.items() if path not in stale and targets <= stale
    }:
        stale.update(resolved_paths)
    return stale


def stale_archived_descendants(
    output: Path, candidates: set[str], policy: CurationPolicy, api_policy: Any
) -> list[str]:
    """Hold newly visible copies whose blockers are only stale reviewed keep inputs.

    A stale archive stays unavailable locally. Its presence alone cannot turn
    an externally linked publisher identity into a newly retired destination.
    """
    engine = policy.vesctl
    if not candidates or engine is None:
        return []
    originals, _, _ = _topic_inputs(output, policy, api_policy)
    retired, plans, _ = retirement_preflight(output, originals, policy)
    held = {
        path
        for path in _stale_paths(originals, policy, engine, retired, plans)
        if path.relative_to(output).as_posix() in candidates
    }
    if not held:
        return []
    local = set()
    for path, _, body in originals:
        plan = plans[path]
        links = set(destinations(body)) | set(destinations(plan.body))
        links.update(link for row in plan.findings for link in row.get("urls", []))
        local.update(_local_targets(output, path, links))
    # Keep a local link target visible to the normal fail-closed graph.
    return sorted(
        path.relative_to(output).as_posix() for path in held if path.resolve() not in local
    )
