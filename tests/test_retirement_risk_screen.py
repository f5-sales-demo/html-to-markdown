"""Check offline screening without changing frozen source dispositions."""

import json
import subprocess
import sys
from datetime import date
from hashlib import sha256
from pathlib import Path

import pytest

from html_to_markdown.urls import SOURCE_ROOTS

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/screen_retirement_risk.py"


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(value).encode()
    path.write_bytes(raw)
    return sha256(raw).hexdigest()


@pytest.fixture
def refresh(tmp_path):
    sources, dispositions, findings = {}, {}, []
    cases = [
        ("2022-12-23T23:00:00+00:00", "a", "a"),
        ("2022-12-24", "b", "b"),
        (None, "c", "c"),
        ("2020-02-29", "d", "e"),
    ]
    capture_root = tmp_path / "worker"
    for source, (published, current, reviewed) in zip(sorted(SOURCE_ROOTS), cases, strict=True):
        identity = f"{source}:example"
        cohort = f"capture-test/{source}"
        digest = write(
            capture_root / cohort / "capture/inventory.json",
            {
                "binding": {"source": source},
                "completeness": {"enumeration": True},
                "documents": [{"identity": identity, "source_published_at": published}],
            },
        )
        sources[source] = {"cohort": cohort, "inventory_sha256": digest, "identities": [identity]}
        dispositions[source] = write(
            tmp_path / f"{source}-dispositions.private.json",
            {
                "documents": [
                    {
                        "identity": identity,
                        "binding_sha256": current * 64,
                        "source_disposition": "accepted",
                        "outcome": "included" if current == "b" else "unresolved_review_exception",
                    }
                ]
            },
        )
        findings.append(
            {"identity": identity, "binding_sha256": reviewed * 64, "receipt_sha256": "0" * 64}
        )
    frozen = write(
        tmp_path / "frozen-inputs.private.json",
        {"schema_version": 1, "sources": sources, "worker_root": str(capture_root)},
    )
    index = tmp_path / "findings.private.json"
    evidence = write(
        index, {"schema_version": 1, "findings": findings, "disposition_sha256": dispositions}
    )
    return [
        sys.executable,
        str(SCRIPT),
        "--refresh-root",
        str(tmp_path),
        "--frozen-sha256",
        frozen,
        "--findings-index",
        str(index),
        "--findings-sha256",
        evidence,
        "--as-of",
        date(2026, 12, 24).isoformat(),
    ]


def test_screen_requires_age_and_exact_current_discrepancy(refresh):
    result = subprocess.run(refresh, check=True, capture_output=True)
    report = json.loads(result.stdout)
    assert report["publication_approved"] is False
    assert report["schema_version"] == 1
    assert "priority_counts" not in report
    assert all("priority_signals" not in row for row in report["articles"])
    assert report["strictly_older_than"] == "2022-12-24"
    assert [(row["score"], row["screening_result"]) for row in report["articles"]] == [
        (2, "retirement_candidate"),
        (1, "below_retirement_threshold"),
        (1, "review_publication_date"),
        (1, "review_changed_source_binding"),
    ]
    assert subprocess.run(refresh, check=True, capture_output=True).stdout == result.stdout


def test_screen_rejects_disposition_tampering(refresh, tmp_path):
    candidate = next(tmp_path.glob("*-dispositions.private.json"))
    candidate.write_text("{}")
    result = subprocess.run(refresh, check=False, capture_output=True)
    assert result.returncode != 0
    assert b"input digest changed" in result.stderr
    assert result.stdout == b""


@pytest.mark.parametrize(
    ("replacement_index", "source_binding", "successor_binding", "expected"),
    [
        (1, "a", "b", "priority_review"),
        (1, "a", "c", "review_changed_replacement_binding"),
        (1, "c", "b", "review_changed_source_binding"),
        (2, "a", "c", "review_unverified_replacement"),
        (4, "a", "c", "review_unverified_replacement"),
    ],
)
def test_priority_signals(refresh, replacement_index, source_binding, successor_binding, expected):
    args = list(refresh)
    index = Path(args[args.index("--findings-index") + 1])
    data = json.loads(index.read_bytes())
    first, second, third, fourth = [f"{source}:example" for source in sorted(SOURCE_ROOTS)]
    successor = [first, second, third, fourth, "outside-frozen-inventory"][replacement_index]
    data["schema_version"] = 2
    data["publisher_replacements"] = [
        {
            "identity": first,
            "binding_sha256": source_binding * 64,
            "receipt_sha256": "1" * 64,
            "replacement_identity": successor,
            "replacement_binding_sha256": successor_binding * 64,
        }
    ]
    data["retired_dependencies"] = [
        {
            "identity": second,
            "binding_sha256": "b" * 64,
            "receipt_sha256": "2" * 64,
            "dependency_id": "retired-procedure-component",
        },
        {
            "identity": fourth,
            "binding_sha256": "e" * 64,
            "receipt_sha256": "3" * 64,
            "dependency_id": "other-retired-component",
        },
    ]
    args[args.index("--findings-sha256") + 1] = write(index, data)
    report = json.loads(subprocess.run(args, check=True, capture_output=True).stdout)
    counts = {"retired_dependency": 1}
    if expected == "priority_review":
        counts["publisher_replacement"] = 1
    assert report["schema_version"] == 2
    assert report["priority_counts"] == counts
    assert report["publication_approved"] is False
    old, recent, _, stale = report["articles"]
    assert old["priority_signals"]["publisher_replacement"]["status"] == expected
    assert recent["score"] == 1
    assert recent["priority_signals"]["retired_dependency"]["status"] == "priority_review"
    assert (
        stale["priority_signals"]["retired_dependency"]["status"] == "review_changed_source_binding"
    )
