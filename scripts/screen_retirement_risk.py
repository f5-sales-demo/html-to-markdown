"""Screen a finite refresh for independently reviewed retirement signals."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Any

from html_to_markdown.curation import json_bytes
from html_to_markdown.reference_repair_inputs import safe_file
from html_to_markdown.source_delivery import reject_linked_path
from html_to_markdown.urls import SOURCE_ROOTS

DIGEST = re.compile(r"[0-9a-f]{64}")


def load(path: Path, expected: str) -> dict[str, Any]:
    reject_linked_path(path)
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f"retirement screening input digest changed: {path.name}")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("retirement screening input must be an object")
    return value


def publication_date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        if "T" in value:
            return datetime.fromisoformat(value).date()
        return date.fromisoformat(value)
    except ValueError:
        return None


def cutoff_date(as_of: date) -> date:
    target = as_of.year - 4
    if as_of.month == 2 and as_of.day == 29 and target % 100 == 0 and target % 400 != 0:
        return date(target, 2, 28)
    return as_of.replace(year=target)


def index_evidence(
    records: Any, fields: tuple[str, ...] = (), extra_digests: tuple[str, ...] = ()
) -> dict[str, dict[str, str]]:
    if not isinstance(records, list):
        raise ValueError("retirement evidence must be a list")
    digests = ("binding_sha256", "receipt_sha256", *extra_digests)
    required = ("identity", *fields, *digests)
    index: dict[str, dict[str, str]] = {}
    for row in records:
        if not isinstance(row, dict) or set(row) != set(required):
            raise ValueError("invalid retirement evidence fields")
        if (
            any(not isinstance(row[key], str) or not row[key].strip() for key in required)
            or any(not DIGEST.fullmatch(row[key]) for key in digests)
            or row["identity"] in index
            or row.get("replacement_identity") == row["identity"]
        ):
            raise ValueError("invalid or duplicate retirement evidence")
        index[row["identity"]] = row
    return index


def evidence_indexes(value: dict[str, Any]) -> dict[str, dict[str, dict[str, str]]]:
    version = value.get("schema_version")
    if version not in (1, 2):
        raise ValueError("unsupported independently reviewed findings index")
    indexes = {"discrepancy": index_evidence(value.get("findings"))}
    if version == 2:
        indexes["publisher_replacement"] = index_evidence(
            value.get("publisher_replacements", []),
            ("replacement_identity",),
            ("replacement_binding_sha256",),
        )
        indexes["retired_dependency"] = index_evidence(
            value.get("retired_dependencies", []), ("dependency_id",)
        )
    return indexes


def by_identity(documents: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    indexed = {row["identity"]: row for row in documents}
    if len(documents) != len(indexed):
        raise ValueError("duplicate article identity")
    return indexed


def score(
    item: dict[str, Any],
    disposition: dict[str, Any],
    finding: dict[str, str] | None,
    as_of: date,
    cutoff: date,
) -> dict[str, Any]:
    published = publication_date(item.get("source_published_at"))
    age_known = published is not None and published <= as_of
    old = published is not None and published < cutoff
    binding_matches = finding is not None and finding["binding_sha256"] == disposition.get(
        "binding_sha256"
    )
    risk = int(old) + int(binding_matches)
    if not age_known:
        result = "review_publication_date"
    elif finding is not None and not binding_matches:
        result = "review_changed_source_binding"
    elif risk == 2:
        result = "retirement_candidate"
    elif old:
        result = "review_for_substantive_discrepancy"
    else:
        result = "below_retirement_threshold"
    return {
        "identity": item["identity"],
        "publication_date": published.isoformat() if published else None,
        "score": risk,
        "older_than_four_years": old if age_known else None,
        "verified_substantive_discrepancy": binding_matches,
        "independent_receipt_sha256": finding["receipt_sha256"]
        if finding and binding_matches
        else None,
        "screening_result": result,
    }


def source_rows(
    root: Path, worker: Path, source: str, pin: dict[str, Any], disposition_sha256: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    cohort = Path(pin["cohort"])
    if cohort.is_absolute() or len(cohort.parts) != 2 or cohort.name != source:
        raise ValueError("invalid frozen source cohort")
    inventory = load(
        safe_file(worker, (cohort / "capture/inventory.json").as_posix()), pin["inventory_sha256"]
    )
    if inventory["binding"]["source"] != source or not inventory["completeness"]["enumeration"]:
        raise ValueError("frozen inventory source enumeration is incomplete")
    items = by_identity(inventory["documents"])
    dispositions = by_identity(
        load(safe_file(root, f"{source}-dispositions.private.json"), disposition_sha256)[
            "documents"
        ]
    )
    identities = pin["identities"]
    if (
        len(identities) != len(items)
        or set(identities) != items.keys()
        or items.keys() != dispositions.keys()
    ):
        raise ValueError("retirement screening must cover the exact frozen identities")
    return items, dispositions


def frozen_rows(
    root: Path, manifest: dict[str, Any], pins: dict[str, str]
) -> dict[str, tuple[str, dict[str, Any], dict[str, Any]]]:
    worker = Path(manifest["worker_root"])
    if not worker.is_absolute():
        raise ValueError("frozen worker root must be absolute")
    rows: dict[str, tuple[str, dict[str, Any], dict[str, Any]]] = {}
    for source, pin in sorted(manifest["sources"].items()):
        items, dispositions = source_rows(root, worker, source, pin, pins[source])
        if rows.keys() & items.keys():
            raise ValueError("article identity appears in multiple frozen sources")
        for identity, item in sorted(items.items()):
            rows[identity] = (source, item, dispositions[identity])
    return rows


def replacement_status(evidence: dict[str, str], dispositions: dict[str, dict[str, Any]]) -> str:
    successor = dispositions.get(evidence["replacement_identity"])
    if (
        successor is None
        or successor.get("source_disposition") != "accepted"
        or successor.get("outcome") != "included"
    ):
        return "review_unverified_replacement"
    if successor.get("binding_sha256") != evidence["replacement_binding_sha256"]:
        return "review_changed_replacement_binding"
    return "priority_review"


def priority_signals(
    identity: str,
    dispositions: dict[str, dict[str, Any]],
    indexes: dict[str, dict[str, dict[str, str]]],
) -> dict[str, dict[str, str]]:
    result = {}
    for kind in ("publisher_replacement", "retired_dependency"):
        evidence = indexes[kind].get(identity)
        if evidence is None:
            continue
        status = "priority_review"
        if evidence["binding_sha256"] != dispositions[identity].get("binding_sha256"):
            status = "review_changed_source_binding"
        elif kind == "publisher_replacement":
            status = replacement_status(evidence, dispositions)
        result[kind] = {**evidence, "status": status}
        del result[kind]["identity"]
    return result


def screen(
    root: Path,
    frozen_sha256: str,
    findings_file: Path,
    findings_sha256: str,
    as_of: date,
) -> dict[str, Any]:
    manifest = load(safe_file(root, "frozen-inputs.private.json"), frozen_sha256)
    evidence = load(findings_file, findings_sha256)
    indexes = evidence_indexes(evidence)
    pins = evidence.get("disposition_sha256")
    if (
        manifest.get("schema_version") != 1
        or set(manifest["sources"]) != set(SOURCE_ROOTS)
        or not isinstance(pins, dict)
        or pins.keys() != manifest["sources"].keys()
    ):
        raise ValueError("retirement screening requires four pinned disposition reports")
    inputs = frozen_rows(root, manifest, pins)
    if any(index.keys() - inputs.keys() for index in indexes.values()):
        raise ValueError("retirement evidence is outside the frozen inventory")
    dispositions = {identity: row[2] for identity, row in inputs.items()}
    cutoff = cutoff_date(as_of)
    rows = []
    for identity, (source, item, disposition) in inputs.items():
        row = {
            "source": source,
            **score(item, disposition, indexes["discrepancy"].get(identity), as_of, cutoff),
        }
        if evidence["schema_version"] == 2:
            row["priority_signals"] = priority_signals(identity, dispositions, indexes)
        rows.append(row)
    report = {
        "schema_version": evidence["schema_version"],
        "as_of": as_of.isoformat(),
        "strictly_older_than": cutoff.isoformat(),
        "frozen_sha256": frozen_sha256,
        "evidence_index_sha256": findings_sha256,
        "disposition_sha256": pins,
        "counts": dict(Counter(row["screening_result"] for row in rows)),
        "articles": rows,
        "publication_approved": False,
    }
    if evidence["schema_version"] == 2:
        report["priority_counts"] = dict(
            Counter(
                kind
                for row in rows
                for kind, signal in row["priority_signals"].items()
                if signal["status"] == "priority_review"
            )
        )
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh-root", type=Path, required=True)
    parser.add_argument("--frozen-sha256", required=True)
    parser.add_argument("--findings-index", type=Path, required=True)
    parser.add_argument("--findings-sha256", required=True)
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    report = screen(
        args.refresh_root, args.frozen_sha256, args.findings_index, args.findings_sha256, args.as_of
    )
    # The caller chooses where to retain this private report. Never write to a frozen input.
    print(json_bytes(report).decode(), end="")


if __name__ == "__main__":
    main()
