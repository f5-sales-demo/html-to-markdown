"""Screen a finite refresh for older articles with independently reviewed discrepancies."""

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


def findings_index(value: dict[str, Any]) -> dict[str, dict[str, str]]:
    if value.get("schema_version") != 1 or not isinstance(value.get("findings"), list):
        raise ValueError("unsupported independently reviewed findings index")
    findings = {}
    for row in value["findings"]:
        if not isinstance(row, dict) or set(row) != {
            "identity",
            "binding_sha256",
            "receipt_sha256",
        }:
            raise ValueError("invalid reviewed substantive discrepancy")
        identity = row["identity"]
        if (
            not isinstance(identity, str)
            or not identity
            or identity in findings
            or any(
                not isinstance(row[key], str) or not DIGEST.fullmatch(row[key])
                for key in ("binding_sha256", "receipt_sha256")
            )
        ):
            raise ValueError("invalid or duplicate reviewed substantive discrepancy")
        findings[identity] = row
    return findings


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


def screen(
    root: Path,
    frozen_sha256: str,
    findings_file: Path,
    findings_sha256: str,
    as_of: date,
) -> dict[str, Any]:
    manifest = load(safe_file(root, "frozen-inputs.private.json"), frozen_sha256)
    evidence = load(findings_file, findings_sha256)
    findings = findings_index(evidence)
    pins = evidence.get("disposition_sha256")
    if (
        manifest.get("schema_version") != 1
        or set(manifest["sources"]) != set(SOURCE_ROOTS)
        or not isinstance(pins, dict)
        or pins.keys() != manifest["sources"].keys()
    ):
        raise ValueError("retirement screening requires four pinned disposition reports")
    worker = Path(manifest["worker_root"])
    if not worker.is_absolute():
        raise ValueError("frozen worker root must be absolute")
    cutoff = cutoff_date(as_of)
    rows = []
    seen: set[str] = set()
    for source, pin in sorted(manifest["sources"].items()):
        items, dispositions = source_rows(root, worker, source, pin, pins[source])
        if seen.intersection(items):
            raise ValueError("article identity appears in multiple frozen sources")
        seen.update(items)
        for identity, item in sorted(items.items()):
            result = score(item, dispositions[identity], findings.get(identity), as_of, cutoff)
            rows.append({"source": source, **result})
    if findings.keys() - seen:
        raise ValueError("reviewed discrepancy is outside the frozen inventory")
    return {
        "schema_version": 1,
        "as_of": as_of.isoformat(),
        "strictly_older_than": cutoff.isoformat(),
        "frozen_sha256": frozen_sha256,
        "evidence_index_sha256": findings_sha256,
        "disposition_sha256": pins,
        "counts": dict(Counter(row["screening_result"] for row in rows)),
        "articles": rows,
        "publication_approved": False,
    }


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
