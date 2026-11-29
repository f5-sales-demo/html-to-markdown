"""Bound retries to a qualified read-only probe and preserve private failure evidence."""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re

# Trusted pinned argv; shell execution is never enabled.
import subprocess  # nosec B404
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class ProbeTransportError(RuntimeError):
    """An observation failed without changing a content worker."""


class ProbeUnavailable(ProbeTransportError):
    """Three transient attempts failed; the manual job may await recovery."""


@dataclass(frozen=True)
class ProbeRequest:
    """Explicitly qualified observation; never supply mutation source."""

    transport: Path
    host: str
    source: str
    source_sha256: str
    argument: str | None = None

    def argv(self) -> list[str]:
        """Reject changed source before invoking the transport."""
        if hashlib.sha256(self.source.encode()).hexdigest() != self.source_sha256:
            raise ValueError("Qualified read-only probe source changed")
        result = [str(self.transport), "--host", self.host, "--", "python3", "-c", self.source]
        if self.argument is not None:
            result.append(self.argument)
        return result


@dataclass(frozen=True)
class ProbeOptions:
    """Execution dependencies kept separate from the immutable observation."""

    timeout: int = 45
    run: Callable[..., subprocess.CompletedProcess[bytes]] = subprocess.run
    sleep: Callable[[float], None] = time.sleep
    report: Callable[..., None] | None = None


def _bytes(value: str | bytes | None) -> bytes:
    return value.encode() if isinstance(value, str) else value or b""


def _transient(status: int, stderr: bytes) -> bool:
    """Exit 78 wraps pre-dispatch SSH failures, but also nontransient guard faults."""
    connection = rb"ssh: connect to host \S+ port [0-9]+: (?:Operation timed out|Connection timed out|No route to host)"
    if status == 78:
        return re.fullmatch(rb"safe-ssh-exec: " + connection + rb"\r?\n?", stderr) is not None
    if status != 255:
        return False
    direct = (
        connection
        + rb"|(?:kex_exchange_identification: )?Connection (?:reset(?: by peer)?|closed(?: by [^\r\n]+)?|timed out(?: during banner exchange)?)"
    )
    disconnected = (
        rb"Read from remote host [^\s\x00]+: Can't assign requested address\r?\n"
        rb"client_loop: send disconnect: Broken pipe"
    )
    return re.fullmatch(rb"(?:" + direct + rb"|" + disconnected + rb")\r?\n?", stderr) is not None


def _sync_directory(directory: Path) -> None:
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _evidence(
    journal: Path,
    request_digest: str,
    attempt: int,
    kind: str,
    streams: tuple[bytes, bytes],
    **fields: Any,
) -> Path:
    root = Path(journal)
    if root.is_symlink() or any(parent.is_symlink() for parent in root.parents):
        raise ValueError("Unsafe private probe journal")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.stat().st_mode & 0o077:
        raise ValueError("Probe journal must be private")
    stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%S%fZ")
    path = root / (stamp + "-" + uuid.uuid4().hex)
    path.mkdir(mode=0o700)
    for name, raw in zip(("stdout.private.bin", "stderr.private.bin"), streams, strict=True):
        with (path / name).open("xb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    value = {
        "request_sha256": request_digest,
        "attempt": attempt,
        "kind": kind,
        "at": datetime.datetime.now(datetime.UTC).isoformat(),
        **fields,
    }
    pending = path / ".attempt.pending"
    with pending.open("x") as stream:
        os.fchmod(stream.fileno(), 0o600)
        json.dump(value, stream, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(pending, path / "attempt.private.json")
    for directory in (path, root, root.parent):
        _sync_directory(directory)
    return path


def _response(
    result: subprocess.CompletedProcess[bytes], journal: Path, digest: str, attempt: int
) -> dict[str, Any]:
    try:
        observed = json.loads(result.stdout)
        if not isinstance(observed, dict):
            raise ValueError("Probe response must be a complete JSON object")
    except (ValueError, UnicodeError) as error:
        _evidence(
            journal,
            digest,
            attempt,
            "invalid_response",
            (result.stdout, result.stderr),
            error_class=type(error).__name__,
        )
        raise ProbeTransportError(
            "Read-only probe returned invalid JSON; evidence retained"
        ) from error
    return observed


def read_probe(
    request: ProbeRequest,
    journal: Path,
    options: ProbeOptions | None = None,
) -> dict[str, Any]:
    """Retry the exact qualified observation at most three times, never a mutation."""
    options = options or ProbeOptions()
    argv = request.argv()
    digest = hashlib.sha256(json.dumps(argv, separators=(",", ":")).encode()).hexdigest()
    failures: list[Path] = []
    for attempt in range(1, 4):
        try:
            result = options.run(argv, capture_output=True, timeout=options.timeout, check=False)
        except subprocess.TimeoutExpired as error:
            failures.append(
                _evidence(
                    journal,
                    digest,
                    attempt,
                    "timeout",
                    (_bytes(error.stdout), _bytes(error.stderr)),
                    timeout_seconds=options.timeout,
                )
            )
        except OSError as error:
            _evidence(
                journal,
                digest,
                attempt,
                "execution_failed",
                (b"", str(error).encode()),
                error_class=type(error).__name__,
                errno=error.errno,
            )
            raise ProbeTransportError(
                "Read-only probe could not execute; evidence retained"
            ) from error
        else:
            if result.returncode == 0:
                observed = _response(result, journal, digest, attempt)
                if failures:
                    _evidence(
                        journal,
                        digest,
                        attempt,
                        "recovered",
                        (result.stdout, result.stderr),
                        failure_count=len(failures),
                    )
                return observed
            failures.append(
                _evidence(
                    journal,
                    digest,
                    attempt,
                    "command_failed",
                    (result.stdout, result.stderr),
                    exit_code=result.returncode,
                )
            )
            if not _transient(result.returncode, _bytes(result.stderr)):
                raise ProbeTransportError(
                    "Read-only probe failed without a transient transport error; evidence retained"
                )
        if options.report:
            options.report(
                "awaiting_ubuntu_transport",
                consecutive_failures=attempt,
                probe_request_sha256=digest,
                evidence=str(failures[-1]),
            )
        if attempt == 3:
            raise ProbeUnavailable(
                "Read-only probe failed after three attempts; all evidence retained"
            )
        options.sleep(15 * attempt)
    raise AssertionError("Unreachable bounded probe state")
