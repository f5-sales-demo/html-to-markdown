"""Transfer a qualified frozen source review after a fully saved batch."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import importlib.util
import json
import os
import platform
import stat
import subprocess  # nosec B404
import sys
import tempfile
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Any

from html_to_markdown.content_inventory import atomic_private
from html_to_markdown.curation import json_bytes
from html_to_markdown.inference_executor_contract import contract
from html_to_markdown.policy_activation import controller_digest
from html_to_markdown.reference_repair_inputs import safe_file
from html_to_markdown.source_delivery import reject_linked_path

OWNER = "html-to-markdown-155"
CONTEXT = "review_context_sha256"
SUPPORTED_RELEASE_PAIRS = frozenset({("1.14.60", "1.14.59"), ("1.14.61", "1.14.60")})
TRANSITION_RECEIPTS = frozenset(
    {
        "executor-transition-qualified.private.json",
        "executor-transition-intent.private.json",
        "executor-transition-committed.private.json",
    }
)


def read(path: Path) -> dict[str, Any]:
    reject_linked_path(path)
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError("handoff metadata must be an object")
    return value


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def save(path: Path, value: dict[str, Any]) -> None:
    reject_linked_path(path)
    raw = json_bytes(value)
    if path.name in TRANSITION_RECEIPTS and path.exists():
        original = path.read_bytes()
        if original != raw:
            if json.loads(original).get("owner") != OWNER:
                raise ValueError("previous transition receipt belongs to another owner")
            directory = path.parent / "executor-transition-history"
            reject_linked_path(directory)
            directory.mkdir(exist_ok=True, mode=0o700)
            history = directory / (sha(original) + ".json")
            reject_linked_path(history)
            if history.exists():
                if history.read_bytes() != original:
                    raise ValueError("historical transition receipt changed")
            else:
                atomic_private(history, original)
    atomic_private(path, raw)


def qualified_versions(release: dict[str, Any], prior: dict[str, Any]) -> tuple[str, str]:
    successor, previous = release.get("version"), prior.get("version")
    if (
        not isinstance(successor, str)
        or not isinstance(previous, str)
        or (successor, previous) not in SUPPORTED_RELEASE_PAIRS
    ):
        raise ValueError("handoff supports only explicitly qualified adjacent release pairs")
    return successor, previous


def require_predecessor_argv(argv: list[str], previous: str) -> None:
    if (
        len(argv) < 3
        or argv[1] != "-B"
        or not Path(argv[0]).is_absolute()
        or Path(argv[0]).parts[-5:] != ("software", "v" + previous, "venv", "bin", "python")
    ):
        raise ValueError("original source executable is not the qualified predecessor")


@contextmanager
def lease(path: Path) -> Iterator[None]:
    reject_linked_path(path)
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise ValueError("handoff lock must be a regular file")
    with os.fdopen(descriptor, "a+b") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def transition(
    before: dict[str, Any], after: dict[str, Any], previous: dict[str, Any]
) -> dict[str, Any]:
    if before.get("schema_version") != 1 or before.get("batch_size") != 8:
        raise ValueError("unsupported frozen review contract")
    if before.get("owner") != OWNER or before.get("recurring_triggers") is not False:
        raise ValueError("handoff requires the original manual owner")
    if before.get(CONTEXT) != previous.get("request_context_sha256"):
        raise ValueError("previous request context is not qualified")
    old = {key: value for key, value in before.items() if key != CONTEXT}
    new = {key: value for key, value in after.items() if key != CONTEXT}
    if old != new or before[CONTEXT] == after.get(CONTEXT):
        raise ValueError("handoff permits only a qualified review-context change")
    if len(before["sources"]) != 4:
        raise ValueError("handoff requires all four frozen sources")
    old_bytes, new_bytes = json_bytes(before), json_bytes(after)
    reconstructed = dict(after, **{CONTEXT: before[CONTEXT]})
    if json_bytes(reconstructed) != old_bytes:
        raise ValueError("previous frozen inputs cannot be reconstructed losslessly")
    return {
        "owner": OWNER,
        "purpose": "qualified executor transition without changing frozen source inputs",
        "release_condition": "corpus acceptance and required audit retention",
        "old_manifest_sha256": sha(old_bytes),
        "new_manifest_sha256": sha(new_bytes),
        "previous_request_context_sha256": before[CONTEXT],
        "current_request_context_sha256": after[CONTEXT],
        "previous_release": previous,
        "changed_fields": [CONTEXT],
        "original_manifest_losslessly_reconstructable": True,
        "allowances_reset": False,
        "publication_approved": False,
    }


def checkpoint(state: dict[str, Any]) -> bool:
    sources = state.get("sources", {})
    return bool(sources) and all(not value.get("pending_batch") for value in sources.values())


def process(pid: int) -> tuple[bytes, str]:
    root = Path("/proc") / str(pid)
    command = (root / "cmdline").read_bytes()
    fields = (root / "stat").read_text().rsplit(")", 1)[1].split()
    return command, fields[19]


def has_exited(pid: int, identity: tuple[bytes, str]) -> bool:
    try:
        current = process(pid)
        state = (Path("/proc") / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[0]
    except FileNotFoundError:
        return True
    if current[1] != identity[1]:
        raise ValueError("source process identity changed")
    if state in {"Z", "X"}:
        return True
    if current != identity:
        raise ValueError("source process identity changed")
    return False


def outstanding(queue: Path) -> int:
    return sum(read(path)["state"] != "received" for path in queue.glob("*/*/state.json"))


def await_boundary(
    output: Path, queue: Path, pid: int, identity: tuple[bytes, str], wait: float
) -> Iterator[dict[str, Any]]:
    """Yield only while the model-admission lease protects a completed batch."""
    first = read(output / "review-state.private.json")["batches"]
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if process(pid) != identity:
            raise ValueError("original source process changed before handoff")
        state = read(output / "review-state.private.json")
        if state["batches"] > first and checkpoint(state):
            try:
                with lease(queue / "orchestrator.lock"):
                    # A new batch may already be preparing locally. The held lease
                    # prevents its client constructor from launching model futures.
                    if outstanding(queue):
                        raise ValueError("native requests remain outstanding at checkpoint")
                    yield state
                    return
            except BlockingIOError:
                pass
        time.sleep(0.25)
    raise TimeoutError("no fully saved source checkpoint became available")


def original_manifest(output: Path, previous_context: str) -> dict[str, Any]:
    before = read(output / "frozen-inputs.private.json")
    prior_transition = output / "executor-transition-intent.private.json"
    if before.get(CONTEXT) != previous_context and prior_transition.exists():
        intent = read(prior_transition)
        if sha(json_bytes(before)) != intent["new_manifest_sha256"]:
            raise ValueError("interrupted handoff manifest changed")
        before = dict(before, **{CONTEXT: intent["previous_request_context_sha256"]})
        if sha(json_bytes(before)) != intent["old_manifest_sha256"]:
            raise ValueError("previous frozen manifest cannot be recovered")
    return before


def qualified_previous(
    release: dict[str, Any], prior: dict[str, Any], cohort: dict[str, Any]
) -> dict[str, Any]:
    import html_to_markdown  # pylint: disable=import-outside-toplevel

    successor_version, previous_version = qualified_versions(release, prior)
    if (
        not all(
            release.get(key)
            for key in (
                "two_independent_builds_byte_identical",
                "downloaded_assets_match_independent_builds",
            )
        )
        or release.get("release_ci") != "success"
    ):
        raise ValueError("successor release was not independently qualified")
    if not cohort.get("both_hosts_installation_verified"):
        raise ValueError("both-host installation proof is required")
    if cohort.get("source_commit") != release["source_commit"]:
        raise ValueError("installation cohort belongs to another release")
    if (
        cohort.get("version") != release["version"]
        or cohort.get("controller_sha256") != controller_digest()
    ):
        raise ValueError("installation cohort controller differs from the successor")
    if cohort.get("native_executor_sha256") != release["native_executor_sha256"]:
        raise ValueError("installation cohort inference executor differs")
    module = Path(html_to_markdown.__file__)
    if (
        not module.is_relative_to(Path(sys.prefix))
        or html_to_markdown.__version__ != successor_version
    ):
        raise ValueError("handoff must use the installed successor environment")
    for name, pin in release["source_file_sha256"].items():
        path = safe_file(module.parent.parent, name)
        if sha(path.read_bytes()) != pin:
            raise ValueError("installed successor source changed")
    native = contract()
    expected_native = {
        "executor_sha256": release["native_executor_sha256"],
        "model_policy_sha256": release["model_policy_sha256"],
    }
    if native != {"schema_version": 1, **expected_native}:
        raise ValueError("successor inference permission or executor changed")
    if any(prior[key] != release[key] for key in ("native_executor_sha256", "model_policy_sha256")):
        raise ValueError("predecessor inference contract is incompatible")
    registry = json.loads((module.parent / "source_review_compatibility.json").read_bytes())
    if registry["controller_sha256"] != controller_digest():
        raise ValueError("successor controller registry changed")
    matches = [
        item for item in registry["previous"] if item["software_tag"] == "v" + previous_version
    ]
    if len(matches) != 1:
        raise ValueError("previous controller is not uniquely qualified")
    previous: dict[str, Any] = matches[0]
    wheel = "f5_html_to_markdown-" + previous_version + "-py3-none-any.whl"
    if (
        previous["source_commit"] != prior["source_commit"]
        or previous["wheel_sha256"] != prior["assets"][wheel]["sha256"]
    ):
        raise ValueError("previous immutable release custody changed")
    python_pins = {
        name.removeprefix("html_to_markdown/"): pin
        for name, pin in prior["source_file_sha256"].items()
        if name.endswith(".py")
    }
    if sha(json_bytes(python_pins)) != previous["controller_sha256"]:
        raise ValueError("previous controller source custody changed")
    return previous


def qualified_controller(
    output: Path,
    argv: list[str],
    release: dict[str, Any],
    prior: dict[str, Any],
    cohort: dict[str, Any],
) -> tuple[Any, dict[str, Any], dict[str, Any]]:
    previous = qualified_previous(release, prior, cohort)
    before = original_manifest(output, previous["request_context_sha256"])
    script = Path(argv[2])
    if sha(script.read_bytes()) != before["controller_sha256"]:
        raise ValueError("frozen controller script changed")
    spec = importlib.util.spec_from_file_location("frozen_handoff_controller", script)
    if spec is None or spec.loader is None:
        raise ValueError("frozen controller cannot be loaded")
    controller = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(controller)
    cohorts = [argv[index + 1] for index, item in enumerate(argv) if item == "--cohort"]
    priorities = None
    if "--priority-input" in argv:
        path = Path(argv[argv.index("--priority-input") + 1])
        pin = argv[argv.index("--priority-sha256") + 1]
        priorities = controller.load_priorities(path, expected_sha256=pin)
    with tempfile.TemporaryDirectory(prefix="handoff-qualification-", dir=output) as temporary:
        after = controller.freeze(
            Path(before["worker_root"]),
            Path(before["queue_root"]),
            Path(temporary),
            cohorts,
            priorities,
        )
    controller.require_active_cohort()
    controller.require_current_policy(controller.policy_repository())
    receipt = transition(before, after, previous)
    actual = (output / "frozen-inputs.private.json").read_bytes()
    if actual not in (json_bytes(before), json_bytes(after)):
        raise ValueError("frozen manifest is not canonical")
    return controller, after, receipt


def source_environment(environment: dict[str, str]) -> dict[str, str]:
    """Persist only configuration paths, never authentication material."""
    names = (
        "HTML_TO_MARKDOWN_INFERENCE_QUEUE",
        "HTML_TO_MARKDOWN_POLICY_REPOSITORY",
        "HTML_TO_MARKDOWN_BASELINE_HISTORY_ROOT",
        "HTML_TO_MARKDOWN_POLICY_STATE",
    )
    selected = {key: environment[key] for key in names if key in environment}
    if any(not Path(value).is_absolute() for value in selected.values()):
        raise ValueError("source configuration paths must be absolute")
    return selected


def recover_owner(
    output: Path, pid: int
) -> tuple[list[str], dict[str, str], tuple[bytes, str] | None]:
    intent_path = output / "executor-transition-intent.private.json"
    if (Path("/proc") / str(pid)).exists():
        identity = process(pid)
        argv = [item.decode() for item in identity[0].split(b"\0") if item]
        environment = dict(
            item.decode().split("=", 1)
            for item in (Path("/proc") / str(pid) / "environ").read_bytes().split(b"\0")
            if item
        )
        return argv, source_environment(environment), identity
    if not intent_path.exists():
        raise ValueError("original source exited without a durable handoff intent")
    intent = read(intent_path)
    if intent.get("owner") != OWNER or intent.get("old_pid") != pid:
        raise ValueError("interrupted handoff belongs to another owner")
    return intent["original_argv"], source_environment(intent["source_environment"]), None


def validate_ledger(manifest: dict[str, Any], state: dict[str, Any]) -> None:
    if not isinstance(state.get("batches"), int) or state["batches"] < 0:
        raise ValueError("saved batch count is invalid")
    if not set(state.get("sources", {})) <= set(manifest["sources"]):
        raise ValueError("saved source ledger escaped the frozen worklist")
    for source, value in state["sources"].items():
        identities = set(manifest["sources"][source]["identities"])
        visited = value["visited"]
        pending = value.get("pending_batch", [])
        if len(set(visited)) != len(visited) or not set(visited) <= identities:
            raise ValueError("saved visited identities changed")
        if (
            len(pending) > manifest["batch_size"]
            or len(set(pending)) != len(pending)
            or not set(pending) <= identities
            or set(pending) & set(visited)
        ):
            raise ValueError("saved pending batch changed")


def commit_transition(output: Path, after: dict[str, Any], receipt: dict[str, Any]) -> None:
    """Commit only after ownership is exclusive; resume either side of the atomic replace."""
    actual = sha((output / "frozen-inputs.private.json").read_bytes())
    if actual not in (receipt["old_manifest_sha256"], receipt["new_manifest_sha256"]):
        raise ValueError("frozen inputs changed during transfer")
    save(output / "executor-transition-intent.private.json", receipt)
    save(output / "frozen-inputs.private.json", after)
    save(output / "executor-transition-committed.private.json", receipt)


# Keep lease acquisition, metadata commit and exec in one visible ownership scope.
# pylint: disable-next=too-many-statements
def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--old-pid", type=int, required=True)
    parser.add_argument("--old-unit", required=True)
    parser.add_argument("--release-receipt", type=Path, required=True)
    parser.add_argument("--previous-release-receipt", type=Path, required=True)
    parser.add_argument("--installation-cohort", type=Path, required=True)
    parser.add_argument("--wait-seconds", type=float, default=21600)
    parser.add_argument("--qualify-only", action="store_true")
    args = parser.parse_args()
    if platform.system() != "Linux" or args.wait_seconds <= 0:
        parser.error("handoff requires Ubuntu and a positive bounded wait")
    output = args.output
    reject_linked_path(output)
    releases = read(args.release_receipt), read(args.previous_release_receipt)
    argv, environment, identity = recover_owner(output, args.old_pid)
    require_predecessor_argv(argv, qualified_versions(*releases)[1])
    os.environ.update(environment)
    if identity is not None:
        # Fixed read-only executable; unit must match the verified original owner.
        unit = subprocess.check_output(  # nosec B603
            [
                "/usr/bin/systemctl",
                "--user",
                "show",
                args.old_unit,
                "--property",
                "MainPID,Restart",
            ],
            text=True,
        )
        if f"MainPID={args.old_pid}\n" not in unit or "Restart=no\n" not in unit:
            raise ValueError("original owner can restart or unit identity changed")
    controller, after, receipt = qualified_controller(
        output,
        argv,
        *releases,
        read(args.installation_cohort),
    )
    receipt.update(
        old_pid=args.old_pid,
        original_argv=argv,
        source_environment=environment,
    )
    save(output / "executor-transition-qualified.private.json", receipt)
    if args.qualify_only:
        print(json.dumps({"state": "qualified", "changed_fields": receipt["changed_fields"]}))
        return
    queue = Path(environment["HTML_TO_MARKDOWN_INFERENCE_QUEUE"])
    boundaries: Iterable[dict[str, Any]]
    with lease(output / "executor-transition.lock"):
        if identity is None:
            protected = lease(queue / "orchestrator.lock")
            boundaries = [read(output / "review-state.private.json")]
        else:
            protected = None
            boundaries = await_boundary(output, queue, args.old_pid, identity, args.wait_seconds)
        with protected if protected is not None else nullcontext():
            for completed in boundaries:
                receipt["completed_batch_observed"] = completed["batches"]
                receipt["state"] = "awaiting_pre_model_owner_exit"
                save(output / "executor-transition-intent.private.json", receipt)
                deadline = time.monotonic() + 900
                while identity is not None and not has_exited(args.old_pid, identity):
                    if time.monotonic() > deadline:
                        raise TimeoutError(
                            "original source owner did not exit at admission barrier"
                        )
                    time.sleep(0.25)
                worker = Path(after["worker_root"])
                with lease(output / "controller.lock"), lease(worker / "worker.lock"):
                    state = read(output / "review-state.private.json")
                    if state["batches"] < completed["batches"] or outstanding(queue):
                        raise ValueError("saved ledger or native receipts changed during transfer")
                    validate_ledger(after, state)
                    receipt.update(
                        state="committed",
                        visited_before={
                            key: value["visited"] for key, value in state["sources"].items()
                        },
                        pending_batch={
                            key: value.get("pending_batch", [])
                            for key, value in state["sources"].items()
                        },
                        source_workers_signaled=False,
                        native_workers_signaled=False,
                    )
                    commit_transition(output, after, receipt)
                del controller
    successor = [sys.executable, *argv[1:]]
    runtime_environment = dict(os.environ)
    runtime_environment.pop("PYTHONPATH", None)
    runtime_environment.pop("PYTHONHOME", None)
    receipt.update(state="successor_starting", successor_pid=os.getpid(), successor_argv=successor)
    save(output / "executor-transition-start.private.json", receipt)
    # Installed successor and original frozen-controller argv were verified above.
    os.execve(sys.executable, successor, runtime_environment)  # nosec B606


if __name__ == "__main__":
    main()
