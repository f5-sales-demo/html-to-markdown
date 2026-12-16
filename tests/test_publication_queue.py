"""Publication progresses through source review and enrichment with visible gates."""

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

from html_to_markdown.publication_queue import advance_publication, stage_publication


@pytest.fixture(autouse=True)
def deployed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "html_to_markdown.publication_queue.require_current_policy", lambda _: "a" * 40
    )
    monkeypatch.setattr(
        "html_to_markdown.publication_queue.deployed_revision",
        lambda: {"publication_sha256": "b" * 64},
    )


def test_private_coordinator_waits_for_source_then_mac_then_qualified_software(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("html_to_markdown.publication_queue.platform.system", lambda: "Linux")
    assert advance_publication(tmp_path)["state"] == "waiting_for_source_reviews"
    root = tmp_path / ".publication"
    job = root / "job-test"
    job.mkdir()
    (job / "publication-job.json").write_text(json.dumps({"baseline_receipt_sha256": "b" * 64}))
    (root / "current-job.json").write_text(json.dumps({"job": "job-test", "fingerprint": "a" * 64}))
    assert advance_publication(tmp_path)["state"] == "waiting_for_mac_enrichment"
    (job / "validated-enrichment.json").write_text("{}")
    assert advance_publication(tmp_path)["state"] == "waiting_for_qualified_software_commit"
    calls = []

    def stage(path: Path, source_commit: str) -> dict[str, str]:
        calls.append((path, source_commit))
        return {"tag": "content-test"}

    monkeypatch.setattr(
        "html_to_markdown.publication_queue.stage_publication",
        stage,
    )
    assert advance_publication(tmp_path, source_commit="a" * 40)["state"] == "staged"
    assert calls == [(job, "a" * 40)]


def test_superseded_job_is_retained_and_never_staged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("html_to_markdown.publication_queue.platform.system", lambda: "Linux")
    root = tmp_path / ".publication"
    job = root / "job-old"
    job.mkdir(parents=True)
    (root / "current-job.json").write_text(json.dumps({"job": "job-old"}))
    (job / "publication-job.json").write_text(json.dumps({"baseline_receipt_sha256": "a" * 64}))
    (job / "validated-enrichment.json").write_text("private preserved evidence")
    monkeypatch.setattr(
        "html_to_markdown.publication_queue.stage_publication",
        lambda *args, **kwargs: pytest.fail("superseded input must not stage"),
    )
    assert (
        advance_publication(tmp_path, source_commit="c" * 40)["state"]
        == "waiting_for_source_reviews"
    )
    assert (job / "superseded.json").exists()
    assert (job / "validated-enrichment.json").read_text() == "private preserved evidence"


def test_draft_publication_requires_enrichment_before_any_github_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("html_to_markdown.publication_queue.platform.system", lambda: "Linux")
    (tmp_path / "publication-job.json").write_text("{}")
    with pytest.raises(ValueError, match="initial enrichment"):
        stage_publication(tmp_path, source_commit="a" * 40)


def test_queued_publication_cannot_progress_after_policy_supersession(tmp_path, monkeypatch):
    monkeypatch.setattr("html_to_markdown.publication_queue.platform.system", lambda: "Linux")
    state = tmp_path / ".publication"
    job = state / "job-old"
    job.mkdir(parents=True)
    (state / "current-job.json").write_text(json.dumps({"job": "job-old"}))
    (job / "publication-job.json").write_text(json.dumps({"baseline_receipt_sha256": "b" * 64}))
    (job / "validated-enrichment.json").write_text("preserved")

    def superseded(_):
        raise ValueError("merged policy was superseded")

    monkeypatch.setattr("html_to_markdown.publication_queue.require_current_policy", superseded)
    monkeypatch.setattr(
        "html_to_markdown.publication_queue.stage_publication",
        lambda *a, **k: pytest.fail("stale policy must not stage"),
    )
    with pytest.raises(ValueError, match="superseded"):
        advance_publication(tmp_path, source_commit="a" * 40)
    assert (job / "validated-enrichment.json").read_text() == "preserved"


def test_publication_workflow_serializes_and_rechecks_latest_baseline() -> None:
    workflow = (
        Path(__file__).parents[1] / ".github/workflows/publish-reviewed-content.yml"
    ).read_text()
    assert "group: content-snapshot" in workflow
    assert workflow.count('test "$(jq -er .publication_sha256') == 3
    assert "verify-publication" in workflow
    assert "--draft=false --latest=false" in workflow
    assert "retention-days: 90" in workflow
    assert "candidate/.admission" not in workflow


@pytest.mark.parametrize(
    ("setting", "release_status", "expected"),
    [
        ("disabled", "immutable", ["settings"]),
        ("unreadable", "immutable", ["settings"]),
        ("enabled", "mutable", ["settings", "promote", "release"]),
        ("enabled", "draft", ["settings", "promote", "release"]),
        ("enabled", "wrong-tag", ["settings", "promote", "release"]),
        ("enabled", "unreadable", ["settings", "promote", "release"]),
        ("enabled", "immutable", ["settings", "promote", "release", "deploy"]),
    ],
)
def test_publication_checks_actual_immutability_before_promote_and_deploy(
    tmp_path: Path, setting: str, release_status: str, expected: list[str]
) -> None:
    workflow = yaml.safe_load(
        (Path(__file__).parents[1] / ".github/workflows/publish-reviewed-content.yml").read_text()
    )
    (step,) = (
        item
        for item in workflow["jobs"]["publish"]["steps"]
        if item.get("name") == "Promote candidate and deploy its exact receipt"
    )
    gh = tmp_path / "gh"
    gh.write_text(
        r"""#!/usr/bin/env bash
set -euo pipefail
case "$1 $2" in
  "api repos/f5-sales-demo/html-to-markdown/immutable-releases")
    echo settings >> calls
    case "$TEST_SETTING" in
      enabled) echo '{"enabled":true}' ;;
      disabled) echo '{"enabled":false}' ;;
      *) exit 1 ;;
    esac
    ;;
  "release edit") echo promote >> calls ;;
  "api repos/f5-sales-demo/html-to-markdown/releases/tags/$CANDIDATE_TAG")
    echo release >> calls
    case "$TEST_RELEASE" in
      immutable) printf '{"tag_name":"%s","draft":false,"immutable":true}\n' "$CANDIDATE_TAG" ;;
      mutable) printf '{"tag_name":"%s","draft":false,"immutable":false}\n' "$CANDIDATE_TAG" ;;
      draft) printf '{"tag_name":"%s","draft":true,"immutable":true}\n' "$CANDIDATE_TAG" ;;
      wrong-tag) echo '{"tag_name":"content-other","draft":false,"immutable":true}' ;;
      *) exit 1 ;;
    esac
    ;;
  "workflow run") echo deploy >> calls ;;
  *) exit 99 ;;
esac
"""
    )
    gh.chmod(0o700)
    curl = tmp_path / "curl"
    curl.write_text(
        r"""#!/usr/bin/env bash
printf '{"publication_sha256":"%s"}\n' "$BASELINE_SHA256"
"""
    )
    curl.chmod(0o700)
    checked = subprocess.run(
        ["bash", "-c", step["run"]],
        cwd=tmp_path,
        env={
            **os.environ,
            "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"],
            "REPOSITORY": "f5-sales-demo/html-to-markdown",
            "CANDIDATE_TAG": "content-20261216T193000Z",
            "RECEIPT_SHA256": "c" * 64,
            "BASELINE_SHA256": "b" * 64,
            "TEST_SETTING": setting,
            "TEST_RELEASE": release_status,
        },
        capture_output=True,
        check=False,
    )
    assert (checked.returncode == 0) == (expected[-1] == "deploy"), checked.stderr
    assert (tmp_path / "calls").read_text().splitlines() == expected
