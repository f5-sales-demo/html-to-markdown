"""Admitted sources compose with the newest verified baseline without source loss."""

import copy
import json
import shutil
from pathlib import Path

import pytest
from test_source_refresh import prepare
from test_source_review_jobs import LocalClient
from test_vesctl_curation import BASE as DOCS_GUIDE_ROOT
from test_vesctl_curation import document

from html_to_markdown import combined_sources as combined
from html_to_markdown.archived_descendants import stale_archived_descendants
from html_to_markdown.combined_sources import combine_sources, verify_combined
from html_to_markdown.content_policy import load_content_policy
from html_to_markdown.curation import (
    CurationPolicy,
    curate_topics,
    json_bytes,
    load_curation_policy,
)
from html_to_markdown.enrichment.analysis import sha
from html_to_markdown.enrichment.engine import prepare as prepare_enrichment
from html_to_markdown.enrichment.engine import replay, verify_enrichment
from html_to_markdown.metadata import enrich_snapshot
from html_to_markdown.models import DiscoveredPage, PageMetadata, PageStatus
from html_to_markdown.package import (
    RELEASE_ASSET_NAMES,
    build_manifest,
    write_publication_receipt,
    write_release,
)
from html_to_markdown.refresh import _copy_article, verify_refresh
from html_to_markdown.render import serialize_document, split_document
from html_to_markdown.source_inputs import seal_source, verify_source
from html_to_markdown.source_review_jobs import prepare_reviews, run_reviews
from html_to_markdown.state import StateStore


def admitted(capture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, str]:
    path = capture / "inventory.json"
    inventory = json.loads(path.read_bytes())
    inventory["binding"] = {"source": "my-f5-com", "full": True}
    inventory["completeness"]["capture"] = True
    inventory["ended_at"] = "2026-11-10T00:03:00Z"
    path.write_text(json.dumps(inventory))
    review = tmp_path / "review"
    monkeypatch.setattr("html_to_markdown.source_review_jobs.CodexClient", LocalClient)
    prepare_reviews(capture, review)
    result = run_reviews(capture, review, phase="all", journal=tmp_path / "journal")
    assert not result["exceptions"]
    bundle = tmp_path / "bundle"
    seal_source(capture, review, bundle)
    return bundle, sha((bundle / "source-review-receipt.json").read_bytes())


def test_parent_supersession_keeps_child_article_and_its_assets(tmp_path: Path) -> None:
    # pylint: disable=protected-access
    parent = "content/docs-cloud-f5-com/parent"
    files = {
        f"{parent}/index.md": b"parent article",
        f"{parent}/assets/parent.png": b"parent asset",
        f"{parent}/child/index.md": b"child article",
        f"{parent}/child/assets/child.png": b"child asset",
        "content/docs-cloud-f5-com/other/index.md": b"unrelated article",
        "manifest.json": b"not a content file",
    }
    remaining = {
        f"{parent}/child/index.md": b"child article",
        f"{parent}/child/assets/child.png": b"child asset",
        "content/docs-cloud-f5-com/other/index.md": b"unrelated article",
    }
    superseded = {f"{parent}/index.md": {"disposition": "accepted"}}
    assert combined._retained_baseline(files, superseded) == remaining
    assert combined._retained_baseline(files, superseded, legacy_subtrees=True) == {
        "content/docs-cloud-f5-com/other/index.md": b"unrelated article"
    }

    selected = tmp_path / "selected"
    combined._write_files(
        selected, {name: data for name, data in files.items() if name.startswith("content/")}
    )
    combined._remove_article(selected, f"{parent}/index.md")
    assert combined._content_files(selected) == remaining


def test_stale_archives_do_not_extend_absolute_publisher_retirement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # pylint: disable=protected-access
    raw = copy.deepcopy(load_curation_policy().raw)
    topic = next(item for item in raw["topics"] if item["id"] == "vesctl-retired")
    archived = tmp_path / "published"
    parent = document(archived, "parent", "# Guide\n\nOriginal parent content.\n")
    stale = document(archived, "parent/stale", "# Guide\n\nAn older profile.\n")
    local_stale = document(archived, "parent/local-stale", "# Guide\n\nAn older profile.\n")
    for name in ("parent/stale", "parent/local-stale"):
        current = sha(b"# Guide\n\nA newer profile.\n")
        topic["documents"].append(
            {
                "url": DOCS_GUIDE_ROOT + name,
                "disposition": "keep",
                "input_sha256": current,
                "output_sha256": current,
                "source_sha256": sha(b"exact reviewed source"),
            }
        )
    linked = document(
        archived, "parent/linked", f"# Guide\n\nSee [profile]({DOCS_GUIDE_ROOT}parent/stale).\n"
    )
    good = document(
        archived, "reader", f"# Guide\n\nSee [publisher guide]({DOCS_GUIDE_ROOT}parent/linked).\n"
    )
    original_retired = document(archived, "parent/retired", "# Guide\n\nUse vesctl.\n")
    blocked = document(
        archived, "blocked", f"# Guide\n\nSee [required step]({DOCS_GUIDE_ROOT}parent/retired).\n"
    )
    local = document(
        archived, "local-reader", "# Guide\n\nSee [local](../parent/local-stale/index.md).\n"
    )
    policy = CurationPolicy(raw, sha(json_bytes(raw)))
    monkeypatch.setattr(combined, "load_curation_policy", lambda: policy)
    output = tmp_path / "selected"
    held = combined._prepare_retained_baseline(
        output,
        combined._content_files(archived),
        {parent.relative_to(archived).as_posix(): {"disposition": "accepted"}},
        combined.ARCHIVE_HOLD_SCOPE,
    )
    assert held == sorted(path.relative_to(archived).as_posix() for path in (stale, linked))
    assert all(
        (output / path.relative_to(archived)).is_file() for path in (local_stale, original_retired)
    )
    curate_topics(output, policy=policy)
    assert (output / good.relative_to(archived)).read_bytes() == good.read_bytes()
    assert not any(
        (output / path.relative_to(archived)).is_file()
        for path in (stale, linked, local_stale, local, blocked, original_retired)
    )


def test_archive_with_revoked_media_stays_in_retirement_graph(tmp_path: Path) -> None:
    raw = copy.deepcopy(load_curation_policy().raw)
    topics = {item["id"]: item for item in raw["topics"]}
    current = sha(b"# Guide\n\nA newer profile.\n")
    source = DOCS_GUIDE_ROOT + "parent/child"
    topics["vesctl-retired"]["documents"].append(
        {
            "url": source,
            "disposition": "keep",
            "input_sha256": current,
            "output_sha256": current,
            "source_sha256": sha(b"reviewed source"),
        }
    )
    archive = document(tmp_path, "parent/child", "# Guide\n\n![Profile](assets/old.png)\n")
    asset = archive.parent / "assets" / "old.png"
    asset.parent.mkdir()
    asset.write_bytes(b"archived image")
    topics["legacy-retired"]["media"].append(
        {"sha256": sha(asset.read_bytes()), "disposition": "remove", "reason": "retired control"}
    )
    reader = document(tmp_path, "reader", f"# Guide\n\nSee [profile]({source}).\n")
    policy = CurationPolicy(raw, sha(json_bytes(raw)))
    assert (
        stale_archived_descendants(
            tmp_path, {archive.relative_to(tmp_path).as_posix()}, policy, load_content_policy()
        )
        == []
    )
    curate_topics(tmp_path, policy=policy)
    assert not archive.exists() and not reader.exists()


def test_source_admission_is_sealed_and_replayed_before_combining(
    capture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle, pin = admitted(capture, tmp_path, monkeypatch)
    verify_source(bundle, pin)
    baseline, _, receipt = prepare(tmp_path / "baseline-fixture")
    output = tmp_path / "combined"
    state = combine_sources(baseline, {"my-f5-com": (bundle, pin)}, output, receipt)
    assert set(state["sources"]) == {"my-f5-com"}
    assert len(state["documents"]) == 3
    assert state["documents"]["content/docs-cloud-f5-com/a/index.md"]["kind"] == "published"
    assert state["documents"]["content/my-f5-com/K000123456/index.md"]["kind"] == "admitted"
    assert state["superseded_baseline_scope"] == combined.ARCHIVE_HOLD_SCOPE
    assert state["archived_descendant_holds"] == []
    verify_combined(output)
    marker = output / "refresh-state.json"
    original_marker = marker.read_bytes()
    legacy_state = json.loads(original_marker)
    legacy_state["archived_descendant_holds"] = ["content/docs-cloud-f5-com/a/index.md"]
    marker.write_bytes(json_bytes(legacy_state))
    with pytest.raises(ValueError, match="archived descendant hold decisions changed"):
        verify_combined(output)
    legacy_state.pop("archived_descendant_holds")
    legacy_state["superseded_baseline_scope"] = combined.ARTICLE_SCOPE
    marker.write_bytes(json_bytes(legacy_state))
    verify_combined(output)
    legacy_state.pop("superseded_baseline_scope")
    marker.write_bytes(json_bytes(legacy_state))
    verify_combined(output)
    marker.write_bytes(original_marker)
    manifest = json.loads((output / "manifest.json").read_bytes())
    assert manifest["schema_version"] == 2
    assert manifest["refresh"]["refreshed_sources"] == ["my-f5-com"]
    relative = "content/my-f5-com/K000123456/index.md"
    article = output / relative
    original = article.read_text()
    metadata, body = split_document(original)
    title = metadata["title"]
    assert isinstance(title, str)
    metadata["title"] = title + " tampered"
    article.write_text(serialize_document(PageMetadata.model_validate(metadata), body))
    altered_state = json.loads(original_marker)
    altered_state["files"][relative] = sha(article.read_bytes())
    marker.write_bytes(json_bytes(altered_state))
    with pytest.raises(ValueError, match="publication metadata differs from its exact replay"):
        verify_combined(output)
    marker.write_bytes(original_marker)
    article.write_text(original.replace("30 seconds", "40 seconds"))
    with pytest.raises(ValueError, match="body|metadata|inventory"):
        verify_combined(output)


def test_admission_pin_and_selected_source_cannot_be_swapped(
    capture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle, pin = admitted(capture, tmp_path, monkeypatch)
    baseline, _, receipt = prepare(tmp_path / "baseline-fixture")
    with pytest.raises(ValueError, match="digest"):
        combine_sources(baseline, {"my-f5-com": (bundle, "0" * 64)}, tmp_path / "bad-pin", receipt)
    with pytest.raises(ValueError, match="another source"):
        combine_sources(baseline, {"www-f5-com": (bundle, pin)}, tmp_path / "bad-source", receipt)


def test_refresh_and_enrichment_verify_preserved_source_chain_separately(
    capture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle, pin = admitted(capture, tmp_path, monkeypatch)
    baseline, _, receipt = prepare(tmp_path / "baseline-fixture")
    output = tmp_path / "combined"
    combine_sources(baseline, {"my-f5-com": (bundle, pin)}, output, receipt)
    artifact = tmp_path / "enrichment.json"
    clean = tmp_path / "release-baseline"
    clean.mkdir()
    for name in (*RELEASE_ASSET_NAMES, "publication.json"):
        shutil.copy2(baseline / name, clean / name)
    prepare_enrichment(
        output, clean, artifact, tag="content-20261002T000100Z", receipt_sha256=receipt
    )
    result = replay(output, artifact, sha(artifact.read_bytes()))
    assert result["counts"]["fallback"] == 3
    verify_enrichment(output)
    verify_refresh(output)
    store = StateStore(output / "state.sqlite")
    try:
        write_release(
            output, build_manifest(output, store, "2026-10-02T00:00:00Z", "2026-11-10T00:03:00Z")
        )
    finally:
        store.close()
    manifest = json.loads((output / "manifest.json").read_bytes())
    assert manifest["refresh"]["source_inputs"]["my-f5-com"]["admission_sha256"] == pin
    assert manifest["enrichment"]["artifact_sha256"] == sha(artifact.read_bytes())
    source = output / ".enrichment/curated/.refresh/sources/my-f5-com/source-review-receipt.json"
    source.write_text("changed")
    with pytest.raises(ValueError, match="digest"):
        verify_enrichment(output)


def replacement_baseline(capture, tmp_path, monkeypatch):

    inventory_path = capture / "inventory.json"
    inventory = json.loads(inventory_path.read_bytes())
    for item in inventory["documents"]:
        item["captured_at"] = "2026-11-10T00:00:00Z"
    inventory_path.write_text(json.dumps(inventory))
    bundle, pin = admitted(capture, tmp_path, monkeypatch)
    baseline, _, _ = prepare(tmp_path / "retained-fixture")
    relative = "content/my-f5-com/K000123456/index.md"
    _copy_article(bundle, baseline, relative)
    path = baseline / relative
    meta, body = split_document(path.read_text())
    old_body = body + "\n```yaml\napiVersion: v1 spec: collapsed: true\n```\n"
    path.write_text(serialize_document(PageMetadata.model_validate(meta), old_body))
    store = StateStore(baseline / "state.sqlite")
    try:
        store.discover([DiscoveredPage(source_id="my-f5-com", url=meta["url"])])
        store.mark(meta["url"], PageStatus.SUCCESS, output_path=relative, digest=sha(old_body))
        with store.connection:
            store.connection.execute(
                "UPDATE pages SET last_success_at=?", ("2026-11-01T00:00:00Z",)
            )
        enrich_snapshot(baseline, store)
        write_release(
            baseline,
            build_manifest(baseline, store, "2026-10-02T00:00:00Z", "2026-11-01T00:01:00Z"),
        )
        write_publication_receipt(
            baseline,
            tag="content-20261101T000100Z",
            source_commit="a" * 40,
            created_at="2026-11-01T00:00:00Z",
            published_at="2026-11-01T00:01:00Z",
        )
    finally:
        store.close()
    return baseline, sha((baseline / "publication.json").read_bytes()), bundle, pin, relative


def test_verified_replacement_resolves_bad_old_baseline_before_policy_validation(
    capture, tmp_path, monkeypatch
):

    baseline, receipt, bundle, pin, relative = replacement_baseline(capture, tmp_path, monkeypatch)
    original_validation = combined.validate_content_policy

    def reject_old_extraction(root, *args, **kwargs):
        path = root / relative
        if path.exists() and "collapsed: true" in path.read_text():
            raise ValueError("retained extraction defect remains")
        return original_validation(root, *args, **kwargs)

    monkeypatch.setattr(combined, "validate_content_policy", reject_old_extraction)
    output = tmp_path / "resolved"
    state = combine_sources(baseline, {"my-f5-com": (bundle, pin)}, output, receipt)
    assert relative in state["superseded_baseline"]
    assert state["documents"][relative]["kind"] == "admitted"
    assert not (output / ".refresh/baseline-curated" / relative).exists()
    assert "collapsed: true" not in (output / relative).read_text()
    verify_combined(output)
    state["superseded_baseline"] = {}
    (output / "refresh-state.json").write_text(json.dumps(state))
    with pytest.raises(ValueError, match="superseded baseline source decisions changed"):
        verify_combined(output)


def test_replacement_builds_are_identical_across_metadata_media_aliases_and_archive(
    capture, tmp_path, monkeypatch
):
    baseline, receipt, bundle, pin, _ = replacement_baseline(capture, tmp_path, monkeypatch)
    first, second = tmp_path / "first", tmp_path / "second"
    combine_sources(baseline, {"my-f5-com": (bundle, pin)}, first, receipt)
    combine_sources(baseline, {"my-f5-com": (bundle, pin)}, second, receipt)
    names = [
        "manifest.json",
        "refresh-state.json",
        "curation-audit.json",
        "SHA256SUMS",
        "html-to-markdown-content.tar.gz",
    ]
    names += [
        p.relative_to(first).as_posix() for p in (first / "content").rglob("*") if p.is_file()
    ]
    for name in names:
        assert (first / name).read_bytes() == (second / name).read_bytes(), name


def test_changed_controller_provenance_cannot_bypass_combined_upstream_replay(
    capture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle, pin = admitted(capture, tmp_path, monkeypatch)
    baseline, _, receipt = prepare(tmp_path / "baseline-fixture")
    output = tmp_path / "combined"
    state = combine_sources(baseline, {"my-f5-com": (bundle, pin)}, output, receipt)
    state["sources"]["my-f5-com"]["review_compatibility"] = {
        "registry_sha256": "0" * 64,
        "controller_sha256": "1" * 64,
        "prior_request_context_sha256": ["2" * 64],
    }
    (output / "refresh-state.json").write_text(json.dumps(state))
    with pytest.raises(ValueError, match="controller compatibility provenance"):
        verify_combined(output)


def test_invented_source_transition_cannot_bypass_combined_upstream_replay(
    capture, tmp_path, monkeypatch
):
    bundle, pin = admitted(capture, tmp_path, monkeypatch)
    baseline, _, receipt = prepare(tmp_path / "baseline-fixture")
    output = tmp_path / "combined"
    state = combine_sources(baseline, {"my-f5-com": (bundle, pin)}, output, receipt)
    state["sources"]["my-f5-com"]["review_compatibility_transition"] = {
        "source_receipt_sha256": pin,
        "source_and_decisions_unchanged": True,
    }
    (output / "refresh-state.json").write_bytes(json_bytes(state))
    with pytest.raises(ValueError, match="provenance transition"):
        verify_combined(output)
