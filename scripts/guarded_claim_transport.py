#!/usr/bin/env python3
"""Retry only a bound durable-owner claim after recognized SSH transport failures."""

from __future__ import annotations

import hashlib
import json
import signal
import subprocess  # nosec B404
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO

CLAIM_DEADLINE_SECONDS = 590.0
ATTEMPT_SECONDS = 180.0


def bound_claim(binding: dict[str, Any], argv: list[str]) -> bool:
    if "claim-inference-jobs" not in argv:
        return False
    if argv[:5] != ["--host", binding["host"], "--", binding["executable"], "claim-inference-jobs"]:
        raise ValueError("native claim route or executable binding changed")
    options = argv[5:]
    if len(options) % 2:
        raise ValueError("invalid native claim binding arguments")
    pairs = dict(zip(options[::2], options[1::2], strict=True))
    if len(pairs) != len(options) // 2 or set(pairs) - {
        "--queue-root",
        "--owner",
        "--executor-sha256",
        "--new-limit",
    }:
        raise ValueError("invalid native claim binding options")
    expected = {
        "--queue-root": binding["queue"],
        "--owner": binding["owner"],
        "--executor-sha256": binding["executor_sha256"],
    }
    if any(pairs.get(key) != value for key, value in expected.items()):
        raise ValueError("native claim owner, queue or executor binding changed")
    if "--new-limit" in pairs and pairs["--new-limit"] not in {"0", "1", "2", "3", "4"}:
        raise ValueError("native claim slot binding exceeds four jobs")
    return True


def ssh_failure(code: int, stderr: bytes) -> bool:
    return code in {78, 255} and stderr.startswith(
        (
            b"safe-ssh-exec: ssh:",
            b"ssh:",
            b"kex_exchange_identification:",
            b"safe-ssh-exec: Connection timed out during banner exchange",
        )
    )


# Keep the deadline and private buffering in the same bound RPC scope.
# pylint: disable-next=too-many-locals
def forward(
    binding: dict[str, Any],
    argv: list[str],
    stdin: BinaryIO,
    stdout: BinaryIO,
    stderr: BinaryIO,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    command = [binding["transport"], *argv]
    if not bound_claim(binding, argv):
        # Preserve existing caller timeouts and binary streaming for every other RPC.
        return subprocess.run(
            command, stdin=stdin, stdout=stdout, stderr=stderr, check=False
        ).returncode  # nosec B603
    journal = Path(binding["journal"])
    journal.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    deadline = time.monotonic() + CLAIM_DEADLINE_SECONDS
    with tempfile.TemporaryDirectory(prefix="claim-buffer-", dir=journal.parent) as temporary:
        for attempt in range(1, 4):
            with (
                (Path(temporary) / "stdout").open("w+b") as output,
                (Path(temporary) / "stderr").open("w+b") as error,
            ):
                local_timeout = False
                try:
                    result = subprocess.run(
                        command,
                        stdin=subprocess.DEVNULL,
                        stdout=output,
                        stderr=error,
                        check=False,
                        timeout=min(ATTEMPT_SECONDS, max(0.01, deadline - time.monotonic())),
                    )  # nosec B603
                    code = result.returncode
                except subprocess.TimeoutExpired:
                    code = 124
                    local_timeout = True
                output.seek(0)
                if code == 0:
                    while chunk := output.read(65536):
                        stdout.write(chunk)
                    stdout.flush()
                    error.seek(0)
                    while chunk := error.read(65536):
                        stderr.write(chunk)
                    stderr.flush()
                    return 0
                size = output.seek(0, 2)
                output.seek(0)
                error.seek(0)
                failure = error.read()
                receipt = {
                    "attempt": attempt,
                    "exit_code": code,
                    "local_transport_timeout": local_timeout,
                    "argv_sha256": hashlib.sha256(json.dumps(argv).encode()).hexdigest(),
                    "stdout_bytes": size,
                    "stdout_sha256": hashlib.file_digest(output, "sha256").hexdigest(),
                    "stderr": failure.decode(errors="replace"),
                    "inference_replayed": False,
                    "allowances_reset": False,
                }
                with journal.open("a", encoding="utf-8") as log:
                    log.write(json.dumps(receipt, sort_keys=True) + "\n")
                if (
                    attempt == 3
                    or not (ssh_failure(code, failure) or local_timeout)
                    or time.monotonic() >= deadline
                ):
                    stderr.write(failure)
                    stderr.flush()
                    return code
            sleep(float(attempt))
    raise AssertionError("bounded native claim did not terminate")


def main() -> None:
    binding_path = Path(__file__).with_name("claim-transport-binding.private.json")
    if binding_path.is_symlink() or binding_path.stat().st_size > 65536:
        raise ValueError("unsafe native claim transport binding")
    binding = json.loads(binding_path.read_bytes())
    for name in ("transport", "journal"):
        if not Path(binding[name]).is_absolute():
            raise ValueError("native claim transport requires absolute private paths")

    def terminate(_signum: int, _frame: Any) -> None:
        raise SystemExit(143)

    signal.signal(signal.SIGTERM, terminate)
    raise SystemExit(
        forward(binding, sys.argv[1:], sys.stdin.buffer, sys.stdout.buffer, sys.stderr.buffer)
    )


if __name__ == "__main__":
    main()
