"""Keep qualified successor releases and prior handoff custody independently bound."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from test_checkpoint_source_handoff import handoff, pair

import html_to_markdown


def installed_pair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, successor: str, previous: str
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    prefix = tmp_path / "software" / ("v" + successor) / "venv"
    module = prefix / "lib/site-packages/html_to_markdown/__init__.py"
    module.parent.mkdir(parents=True)
    module.write_bytes(b"qualified successor")
    old_python = {"__init__.py": handoff.sha(b"qualified previous")}
    previous_controller = handoff.sha(handoff.json_bytes(old_python))
    controller = handoff.sha(handoff.json_bytes({"__init__.py": handoff.sha(module.read_bytes())}))
    native = {"schema_version": 1, "executor_sha256": "e" * 64, "model_policy_sha256": "f" * 64}
    prior = {
        "version": previous,
        "source_commit": "a" * 40,
        "native_executor_sha256": native["executor_sha256"],
        "model_policy_sha256": native["model_policy_sha256"],
        "assets": {"f5_html_to_markdown-" + previous + "-py3-none-any.whl": {"sha256": "b" * 64}},
        "source_file_sha256": {"html_to_markdown/__init__.py": old_python["__init__.py"]},
    }
    entry = {
        "software_tag": "v" + previous,
        "source_commit": prior["source_commit"],
        "wheel_sha256": "b" * 64,
        "controller_sha256": previous_controller,
        "request_context_sha256": "c" * 64,
    }
    (module.parent / "source_review_compatibility.json").write_text(
        json.dumps({"controller_sha256": controller, "previous": [entry]})
    )
    release = {
        "version": successor,
        "source_commit": "d" * 40,
        "two_independent_builds_byte_identical": True,
        "downloaded_assets_match_independent_builds": True,
        "release_ci": "success",
        "native_executor_sha256": native["executor_sha256"],
        "model_policy_sha256": native["model_policy_sha256"],
        "source_file_sha256": {"html_to_markdown/__init__.py": handoff.sha(module.read_bytes())},
    }
    cohort = {
        "both_hosts_installation_verified": True,
        "source_commit": release["source_commit"],
        "version": successor,
        "controller_sha256": controller,
        "native_executor_sha256": native["executor_sha256"],
    }
    monkeypatch.setattr(html_to_markdown, "__file__", str(module))
    monkeypatch.setattr(html_to_markdown, "__version__", successor)
    monkeypatch.setattr(handoff.sys, "prefix", str(prefix))
    monkeypatch.setattr(handoff, "controller_digest", lambda: controller)
    monkeypatch.setattr(handoff, "contract", lambda: deepcopy(native))
    return release, prior, cohort


@pytest.mark.parametrize("successor,previous", [("1.14.60", "1.14.59"), ("1.14.61", "1.14.60")])
def test_supported_pair_checks_actual_installed_files_and_previous_wheel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, successor: str, previous: str
) -> None:
    release, prior, cohort = installed_pair(tmp_path, monkeypatch, successor, previous)
    selected = handoff.qualified_previous(release, prior, cohort)
    assert selected["software_tag"] == "v" + previous
    assert selected["source_commit"] == prior["source_commit"]
    prior["assets"]["f5_html_to_markdown-" + previous + "-py3-none-any.whl"]["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="custody"):
        handoff.qualified_previous(release, prior, cohort)


@pytest.mark.parametrize(
    "successor,previous",
    [
        ("1.14.61", "1.14.59"),
        ("1.14.62", "1.14.61"),
        ("1.14.60", "1.14.58"),
        ("1.14.59", "1.14.60"),
    ],
)
def test_unqualified_pairs_fail_before_installation_or_metadata_write(
    successor: str, previous: str
) -> None:
    with pytest.raises(ValueError, match="qualified"):
        handoff.qualified_previous({"version": successor}, {"version": previous}, {})


@pytest.mark.parametrize("version", ["1.14.59", "1.14.60"])
def test_predecessor_argv_matches_exact_selected_version(version: str) -> None:
    handoff.require_predecessor_argv(
        ["/owned/software/v" + version + "/venv/bin/python", "-B", "/controller"], version
    )
    for executable in [
        "/owned/software/v1.14.58/venv/bin/python",
        "software/v" + version + "/venv/bin/python",
        "/owned/software/v" + version + "/venv/bin/python-suffix",
    ]:
        with pytest.raises(ValueError, match="predecessor"):
            handoff.require_predecessor_argv([executable, "-B", "/controller"], version)


def completed_transition(root: Path) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    before, after, previous = pair()
    old = handoff.transition(before, after, previous)
    handoff.save(root / "frozen-inputs.private.json", before)
    handoff.save(root / "executor-transition-qualified.private.json", old)
    handoff.commit_transition(root, after, old)
    next_manifest = deepcopy(after)
    next_manifest[handoff.CONTEXT] = "c" * 64
    new = handoff.transition(
        after,
        next_manifest,
        {"request_context_sha256": after[handoff.CONTEXT], "software_tag": "v1.14.60"},
    )
    return old, next_manifest, new


def test_second_transition_retains_one_exact_original_and_retry_adds_no_snapshot(
    tmp_path: Path,
) -> None:
    old, after, new = completed_transition(tmp_path)
    raw = (tmp_path / "executor-transition-intent.private.json").read_bytes()
    ledger = b'{"batches":46,"sources":{"docs":{"visited":["a"],"pending_batch":["b"]}}}'
    (tmp_path / "review-state.private.json").write_bytes(ledger)
    handoff.save(tmp_path / "executor-transition-qualified.private.json", new)
    handoff.commit_transition(tmp_path, after, new)
    handoff.commit_transition(tmp_path, after, new)
    history = list((tmp_path / "executor-transition-history").glob("*.json"))
    assert len(history) == 1
    assert history[0].name == handoff.sha(raw) + ".json" and history[0].read_bytes() == raw
    assert handoff.read(history[0]) == old
    assert (tmp_path / "review-state.private.json").read_bytes() == ledger
    assert handoff.read(tmp_path / "frozen-inputs.private.json") == after


def test_changed_historical_receipt_fails_before_replacing_current_intent(tmp_path: Path) -> None:
    _, after, new = completed_transition(tmp_path)
    path = tmp_path / "executor-transition-intent.private.json"
    original = path.read_bytes()
    history = tmp_path / "executor-transition-history"
    history.mkdir(exist_ok=True)
    (history / (handoff.sha(original) + ".json")).write_bytes(b"changed historical custody")
    frozen = (tmp_path / "frozen-inputs.private.json").read_bytes()
    with pytest.raises(ValueError, match="historical"):
        handoff.commit_transition(tmp_path, after, new)
    assert path.read_bytes() == original
    assert (tmp_path / "frozen-inputs.private.json").read_bytes() == frozen


def test_linked_history_root_cannot_receive_or_replace_receipts(tmp_path: Path) -> None:
    _, after, new = completed_transition(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / "executor-transition-history").symlink_to(outside, target_is_directory=True)
    original = (tmp_path / "executor-transition-intent.private.json").read_bytes()
    with pytest.raises(ValueError):
        handoff.commit_transition(tmp_path, after, new)
    assert not list(outside.iterdir())
    assert (tmp_path / "executor-transition-intent.private.json").read_bytes() == original


def test_failed_history_storage_preserves_current_manifest_and_retry_is_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, after, new = completed_transition(tmp_path)
    frozen = (tmp_path / "frozen-inputs.private.json").read_bytes()
    original = (tmp_path / "executor-transition-intent.private.json").read_bytes()
    write = handoff.atomic_private

    def interrupted(path: Path, raw: bytes) -> None:
        if path.parent.name == "executor-transition-history":
            raise OSError("injected history storage failure")
        write(path, raw)

    with monkeypatch.context() as patch:
        patch.setattr(handoff, "atomic_private", interrupted)
        with pytest.raises(OSError):
            handoff.commit_transition(tmp_path, after, new)
    assert (tmp_path / "frozen-inputs.private.json").read_bytes() == frozen
    assert (tmp_path / "executor-transition-intent.private.json").read_bytes() == original
    handoff.commit_transition(tmp_path, after, new)
    assert len(list((tmp_path / "executor-transition-history").glob("*.json"))) == 1
