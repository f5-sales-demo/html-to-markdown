"""Resume one explicitly initiated refresh through its original guarded controller."""

from __future__ import annotations

import argparse
import datetime
import hashlib
import importlib.util
import json

# Trusted pinned argv; shell execution is never enabled.
import subprocess  # nosec B404
import sys
import time
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any, cast

from manual_probe_transport import ProbeOptions, ProbeRequest, ProbeUnavailable, read_probe


def load_controller(path: Path, source_sha256: str) -> ModuleType:
    """Verify the trusted controller bytes before executing any module source."""
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise ValueError("Unsafe controller path")
    if hashlib.sha256(path.read_bytes()).hexdigest() != source_sha256:
        raise ValueError("Qualified controller digest changed")
    name = "_manual_refresh_controller_" + source_sha256
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ValueError("Controller source cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def bind_probe_transport(
    controller: Any,
    source_sha256: str,
    journal: Path,
    *,
    run: Callable[..., subprocess.CompletedProcess[bytes]] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> None:
    """Replace only observation transport; retain all original worker guards."""
    if getattr(controller, "manual_probe_transport_bound", False):
        raise ValueError("Controller observation transport is already bound")
    if hashlib.sha256(controller.PROBE.encode()).hexdigest() != source_sha256:
        raise ValueError("Qualified read-only probe source changed")
    original_remote = controller.remote

    def report(state: str, **fields: Any) -> None:
        controller.save(
            "probe-transport-state.private.json",
            {
                "state": state,
                "at": datetime.datetime.now(datetime.UTC).isoformat(),
                "goal_complete": False,
                "recurring_triggers": False,
                **fields,
            },
        )

    def remote(*args: str) -> bytes:
        if args != ("python3", "-c", controller.PROBE):
            return cast(bytes, original_remote(*args))
        request = ProbeRequest(
            controller.TRANSPORT, controller.HOST, controller.PROBE, source_sha256
        )
        options = ProbeOptions(
            timeout=90, run=run or subprocess.run, sleep=sleep or time.sleep, report=report
        )
        while True:
            try:
                observed = read_probe(request, journal, options)
            except ProbeUnavailable:
                report("awaiting_ubuntu_transport_recovery", attempts_in_completed_round=3)
                options.sleep(60)
            else:
                return json.dumps(observed, sort_keys=True).encode()

    controller.remote = remote
    controller.manual_probe_transport_bound = True


def main() -> None:
    """Use the controller's existing lock, captures and consumed restart ledger."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--controller", type=Path, required=True)
    parser.add_argument("--controller-sha256", required=True)
    parser.add_argument("--probe-sha256", required=True)
    parser.add_argument("--journal", type=Path, required=True)
    args = parser.parse_args()
    controller = load_controller(args.controller, args.controller_sha256)
    bind_probe_transport(controller, args.probe_sha256, args.journal)
    try:
        controller.main()
    except Exception as error:
        controller.save(
            "controller-failure.private.json",
            {
                "class": type(error).__name__,
                "reason": str(error),
                "goal_complete": False,
                "recurring_triggers": False,
            },
        )
        raise


if __name__ == "__main__":
    main()
