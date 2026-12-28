"""Replay specifically registered sealed records with their verified historical runtime."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess  # nosec B404
from functools import cache
from hashlib import file_digest, sha256
from pathlib import Path
from typing import Any

from .community_media import historical_privacy_labels, reviewed_media
from .content_inventory import atomic_private, verify_capture
from .models import PageMetadata
from .render import serialize_document

_REGISTRY = Path(__file__).with_name("sealed_source_replay_profiles.json")
_CHILD = """
import json
from pathlib import Path
import sys

package, capture, output, record = map(Path, sys.argv[1:5])
sys.path.insert(0, str(package.parent))
from html_to_markdown import __version__, source_review_jobs
from html_to_markdown.content_policy import load_content_policy
from html_to_markdown.curation import load_curation_policy

if (__version__ != sys.argv[5]
        or Path(source_review_jobs.__file__).parent != package
        or load_curation_policy().sha256 != sys.argv[6]
        or load_content_policy().policy_digest != sys.argv[7]):
    raise ValueError("historical source runtime or policy changed")
before = json.loads(record.read_bytes())
projection_path = sys.argv[8]
if projection_path:
    from html_to_markdown import source_existing_validation
    from html_to_markdown.enrichment.gates import request_hash

    recipe = json.loads(Path(projection_path).read_bytes())
    fields = {"kind", "input_sha256", "output_sha256", "input_text", "instructions", "calls"}
    if set(recipe) != fields or recipe["calls"] < 1:
        raise ValueError("invalid historical validation projection")
    if recipe["kind"] == "selected-source-validation":
        module, name = source_existing_validation, "_validation_request"
    elif recipe["kind"] == "source-admission-validation":
        module, name = source_review_jobs, "_request"
    else:
        raise ValueError("unsupported historical validation projection")
    original = getattr(module, name)
    seen = []

    def project(*args, **kwargs):
        packet = original(*args, **kwargs)
        if request_hash(packet) != recipe["input_sha256"]:
            return packet
        packet["input"][0]["content"][0]["text"] = recipe["input_text"]
        packet["instructions"] = recipe["instructions"]
        if request_hash(packet) != recipe["output_sha256"]:
            raise ValueError("historical validation request differs from its stored approval")
        seen.append(recipe["output_sha256"])
        return packet

    setattr(module, name, project)
    try:
        after = source_review_jobs.review_one(capture, output, record, "replay", None)
    finally:
        setattr(module, name, original)
    if len(seen) != recipe["calls"]:
        raise ValueError("historical validation projection did not match the original phases")
else:
    after = source_review_jobs.review_one(capture, output, record, "replay", None)
if after != before:
    raise ValueError("historical source replay changed the sealed admission")
"""


def _hash(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise ValueError("unsafe historical source replay file")
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _encoded(value: Any) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def _package_files(root: Path) -> dict[str, str]:
    return {
        file.relative_to(root).as_posix(): _hash(file)
        for file in root.rglob("*")
        if (file.is_file() or file.is_symlink()) and "__pycache__" not in file.parts
    }


def _origin_capture(capture: Path, saved: dict[str, Any], selected: dict[str, Any]) -> Path:
    if _hash(capture / "inventory.json") != selected["capture_inventory_sha256"]:
        raise ValueError("sealed historical source capture inventory changed")
    journal = saved.get("selected_existing_source")
    if journal is None:
        if selected.get("journal_sha256") is not None:
            raise ValueError("sealed historical selection journal is missing")
        origin = capture
    else:
        path = Path(journal["journal_path"])
        actual = _hash(path)
        if (
            actual != path.stem
            or actual != journal["journal_sha256"]
            or actual != selected["journal_sha256"]
        ):
            raise ValueError("sealed historical source selection journal changed")
        origin = Path(json.loads(path.read_bytes())["capture"])
    if _hash(origin / "inventory.json") != selected["origin_inventory_sha256"]:
        raise ValueError("sealed historical source origin inventory changed")
    item = saved["item"]
    for root in dict.fromkeys((origin, capture)):
        inventory = json.loads((root / "inventory.json").read_bytes())
        matches = [row for row in inventory["documents"] if row["identity"] == item["identity"]]
        if matches != [item]:
            raise ValueError("sealed historical source item differs between inventories")
        verify_capture(root, item)
    return origin


def _profile(
    state: Path, output: Path, identity: str, profile: dict[str, Any]
) -> tuple[Path, Path]:
    if sha256(_encoded(profile)).hexdigest() != identity:
        raise ValueError("sealed historical source replay profile changed")
    version = profile["version"]
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("invalid historical software version")
    installation = state / "software" / ("v" + version)
    receipt = installation / "install-receipt.private.json"
    if _hash(receipt) != profile["install_receipt_sha256"]:
        raise ValueError("historical software installation receipt changed")
    details = json.loads(receipt.read_bytes())
    module = Path(details["module"])
    venv = installation / "venv"
    if not (
        details["version"] == version
        and details["version_and_cli_verified"]
        and details["exact_locked_dependency_versions_verified"]
        and module.is_relative_to(venv)
        and _hash(module) == details["module_sha256"]
    ):
        raise ValueError("historical software installation is unverified")
    installed = _package_files(module.parent)
    if sha256(_encoded(installed)).hexdigest() != profile["installed_package_sha256"]:
        raise ValueError("historical software package changed")
    executable = venv / "bin" / "python"
    if _hash(executable.resolve()) != profile["python_sha256"]:
        raise ValueError("historical Python executable changed")
    package = output / "historical-package" / module.parent.name
    shutil.copytree(module.parent, package, ignore=shutil.ignore_patterns("__pycache__"))
    assets = state / "source-replay" / "profiles" / identity
    for name, expected in profile["policy_files"].items():
        if Path(name).name != name or not name.endswith((".json", ".json.gz")):
            raise ValueError("unexpected historical policy file")
        data = assets / name
        if _hash(data) != expected:
            raise ValueError("historical policy file changed")
        (package / name).write_bytes(data.read_bytes())
    if _package_files(package) != {**installed, **profile["policy_files"]}:
        raise ValueError("historical replay package differs from the verified profile")
    return executable, package


def _check_archived_ordinary_admission(saved: dict[str, Any]) -> None:
    # Keep the admission parser at the replay boundary.
    # pylint: disable=import-outside-toplevel
    from .enrichment.contracts import VALIDATOR_MODEL, ResponseEvidence
    from .enrichment.gates import request_hash
    from .source_boundary_review import parse_source_response, source_logical_request
    from .source_review import AdmissionValidation, validate_admission

    evidence = ResponseEvidence.model_validate(saved["phases"]["validation"])
    packet = source_logical_request(evidence)
    validation = parse_source_response(
        evidence, AdmissionValidation, VALIDATOR_MODEL, request_hash(packet)
    )
    validate_admission(
        saved["item"]["identity"], saved["binding_sha256"], saved["output_sha256"], validation
    )


def _verify_no_edit_recipe(
    state: Path, saved: dict[str, Any], record_digest: str, recipe: dict[str, Any]
) -> str:
    markers = {
        "selected_no_edit_hub_source": "independent_validator_receipt_sha256",
        "selected_no_edit_proxy_ce_source": "independent_validator_receipt_sha256",
        "selected_changed_media_label_source": "independent_validator_receipt_sha256",
        "selected_governed_k000153133": "exact_independent_validation_receipt_sha256",
    }
    if recipe.get("validator_kind") == "ordinary-admission":
        if any(key in saved for key in markers) or saved.get("privacy_feedback"):
            raise ValueError("historical ordinary admission custody changed")
        _check_archived_ordinary_admission(saved)
        kind = "ordinary-admission"
        expected = recipe["independent_validator_receipt_sha256"]
    else:
        (kind,) = [key for key in markers if key in saved]
        custody = saved[kind]
        if custody.get("new_editor_grants", custody.get("new_editor_allowances")) != 0:
            raise ValueError("historical source correction allowance changed")
        expected = custody[markers[kind]]
    receipt_path = state / "source-replay" / "receipts" / (expected + ".json")
    if _hash(receipt_path) != expected:
        raise ValueError("historical no-edit validator receipt changed")
    receipt = json.loads(receipt_path.read_bytes())
    validation = saved["phases"]["validation"]
    recipe_binding = (
        recipe["schema_version"],
        recipe["record_sha256"],
        recipe["independent_validator_receipt_sha256"],
        recipe["validation_response_sha256"],
        recipe["validated_output_sha256"],
    )
    verified_binding = (
        1,
        record_digest,
        expected,
        validation["response_sha256"],
        saved["output_sha256"],
    )
    if recipe_binding != verified_binding:
        raise ValueError("historical no-edit source recipe binding changed")
    if (
        receipt["verified"] is not True
        or receipt["publication_approved"] is not False
        or saved["enforcement_findings"] != 0
        or validation.get("error") is not None
    ):
        raise ValueError("historical no-edit document proof changed")
    return kind


def _render_selected_document(
    state: Path,
    capture: Path,
    output: Path,
    saved: dict[str, Any],
    record_digest: str,
    recipe_digest: str,
) -> None:
    recipe_path = state / "source-replay" / "recipes" / (recipe_digest + ".json")
    if _hash(recipe_path) != recipe_digest:
        raise ValueError("historical no-edit source recipe changed")
    recipe = json.loads(recipe_path.read_bytes())
    kind = _verify_no_edit_recipe(state, saved, record_digest, recipe)
    item = saved["item"]
    article = Path(item.get("published_path", item["article_path"]))
    if (
        article.is_absolute()
        or ".." in article.parts
        or article.parts[:2] != ("articles", "content")
    ):
        raise ValueError("unsafe historical no-edit document path")
    body = serialize_document(
        PageMetadata.model_validate(recipe["metadata"]), recipe["body"]
    ).encode()
    digest = sha256(body).hexdigest()
    expected = dict(saved["file_hashes"])
    if expected.pop(article.as_posix(), None) != digest:
        raise ValueError("historical no-edit document differs from its verified output")
    atomic_private(output / "reviewed" / article.relative_to("articles"), body)
    _render_selected_media(
        capture, output, saved, article, expected, kind, recipe.get("historical_label_layout")
    )


def _render_selected_media(
    capture: Path,
    output: Path,
    saved: dict[str, Any],
    article: Path,
    expected: dict[str, str],
    kind: str,
    layout: Any,
) -> None:
    originals = {media["sha256"]: Path(media["path"]) for media in saved["item"]["media"]}
    approved_transforms = {
        transform["output_sha256"]: (source, transform)
        for source, transform in saved.get("transforms", {}).items()
    }
    approved_labels: frozenset[tuple[str, tuple[int, ...], int]] = frozenset()
    if layout is not None:
        if layout != "device-intelligence/1" or kind != "selected_changed_media_label_source":
            raise ValueError("unexpected historical privacy label layout")
        approved_labels = frozenset(
            (label["text"], tuple(label["rectangle"]), label["size"])
            for _, transform in approved_transforms.values()
            for label in transform["labels"]
            if not label["text"].isascii() or "\n" in label["text"]
        )
    for filename, expected_digest in expected.items():
        asset = Path(filename)
        if asset.is_absolute() or ".." in asset.parts or asset.parent != article.parent / "assets":
            raise ValueError("unsafe historical reviewed media path")
        source_digest, transform = approved_transforms.get(expected_digest, (expected_digest, None))
        source = capture / originals[source_digest]
        if _hash(source) != source_digest:
            raise ValueError("historical reviewed media changed")
        review: dict[str, Any] = {"assets": {"captured": source_digest}}
        if transform is not None:
            review["asset_redactions"] = {"captured": transform}
        with historical_privacy_labels(approved_labels):
            data, _ = reviewed_media(source.read_bytes(), "captured", review)
        if sha256(data).hexdigest() != expected_digest:
            raise ValueError("historical media differs from its verified consumer output")
        atomic_private(output / "reviewed" / asset.relative_to("articles"), data)


@cache
def _registry() -> dict[str, Any]:
    registry: dict[str, Any] = json.loads(_REGISTRY.read_bytes())
    if registry["schema_version"] != 1:
        raise ValueError("unsupported sealed historical replay registry version")
    return registry


def replay_sealed_history(
    capture: Path, output: Path, record: Path, saved: dict[str, Any], digest: str
) -> dict[str, Any] | None:
    """Use a registered profile only for its exact admitted record and original capture."""
    registry = _registry()
    selected = registry["records"].get(digest)
    if selected is None:
        return None
    binding = saved["binding"]
    if (
        saved["disposition"] != "accepted"
        or saved["item"]["identity"] != selected["identity"]
        or _hash(record) != digest
        or binding["curation_policy_sha256"] != selected["curation_policy_sha256"]
        or binding["api_policy_sha256"] != selected["content_policy_sha256"]
    ):
        raise ValueError("registered historical replay scope does not match sealed source")
    origin = _origin_capture(capture, saved, selected)
    state = Path.home() / ".local" / "share" / "html-to-markdown"
    if exact_recipe := selected.get("no_edit_recipe_sha256"):
        _render_selected_document(state, capture, output, saved, digest, exact_recipe)
        return saved
    identifier = selected["profile_sha256"]
    profile = registry["profiles"][identifier]
    executable, package = _profile(state, output, identifier, profile)
    projection = ""
    if expected := selected.get("request_projection_sha256"):
        path = state / "source-replay" / "requests" / (expected + ".json")
        if _hash(path) != expected:
            raise ValueError("historical validation projection changed")
        projection = str(path)
    # The interpreter, script and all replay inputs are pinned before launching.
    try:
        subprocess.run(  # nosec B603
            [
                str(executable),
                "-I",
                "-B",
                "-c",
                _CHILD,
                str(package),
                str(origin),
                str(output),
                str(record),
                profile["version"],
                selected["curation_policy_sha256"],
                selected["content_policy_sha256"],
                projection,
            ],
            env={
                "HOME": str(Path.home()),
                "PATH": os.defpath,
                "HTML_TO_MARKDOWN_POLICY_STATE": str(output / "no-active-policy"),
            },
            stdin=subprocess.DEVNULL,
            shell=False,
            check=True,
            capture_output=True,
        )
    except subprocess.CalledProcessError as failure:
        raise ValueError("registered historical stock source replay failed") from failure
    if (
        _hash(record) != digest
        or _hash(capture / "inventory.json") != selected["capture_inventory_sha256"]
        or _hash(origin / "inventory.json") != selected["origin_inventory_sha256"]
    ):
        raise ValueError("registered historical source changed during replay")
    expected = {
        Path(path).relative_to("articles").as_posix(): value
        for path, value in saved["file_hashes"].items()
    }
    if _package_files(output / "reviewed") != expected:
        raise ValueError("historical source replay changed the reviewed output")
    return saved
