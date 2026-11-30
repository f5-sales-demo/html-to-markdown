"""Transport recovery resumes a durable claim without replaying inference."""

import importlib.util
import io
import json
import tempfile
from pathlib import Path
from typing import Any

import pytest

SPEC = importlib.util.spec_from_file_location(
    "guarded_claim_transport", Path(__file__).parents[1] / "scripts/guarded_claim_transport.py"
)
assert SPEC is not None and SPEC.loader is not None
transport = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(transport)


@pytest.fixture
def binding(tmp_path: Path) -> dict[str, Any]:
    fake = tmp_path / "fake-ssh"
    fake.write_text(
        "#!/usr/bin/env python3\nimport sys\nsys.stdout.buffer.write(sys.stdin.buffer.read())\n"
    )
    fake.chmod(0o700)
    return {
        "transport": str(fake),
        "host": "ubuntu",
        "executable": "/remote/html-to-markdown",
        "queue": "/private/inference",
        "owner": "a" * 32,
        "executor_sha256": "b" * 64,
        "journal": str(tmp_path / "failures.jsonl"),
    }


def argv(binding: dict[str, Any]) -> list[str]:
    return [
        "--host",
        binding["host"],
        "--",
        binding["executable"],
        "claim-inference-jobs",
        "--queue-root",
        binding["queue"],
        "--owner",
        binding["owner"],
        "--executor-sha256",
        binding["executor_sha256"],
        "--new-limit",
        "3",
    ]


def test_committed_unacknowledged_claim_resumes_same_owner(binding: dict[str, Any]) -> None:
    fake = Path(binding["transport"])
    marker = fake.parent / "claimed-owner"
    fake.write_text("""#!/usr/bin/env python3
import pathlib,sys,json
p=pathlib.Path(__file__).with_name('claimed-owner')
owner=sys.argv[sys.argv.index('--owner')+1]
if not p.exists():
 p.write_text(owner)
 sys.stdout.write('partial transfer')
 sys.stderr.write('safe-ssh-exec: ssh: Connection reset by peer')
 raise SystemExit(78)
assert p.read_text()==owner
sys.stdout.write(json.dumps([{'job':'original-job','owner':owner}]))
""")
    output, error = io.BytesIO(), io.BytesIO()
    result = transport.forward(
        binding, argv(binding), io.BytesIO(), output, error, sleep=lambda _: None
    )
    assert result == 0
    assert json.loads(output.getvalue()) == [{"job": "original-job", "owner": binding["owner"]}]
    assert marker.read_text() == binding["owner"]
    receipt = json.loads(Path(binding["journal"]).read_text())
    assert receipt["attempt"] == 1 and receipt["stdout_bytes"] == len("partial transfer")
    assert not list(fake.parent.glob("claim-buffer-*"))


def test_changed_owner_rejected_before_claim(binding: dict[str, Any]) -> None:
    changed = argv(binding)
    changed[changed.index("--owner") + 1] = "c" * 32
    with pytest.raises(ValueError, match="binding"):
        transport.forward(
            binding, changed, io.BytesIO(), io.BytesIO(), io.BytesIO(), sleep=lambda _: None
        )


def test_permanent_failure_is_not_retried(binding: dict[str, Any]) -> None:
    fake = Path(binding["transport"])
    fake.write_text(
        "#!/usr/bin/env python3\nimport sys\nsys.stderr.write('safe-ssh-exec: remote skill digest mismatch')\nraise SystemExit(78)\n"
    )
    result = transport.forward(
        binding, argv(binding), io.BytesIO(), io.BytesIO(), io.BytesIO(), sleep=lambda _: None
    )
    assert result == 78
    assert len(Path(binding["journal"]).read_text().splitlines()) == 1


def test_transient_exhaustion_stops_after_three_attempts_and_cleans(
    binding: dict[str, Any],
) -> None:
    fake = Path(binding["transport"])
    fake.write_text(
        "#!/usr/bin/env python3\nimport sys\nsys.stdout.write('partial')\nsys.stderr.write('safe-ssh-exec: ssh: Connection timed out')\nraise SystemExit(78)\n"
    )
    output = io.BytesIO()
    result = transport.forward(
        binding, argv(binding), io.BytesIO(), output, io.BytesIO(), sleep=lambda _: None
    )
    assert result == 78 and output.getvalue() == b""
    assert len(Path(binding["journal"]).read_text().splitlines()) == 3
    assert not list(fake.parent.glob("claim-buffer-*"))


def test_non_claim_binary_stdin_is_forwarded_once(binding: dict[str, Any]) -> None:
    payload = b"original\x00archive\xff"
    command = [
        "--host",
        binding["host"],
        "--stdin",
        "--",
        binding["executable"],
        "receive-inference-result",
    ]
    with (
        tempfile.TemporaryFile() as input_stream,
        tempfile.TemporaryFile() as output,
        tempfile.TemporaryFile() as error,
    ):
        input_stream.write(payload)
        input_stream.seek(0)
        result = transport.forward(
            binding, command, input_stream, output, error, sleep=lambda _: None
        )
        output.seek(0)
        assert result == 0 and output.read() == payload
    assert not Path(binding["journal"]).exists()


@pytest.mark.parametrize(
    "failure",
    [
        b"safe-ssh-exec: Connection timed out during banner exchange\nConnection to UNKNOWN port 65535 timed out\n",
        b"safe-ssh-exec: ssh: Connection reset by peer\n",
    ],
)
def test_banner_exchange_timeout_retries_exact_owner_claim(
    binding: dict[str, Any], failure: bytes
) -> None:
    fake = Path(binding["transport"])
    fake.write_text(
        "#!/usr/bin/env python3\nimport pathlib,sys,json\n"
        "p=pathlib.Path(__file__).with_name('banner-owner')\n"
        "owner=sys.argv[sys.argv.index('--owner')+1]\n"
        "if not p.exists():\n p.write_text(owner)\n sys.stdout.write('partial')\n"
        f" sys.stderr.buffer.write({failure!r})\n raise SystemExit(78)\n"
        "assert p.read_text()==owner\nsys.stdout.write(json.dumps([{'job':'original','owner':owner}]))\n"
    )
    output, error = io.BytesIO(), io.BytesIO()
    assert (
        transport.forward(binding, argv(binding), io.BytesIO(), output, error, sleep=lambda _: None)
        == 0
    )
    assert json.loads(output.getvalue()) == [{"job": "original", "owner": binding["owner"]}]
    records = [json.loads(line) for line in Path(binding["journal"]).read_text().splitlines()]
    assert len(records) == 1 and records[0]["stdout_bytes"] == len("partial")
    assert not list(fake.parent.glob("claim-buffer-*"))


def test_local_claim_timeout_leaves_budget_for_owned_claim_recovery(
    binding: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = Path(binding["transport"])
    fake.write_text("""#!/usr/bin/env python3
import pathlib,sys,json,time
p=pathlib.Path(__file__).with_name('timeout-owner')
owner=sys.argv[sys.argv.index('--owner')+1]
if not p.exists():
 p.write_text(owner)
 sys.stdout.write('unacknowledged');sys.stdout.flush()
 time.sleep(2)
assert p.read_text()==owner
sys.stdout.write(json.dumps([{'job':'original','owner':owner}]))
""")
    monkeypatch.setattr(transport, "ATTEMPT_SECONDS", 0.5)
    output = io.BytesIO()
    assert (
        transport.forward(
            binding, argv(binding), io.BytesIO(), output, io.BytesIO(), sleep=lambda _: None
        )
        == 0
    )
    assert json.loads(output.getvalue()) == [{"job": "original", "owner": binding["owner"]}]
    failures = [json.loads(line) for line in Path(binding["journal"]).read_text().splitlines()]
    assert 1 <= len(failures) <= 2
    assert all(
        failure["exit_code"] == 124 and failure["local_transport_timeout"] for failure in failures
    )
    assert any(failure["stdout_bytes"] == len("unacknowledged") for failure in failures)
    assert not list(fake.parent.glob("claim-buffer-*"))


def test_child_exit_124_is_not_assumed_to_be_a_transport_timeout(binding: dict[str, Any]) -> None:
    fake = Path(binding["transport"])
    fake.write_text(
        "#!/usr/bin/env python3\nimport sys\nsys.stderr.write('remote command timeout')\nraise SystemExit(124)\n"
    )
    assert (
        transport.forward(
            binding, argv(binding), io.BytesIO(), io.BytesIO(), io.BytesIO(), sleep=lambda _: None
        )
        == 124
    )
    assert len(Path(binding["journal"]).read_text().splitlines()) == 1


def test_unknown_banner_or_permission_error_stays_permanent() -> None:
    assert not transport.ssh_failure(78, b"safe-ssh-exec: remote skill digest mismatch")
    assert not transport.ssh_failure(78, b"safe-ssh-exec: Connection permission refused")
    assert not transport.ssh_failure(
        1, b"safe-ssh-exec: Connection timed out during banner exchange"
    )


def test_overall_deadline_stops_before_another_attempt(
    binding: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = Path(binding["transport"])
    fake.write_text("#!/usr/bin/env python3\nimport time\ntime.sleep(2)\n")
    monkeypatch.setattr(transport, "CLAIM_DEADLINE_SECONDS", 0.1)
    monkeypatch.setattr(transport, "ATTEMPT_SECONDS", 0.2)
    assert (
        transport.forward(
            binding, argv(binding), io.BytesIO(), io.BytesIO(), io.BytesIO(), sleep=lambda _: None
        )
        == 124
    )
    assert len(Path(binding["journal"]).read_text().splitlines()) == 1
    assert not list(fake.parent.glob("claim-buffer-*"))
