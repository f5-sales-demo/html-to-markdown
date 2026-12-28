"""Bounded independent source receipt replay with immutable isolated inputs."""

from __future__ import annotations

import json
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import Any

from .content_inventory import atomic_private
from .content_policy import historical_api_replay
from .curation import historical_curation_replay
from .enrichment.analysis import sha
from .review_controller_compatibility import replay_provenance
from .sealed_source_replay import replay_sealed_history
from .source_relevance_route import copy_relevance_history

Replay = Callable[[Path, Path, Path, str, Any], dict[str, Any]]


def _verify_review_record(
    capture: Path,
    output: Path,
    record: dict[str, Any],
    replay: Replay,
    sealed_records: dict[str, str] | None,
) -> tuple[str, dict[str, str]] | None:
    if "path" not in record:
        return None
    path = output / record["path"]
    data = path.read_bytes()
    saved = json.loads(data)
    if saved["disposition"] not in {"accepted", "policy_excluded"}:
        return None
    historical_policy = historical_api = None
    if sealed_records is not None:
        if sha(data) != sealed_records.get(record["path"]):
            raise ValueError("source admission decision changed")
        historical_policy = saved["binding"].get("curation_policy_sha256")
        historical_api = saved["binding"].get("api_policy_sha256")
    # Replay into an isolated copy so verification never repairs its target.
    with tempfile.TemporaryDirectory(prefix="source-review-replay-") as directory:
        scratch = Path(directory)
        if (output / "media").exists():
            digests = {media["sha256"] for media in saved["item"]["media"]}
            digests.update(saved.get("file_hashes", {}).values())
            for digest in sorted(digests):
                for version in (2, 3):
                    cache = output / "media" / f"{digest}-native-{version}.json"
                    if cache.is_file():
                        atomic_private(scratch / "media" / cache.name, cache.read_bytes())
        copy_relevance_history(output, scratch, saved)
        copy = scratch / "document.json"
        atomic_private(copy, data)
        actual = (
            replay_sealed_history(capture, scratch, copy, saved, sha(data))
            if sealed_records is not None
            else None
        )
        if actual is None:
            with (
                historical_curation_replay(historical_policy),
                historical_api_replay(historical_api),
            ):
                actual = replay(capture, scratch, copy, "replay", None)
        if actual != saved:
            raise ValueError("source admission replay differs from receipt")
    expected = {}
    if saved["disposition"] == "accepted":
        for relative, digest in saved["file_hashes"].items():
            relative = Path(relative).relative_to("articles").as_posix()
            if sha((output / "reviewed" / relative).read_bytes()) != digest:
                raise ValueError("reviewed article or media bytes changed")
            expected[relative] = digest
    return saved["binding"]["request_context_sha256"], expected


def verify_source_reviews(
    capture: Path,
    output: Path,
    replay: Replay,
    *,
    sealed_records: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Replay independent complete admissions concurrently; inspect every retained byte."""
    inventory = json.loads((output / "review-inventory.json").read_bytes())
    expected = {}
    contexts: set[str] = set()
    with ThreadPoolExecutor(max_workers=4) as pool:
        try:
            # map yields original inventory order, independent of completion order.
            for result in pool.map(
                partial(
                    _verify_review_record,
                    capture,
                    output,
                    replay=replay,
                    sealed_records=sealed_records,
                ),
                inventory["documents"],
            ):
                if result is not None:
                    context, files = result
                    contexts.add(context)
                    expected.update(files)
        except BaseException:
            pool.shutdown(wait=True, cancel_futures=True)
            raise
    actual = {
        path.relative_to(output / "reviewed").as_posix(): sha(path.read_bytes())
        for path in (output / "reviewed").rglob("*")
        if path.is_file()
    }
    if expected != actual:
        raise ValueError("source reviewed inventory differs from accepted admissions")
    return {
        "accepted_files": expected,
        "inventory_sha256": sha((output / "review-inventory.json").read_bytes()),
        **replay_provenance(contexts),
    }
