"""Finish a frozen source worklist without rediscovery or repeated dependency sweeps."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import platform
import shutil
import stat
import subprocess  # nosec B404
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from html_to_markdown.content_inventory import atomic_private
from html_to_markdown.content_policy import load_content_policy
from html_to_markdown.cross_queue_reviews import seed_review_batch
from html_to_markdown.curation import json_bytes, load_curation_policy
from html_to_markdown.enrichment.model_policy import POLICY_VERSION
from html_to_markdown.models import utc_now
from html_to_markdown.operation_mode import operation_mode
from html_to_markdown.policy_activation import require_active_cohort
from html_to_markdown.policy_transport import policy_repository, require_current_policy
from html_to_markdown.reference_repair_inputs import safe_file
from html_to_markdown.review_priorities import ReviewPriorities, load_priorities, select_records
from html_to_markdown.source_delivery import (
    receive_source_tree,
    reject_linked_path,
    source_destination,
)
from html_to_markdown.source_inputs import seal_source
from html_to_markdown.source_review import review_context_digest
from html_to_markdown.source_review_jobs import prepare_reviews, run_reviews
from html_to_markdown.urls import SOURCE_ROOTS

BATCH_SIZE = 8


def read_json(path: Path) -> dict[str, Any]:
    reject_linked_path(path)
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError("fixed review metadata must be an object")
    return value


def save_json(path: Path, value: dict[str, Any]) -> None:
    reject_linked_path(path)
    atomic_private(path, json_bytes(value))


def file_digest(path: Path) -> str:
    reject_linked_path(path)
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_pin(path: Path, expected: str) -> None:
    if file_digest(path) != expected:
        raise ValueError("frozen review input changed: " + str(path))


@contextmanager
def owned_lock(path: Path) -> Iterator[None]:
    reject_linked_path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "a+b") as lock:
        if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):
            raise ValueError("fixed review lock is not a regular file")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def next_batch(
    review: Path,
    identities: set[str],
    visited: set[str],
    priorities: ReviewPriorities | None = None,
) -> list[dict[str, Any]]:
    inventory = read_json(review / "review-inventory.json")
    order = priorities or ReviewPriorities()
    candidates = []
    for entry in inventory["documents"]:
        if "path" not in entry:
            continue
        saved = read_json(safe_file(review, entry["path"]))
        identity = saved["item"]["identity"]
        if identity != entry["identity"] or identity not in identities:
            raise ValueError("review record is outside frozen inventory")
        if identity in visited or saved["disposition"] in {"accepted", "policy_excluded"}:
            continue
        if saved.get("privacy_exhausted") or saved.get("cross_queue_evidence_blocked"):
            continue
        if saved.get("attempted_binding_sha256") == saved["binding_sha256"] and not (
            saved.get("retryable") or saved.get("cross_queue_storage_retryable")
        ):
            continue
        candidates.append((order.key(saved["item"]), entry))
    return [entry for _, entry in sorted(candidates, key=lambda row: row[0])[:BATCH_SIZE]]


def dispositions(capture: Path, review: Path, *, verified: bool = False) -> list[dict[str, Any]]:
    entries = read_json(review / "review-inventory.json")["documents"]
    records = {entry["identity"]: entry for entry in entries}
    result = []
    for item in read_json(capture / "inventory.json")["documents"]:
        entry = records.get(item["identity"], {})
        saved = read_json(safe_file(review, entry["path"])) if "path" in entry else item
        disposition = saved.get("disposition", "queued")
        if disposition == "accepted" and verified:
            outcome = "included"
        elif disposition == "policy_excluded" and verified:
            outcome = "independently_justified_exclusion"
        elif disposition in {"capture_error", "access_queue"} or not item.get(
            "capture_complete", True
        ):
            outcome = "capture_access_failure"
        else:
            outcome = "unresolved_review_exception"
        result.append(
            {
                "identity": item["identity"],
                "outcome": outcome,
                "source_disposition": disposition,
                "reason": saved.get("reason", "review_required"),
                "captured_at": item.get("captured_at"),
                "source_modified_at": item.get("source_modified_at"),
                "source_published_at": item.get("source_published_at"),
                "binding_sha256": saved.get("binding_sha256"),
                "error_class": saved.get("error_class"),
                "publication_approved": False,
            }
        )
    if len({row["identity"] for row in result}) != len(result):
        raise ValueError("duplicate frozen candidate identity")
    return result


def policy_pins() -> dict[str, Any]:
    api = load_content_policy()
    return {
        "curation_sha256": load_curation_policy().sha256,
        "api_policy_sha256": api.policy_digest,
        "api_catalog_sha256": api.catalog_digest,
        "model_policy_version": POLICY_VERSION,
    }


def freeze(
    worker: Path,
    queue: Path,
    output: Path,
    cohorts: list[str],
    priorities: ReviewPriorities | None = None,
) -> dict[str, Any]:
    sources = {}
    for cohort in cohorts:
        relative = Path(cohort)
        if relative.is_absolute() or ".." in relative.parts or len(relative.parts) != 2:
            raise ValueError("unsafe frozen source cohort")
        source = relative.name
        if source not in SOURCE_ROOTS or source in sources:
            raise ValueError("unknown or duplicate frozen source")
        capture = worker / relative / "capture"
        inventory = read_json(capture / "inventory.json")
        if inventory["binding"]["source"] != source or not inventory["completeness"]["enumeration"]:
            raise ValueError("frozen source enumeration is not complete")
        identities = [item["identity"] for item in inventory["documents"]]
        if len(set(identities)) != len(identities):
            raise ValueError("duplicate frozen candidate identity")
        sources[source] = {
            "cohort": cohort,
            "inventory_sha256": file_digest(capture / "inventory.json"),
            "queue_binding_sha256": file_digest(queue / relative / "capture-binding.json"),
            "identities": identities,
        }
    if set(sources) != set(SOURCE_ROOTS):
        raise ValueError("fixed corpus requires exactly four sources")
    manifest = {
        "schema_version": 1,
        "owner": "html-to-markdown-155",
        "purpose": "one finite manually initiated four-source review",
        "release_condition": "exact-receipt publication acceptance and required audit retention satisfied",
        "worker_root": str(worker),
        "queue_root": str(queue),
        "review_context_sha256": review_context_digest(),
        "policy": policy_pins(),
        "review_priorities": {
            "identities": sorted(priorities.identities),
            "urls": sorted(priorities.urls),
            "sha256": priorities.sha256,
        }
        if priorities
        else None,
        "controller_sha256": file_digest(Path(__file__)),
        "sources": sources,
        "batch_size": BATCH_SIZE,
        "recurring_triggers": False,
    }
    path = output / "frozen-inputs.private.json"
    if path.exists():
        if read_json(path) != manifest:
            raise ValueError("frozen review inputs or executor context changed")
    else:
        save_json(path, manifest)
    return manifest


# Keep the original review and independent source-return transaction in one checkpoint scope.
# pylint: disable-next=too-many-locals,too-many-statements
def run_fixed_reviews(
    worker: Path,
    queue: Path,
    output: Path,
    cohorts: list[str],
    priorities: ReviewPriorities | None = None,
) -> dict[str, Any]:
    with owned_lock(output / "controller.lock"), owned_lock(worker / "worker.lock"):
        require_active_cohort()
        require_current_policy(policy_repository())
        manifest = freeze(worker, queue, output, cohorts, priorities)
        ranking = priorities or ReviewPriorities()
        state_path = output / "review-state.private.json"
        state: dict[str, Any] = (
            read_json(state_path) if state_path.exists() else {"sources": {}, "batches": 0}
        )
        for source, pins in manifest["sources"].items():
            directory = worker / pins["cohort"]
            capture, review = directory / "capture", directory / "review"
            verify_pin(capture / "inventory.json", pins["inventory_sha256"])
            current = state["sources"].setdefault(source, {"visited": [], "state": "reviewing"})
            if current["state"] in {"source_verified", "source_verification_exception"}:
                continue
            identities, visited = set(pins["identities"]), set(current["visited"])
            if not visited <= identities or len(visited) != len(current["visited"]):
                raise ValueError("visited ledger is outside frozen inventory")
            pending = current.get("pending_batch", [])
            if (
                len(pending) > BATCH_SIZE
                or len(set(pending)) != len(pending)
                or not set(pending) <= identities
                or set(pending) & visited
            ):
                raise ValueError("pending batch is outside frozen worklist")
            prepare_reviews(capture, review)
            while True:
                verify_pin(capture / "inventory.json", pins["inventory_sha256"])
                if current.get("pending_batch"):
                    planned = current["pending_batch"]
                else:
                    planned = [
                        entry["identity"]
                        for entry in next_batch(review, identities, visited, ranking)
                    ]
                if not planned:
                    break
                current["pending_batch"] = planned
                state.update(at=utc_now(), state="reviewing", publication_complete=False)
                save_json(state_path, state)
                batch_priorities = ReviewPriorities(identities=frozenset(planned))
                seed_review_batch(
                    capture, review, worker, limit=len(planned), priorities=batch_priorities
                )
                eligible = [
                    path
                    for path in select_records(review, len(identities), batch_priorities)
                    if read_json(path)["item"]["identity"] in planned
                ]
                if eligible:
                    selected = select_records(review, len(eligible), batch_priorities)
                    if set(selected) != set(eligible):
                        raise ValueError("bounded source batch escaped frozen selection")
                    run_reviews(
                        capture,
                        review,
                        phase="all",
                        journal=worker / "journal",
                        limit=len(eligible),
                        priorities=batch_priorities,
                    )
                visited.update(planned)
                current.update(visited=sorted(visited), pending_batch=[])
                state["batches"] += 1
                save_json(state_path, state)
                save_json(
                    output / (source + "-dispositions.private.json"),
                    {"documents": dispositions(capture, review)},
                )
            current["state"] = "worklist_settled"
            save_json(state_path, state)
            sealed = output / "sealed" / source
            try:
                if not (sealed / "source-review-receipt.json").is_file():
                    seal_source(capture, review, sealed)
                digest = file_digest(sealed / "source-review-receipt.json")
                destination = source_destination(queue, pins["cohort"], digest)
                receive_source_tree(queue, pins["cohort"], digest, sealed)
            except (ValueError, OSError) as failure:
                current.update(
                    state="source_verification_exception", error_class=type(failure).__name__
                )
                save_json(
                    output / (source + "-verification-error.private.json"),
                    {"reason": str(failure), "publication_approved": False},
                )
                rows = dispositions(capture, review)
                current["counts"] = dict(Counter(row["outcome"] for row in rows))
                save_json(output / (source + "-dispositions.private.json"), {"documents": rows})
                save_json(state_path, state)
                continue
            reject_linked_path(sealed)
            shutil.rmtree(sealed)
            if sealed.exists():
                raise OSError("task-owned source staging cleanup failed")
            current.update(
                state="source_verified", receipt_sha256=digest, source_input=str(destination)
            )
            rows = dispositions(capture, review, verified=True)
            save_json(output / (source + "-dispositions.private.json"), {"documents": rows})
            current["counts"] = dict(Counter(row["outcome"] for row in rows))
            save_json(state_path, state)
        state.update(state="source_worklists_settled", at=utc_now(), publication_complete=False)
        save_json(state_path, state)
        return state


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker-root", type=Path, required=True)
    parser.add_argument("--queue-root", type=Path, required=True)
    parser.add_argument("--inference-queue", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cohort", action="append", required=True)
    parser.add_argument("--freeze-only", action="store_true")
    parser.add_argument("--priority-input", type=Path)
    parser.add_argument("--priority-sha256")
    parser.add_argument("--wait-for-owner", action="store_true")
    parser.add_argument("--owner-wait-seconds", type=float, default=1800)
    args = parser.parse_args()
    if platform.system() != "Linux":
        parser.error("durable corpus processing belongs on Ubuntu")
    for path in (args.worker_root, args.queue_root, args.inference_queue, args.output):
        if not path.is_absolute():
            parser.error("fixed review requires absolute private paths")
        reject_linked_path(path)
    if operation_mode(args.queue_root) != "manual":
        parser.error("fixed review requires manual operation mode")
    if args.owner_wait_seconds <= 0:
        parser.error("owner wait must be positive")
    if bool(args.priority_input) != bool(args.priority_sha256):
        parser.error("review priority input requires its exact digest")
    priorities = (
        load_priorities(args.priority_input, expected_sha256=args.priority_sha256)
        if args.priority_input
        else None
    )
    os.environ["HTML_TO_MARKDOWN_INFERENCE_QUEUE"] = str(args.inference_queue)
    os.umask(0o077)
    if args.freeze_only:
        result = freeze(args.worker_root, args.queue_root, args.output, args.cohort, priorities)
        print(
            json.dumps(
                {
                    "state": "frozen",
                    "candidates": sum(len(v["identities"]) for v in result["sources"].values()),
                }
            )
        )
        return
    deadline = time.monotonic() + args.owner_wait_seconds
    while True:
        try:
            subprocess.run(
                ["/usr/local/libexec/html-to-markdown-data-capacity", "40"],
                check=True,
                capture_output=True,
                timeout=30,
            )  # nosec B603
            result = run_fixed_reviews(
                args.worker_root, args.queue_root, args.output, args.cohort, priorities
            )
        except BlockingIOError:
            print(
                json.dumps(
                    {"state": "awaiting_original_worker_checkpoint", "workers_interrupted": False}
                ),
                flush=True,
            )
            if not args.wait_for_owner or time.monotonic() >= deadline:
                raise SystemExit(75) from None
            time.sleep(15)
        else:
            print(json.dumps(result, sort_keys=True))
            return


if __name__ == "__main__":
    main()
