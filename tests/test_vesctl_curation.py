"""Whole-document guards, dependency isolation and snapshot replay."""

import copy
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from html_to_markdown.cli import app
from html_to_markdown.curation import (
    CurationPolicy,
    blocks,
    curate_topics,
    digest,
    json_bytes,
    load_curation_policy,
)
from html_to_markdown.legacy_curation import LegacyFilter
from html_to_markdown.models import PageMetadata
from html_to_markdown.render import serialize_document, split_document
from html_to_markdown.state import StateStore
from html_to_markdown.vesctl_curation import VesctlFilter

BASE = "https://docs.cloud.f5.com/docs-v2/platform/how-to/"


def document(root: Path, name: str, body: str, **metadata: object) -> Path:
    path = root / "content/docs-cloud-f5-com/platform/how-to" / name / "index.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        serialize_document(
            PageMetadata.model_validate(
                {
                    "sourceId": "docs-cloud-f5-com",
                    "url": BASE + name,
                    "title": "Independent guide",
                    "slug": name,
                    "category": "Guides",
                    **metadata,
                }
            ),
            body,
        )
    )
    return path


@pytest.mark.parametrize(
    "value",
    [
        "vesctl",
        "VeScTl",
        "%76%65%73%63%74%6c",
        "%2576esctl",
        "v&#101;sctl",
        "v&amp;#101;sctl",
        r"\u0076esctl",
        r"v\x65sctl",
        r"ves\ctl",
    ],
)
@pytest.mark.parametrize(
    "location", ["body", "title", "description", "tags", "code", "link", "caption"]
)
def test_original_mentions_remove_whole_page(tmp_path: Path, value: str, location: str) -> None:
    body = "# Guide\n\nKeep an independent networking explanation.\n"
    metadata: dict[str, Any] = {}
    if location in {"title", "description"}:
        metadata[location] = value
    elif location == "tags":
        metadata["tags"] = [value]
    elif location == "code":
        body += f"\n```sh\n{value}\n```\n"
    elif location == "link":
        body += f"\n[tool](https://example.org/{value})\n"
    elif location == "caption":
        body += f"\n![{value}](assets/picture.png)\n"
    else:
        body += value + "\n"
    path = document(tmp_path, "new", body, **metadata)
    audit = curate_topics(tmp_path)
    assert not path.exists()
    assert audit["counts"] == {"keep": 0, "remove": 1, "omit": 0}
    stage = next(s for s in audit["documents"][0]["stages"] if s["topic"] == "vesctl-retired")
    assert stage["output_sha256"] is None
    assert stage["original_sha256"]


def test_original_guard_precedes_appstack_erasure(tmp_path: Path) -> None:
    path = document(
        tmp_path, "mixed", "# Guide\n\nIndependent network.\n\n- AppStack uses vesctl.\n"
    )
    appstack = load_curation_policy().appstack
    assert appstack is not None
    assert (
        appstack.transform(split_document(path.read_text())[1], BASE + "mixed").body.find("vesctl")
        == -1
    )
    assert curate_topics(tmp_path)["counts"]["remove"] == 1


def test_new_dependency_is_omitted_without_transitive_block_deletion(tmp_path: Path) -> None:
    retired = "https://www.f5.com/products/distributed-cloud-services/distributed-cloud-waf"
    path = document(tmp_path, "changed", f"# Procedure\n\nFollow [required setup]({retired}).\n")
    unrelated = document(tmp_path, "unrelated", "# Network\n\nKeep subnet routes.\n")
    audit = curate_topics(tmp_path)
    assert not path.exists() and unrelated.exists()
    assert audit["counts"] == {"keep": 1, "remove": 0, "omit": 1}


def test_reviewed_dependency_guards_and_reapplication(tmp_path: Path) -> None:
    raw = copy.deepcopy(load_curation_policy().raw)
    topic = next(t for t in raw["topics"] if t["id"] == "vesctl-retired")
    target = "https://www.f5.com/products/distributed-cloud-services/distributed-cloud-waf"
    before = f"# Guide\n\nKeep routes. See [product]({target}).\n"
    after = "# Guide\n\nKeep routes.\n"
    topic["documents"].append(
        {
            "url": BASE + "reviewed",
            "disposition": "keep",
            "input_sha256": digest(before.encode()),
            "output_sha256": digest(after.encode()),
            "replacements": [
                {"source": f" See [product]({target}).", "destination": "", "count": 1}
            ],
        }
    )
    policy = CurationPolicy(raw, digest(json_bytes(raw)))
    path = document(tmp_path, "reviewed", before)
    audit = curate_topics(tmp_path, policy=policy)
    assert split_document(path.read_text())[1] == after
    assert [s["topic"] for s in audit["documents"][0]["stages"]] == [
        "legacy-retired",
        "smsv2-current",
        "appstack-retired",
        "vesctl-retired",
        "terraform-provider-current",
    ]
    assert curate_topics(tmp_path, policy=policy)["counts"]["keep"] == 1
    path.write_text(
        serialize_document(
            PageMetadata.model_validate(split_document(path.read_text())[0]),
            before + "\nChanged step.\n",
        )
    )
    assert curate_topics(tmp_path, policy=policy)["counts"]["omit"] == 1


@pytest.mark.parametrize("valid_guard", [True, False])
def test_reviewed_structural_dependency_guard(tmp_path: Path, valid_guard: bool) -> None:
    raw = copy.deepcopy(load_curation_policy().raw)
    topic = next(t for t in raw["topics"] if t["id"] == "vesctl-retired")
    target = BASE + "retired-optional"
    topic["retired_urls"].append(target)
    after = "# Guide\n\nKeep the required step.\n"
    before = after + f"\nSee the [optional guide]({target}).\n"
    block = blocks(before)[-1]
    topic["documents"].append(
        {
            "url": BASE + "reviewed-structural",
            "disposition": "keep",
            "input_sha256": digest(before.encode()),
            "output_sha256": digest(after.encode()),
            "block_removals": [
                {"location": block.location, "sha256": block.sha256 if valid_guard else "0" * 64}
            ],
        }
    )
    policy = CurationPolicy(raw, digest(json_bytes(raw)))
    path = document(tmp_path, "reviewed-structural", before)
    audit = curate_topics(tmp_path, policy=policy)
    if valid_guard:
        assert audit["counts"]["keep"] == 1
        assert split_document(path.read_text())[1] == after
        assert curate_topics(tmp_path, policy=policy)["counts"]["keep"] == 1
    else:
        assert audit["counts"]["omit"] == 1
        assert not path.exists()


def test_derived_relationship_is_pruned_without_omitting_source(tmp_path: Path) -> None:
    path = document(
        tmp_path,
        "independent",
        "# Guide\n\nKeep useful steps.\n",
        related_documents=[
            {
                "relation": "configure",
                "title": "Vesctl",
                "canonical_url": BASE + "volt-automation/vesctl",
                "source_id": "docs-cloud-f5-com",
                "stable_path": "platform/how-to/volt-automation/vesctl",
            }
        ],
    )
    assert curate_topics(tmp_path)["counts"]["keep"] == 1
    assert split_document(path.read_text())[0]["related_documents"] == []


def test_offline_rechecks_carried_and_restored_content(tmp_path: Path) -> None:
    document(tmp_path, "keep", "# Guide\n\nKeep useful subnet routes.\n")
    path = document(tmp_path, "retire", "# Guide\n\nUse vesctl.\n")
    original = path.read_text()
    store = StateStore(tmp_path / "state.sqlite")
    store.close()
    runner = CliRunner()
    first = runner.invoke(app, ["curate-content", "--output", str(tmp_path)])
    assert first.exit_code == 0, first.output
    artifacts = {
        p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file() and p.suffix != ".sqlite"
    }
    assert runner.invoke(app, ["curate-content", "--output", str(tmp_path)]).exit_code == 0
    assert artifacts == {
        p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file() and p.suffix != ".sqlite"
    }
    path.write_text(original)
    assert runner.invoke(app, ["curate-content", "--output", str(tmp_path)]).exit_code == 0
    assert not path.exists()


def test_confirmed_image_reference_removes_entire_page(tmp_path: Path) -> None:
    raw = copy.deepcopy(load_curation_policy().raw)
    topic = next(t for t in raw["topics"] if t["id"] == "vesctl-retired")
    image = b"reviewed image containing retired commands"
    topic["media"].append({"sha256": digest(image), "disposition": "remove"})
    policy = CurationPolicy(raw, digest(json_bytes(raw)))
    path = document(
        tmp_path, "image-only", "# Guide\n\nIndependent text.\n\n![Commands](assets/commands.png)\n"
    )
    (path.parent / "assets").mkdir()
    (path.parent / "assets/commands.png").write_bytes(image)
    assert curate_topics(tmp_path, policy=policy)["counts"]["remove"] == 1
    assert not path.exists() and not (path.parent / "assets/commands.png").exists()


@pytest.mark.parametrize(
    "variant", ["reviewed", "global", "stale", "retained", "authored", "unbound"]
)
def test_exact_reviewed_media_removal_precedes_dependency_closure(
    tmp_path: Path, variant: str
) -> None:
    raw = copy.deepcopy(load_curation_policy().raw)
    legacy = next(topic for topic in raw["topics"] if topic["id"] == "legacy-retired")
    vesctl = next(topic for topic in raw["topics"] if topic["id"] == "vesctl-retired")
    name = "scoped-media-removal"
    url = BASE + name
    kept = "# Guide\n\nRetain the current network procedure.\n"
    before = kept + "\n![Retired diagram](assets/diagram.png)\n"
    if variant == "authored":
        before += "\nvesctl is documented here.\n"
    path = document(tmp_path, name, before)
    document(tmp_path, "inbound-link", f"# Related guide\n\nSee [the guide]({url}).\n")
    assets = path.parent / "assets"
    assets.mkdir()
    image = assets / "diagram.png"
    image.write_bytes(b"simulated retired screenshot")
    metadata, original = split_document(path.read_text())
    preview_body = original if variant == "retained" else kept
    proof = {"renewal_binding_sha256": "a" * 64, "renewal_validation_sha256": "b" * 64}
    legacy_row: dict[str, Any] = {
        "url": url,
        "disposition": "keep",
        "input_sha256": digest(original.encode()),
        "source_sha256": LegacyFilter.source_digest(metadata, original),
        "output_sha256": digest(preview_body.encode()),
        **proof,
    }
    if variant != "retained":
        legacy_row["block_removals"] = [
            {"location": block.location, "sha256": block.sha256}
            for block in blocks(original)
            if block.kind == "paragraph" and "Retain the" not in block.text
        ]
    legacy["documents"].append(legacy_row)
    vesctl["documents"].append(
        {
            "url": url,
            "disposition": "keep",
            "input_sha256": digest(preview_body.encode()),
            "output_sha256": digest(preview_body.encode()),
            "source_sha256": VesctlFilter.source_digest(metadata, preview_body),
            **(proof if variant != "unbound" else {}),
        }
    )
    removal: dict[str, Any] = {"sha256": digest(image.read_bytes()), "disposition": "remove"}
    if variant != "global":
        removal["documents"] = [url]
    vesctl["media"].append(removal)
    if variant == "stale":
        path.write_text(
            serialize_document(
                PageMetadata.model_validate(metadata), original + "\nChanged step.\n"
            )
        )
    policy = CurationPolicy(raw, digest(json_bytes(raw)))

    audit = curate_topics(tmp_path, policy=policy)
    if variant == "reviewed":
        assert audit["counts"]["keep"] == 2
        assert split_document(path.read_text())[1] == kept
        assert not image.exists()
    else:
        assert audit["counts"]["remove"] == 1
        assert audit["counts"]["omit"] == 1
        assert not path.exists()


def test_reviewed_appstack_media_removal_is_checked_before_publication(tmp_path: Path) -> None:
    """Use one exact independent approval across the staged removal and early guards."""
    raw = copy.deepcopy(load_curation_policy().raw)
    topics = {topic["id"]: topic for topic in raw["topics"]}
    name = "reviewed-media-order"
    url = BASE + name
    kept = "# Guide\n\nRetain the current network procedure.\n"
    path = document(tmp_path, name, kept + "\n![Retired diagram](assets/diagram.png)\n")
    image = path.parent / "assets/diagram.png"
    image.parent.mkdir()
    image.write_bytes(b"simulated retired screenshot")
    dependent = document(tmp_path, "inbound", f"# Related guide\n\nSee [the guide]({url}).\n")
    meta, original = split_document(path.read_text())
    expected_hash, source_hash = digest(kept.encode()), digest(original.encode())
    shared = {
        "url": url,
        "disposition": "keep",
        "renewal_binding_sha256": "c" * 64,
        "renewal_validation_sha256": "d" * 64,
        "input_sha256": source_hash,
        "output_sha256": source_hash,
        "reason": "independently_validated_current_source",
    }
    topics["legacy-retired"]["documents"].append(
        {**shared, "source_sha256": LegacyFilter.source_digest(meta, original)}
    )
    topics["smsv2-current"]["documents"].append({**shared, "media_review_required": True})
    diagram = blocks(original)[-1]
    topics["appstack-retired"]["documents"].append(
        {
            **shared,
            "output_sha256": expected_hash,
            "review_index": 1,
            "block_removals": [{"location": diagram.location, "sha256": diagram.sha256}],
        }
    )
    topics["vesctl-retired"]["documents"].append(
        {
            **shared,
            "input_sha256": expected_hash,
            "output_sha256": expected_hash,
            "source_sha256": VesctlFilter.source_digest(meta, kept),
        }
    )
    for topic in topics.values():
        topic["media"].append(
            {"sha256": digest(image.read_bytes()), "disposition": "remove", "documents": [url]}
        )
    policy = CurationPolicy(raw, digest(json_bytes(raw)))

    audit = curate_topics(tmp_path, policy=policy)
    assert audit["counts"]["keep"] == 2
    assert split_document(path.read_text())[1] == kept
    assert dependent.exists()
    assert not image.exists()


def test_unknown_dependency_is_checked_before_appstack_removal(tmp_path: Path) -> None:
    target = "https://www.f5.com/products/distributed-cloud-services/distributed-cloud-waf"
    path = document(
        tmp_path,
        "required",
        f"# Guide\n\nKeep routes.\n\n- AppStack requires [product]({target}).\n",
    )
    assert curate_topics(tmp_path)["counts"]["omit"] == 1
    assert not path.exists()


def test_dynamic_dependency_precedes_all_topic_edits(tmp_path: Path) -> None:
    linker = document(
        tmp_path,
        "a-linker",
        f"# Network\n\nKeep routes.\n\n- AppStack uses [setup]({BASE}z-setup).\n",
    )
    setup = document(tmp_path, "z-setup", "# Setup\n\nUse vesctl for provisioning.\n")
    unrelated = document(tmp_path, "independent", "# Network\n\nKeep independent subnets.\n")
    audit = curate_topics(tmp_path)
    assert not linker.exists() and not setup.exists() and unrelated.exists()
    assert audit["counts"] == {"keep": 1, "remove": 1, "omit": 1}
