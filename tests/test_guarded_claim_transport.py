"""Transport recovery resumes a durable claim without replaying inference."""

import importlib.util
import io
import json
import tempfile
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "guarded_claim_transport", Path(__file__).parents[1] / "scripts/guarded_claim_transport.py"
)
assert SPEC is not None and SPEC.loader is not None
transport = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(transport)


@pytest.fixture
def binding(tmp_path: Path) -> dict:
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


def argv(binding: dict) -> list[str]:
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


def test_committed_unacknowledged_claim_resumes_same_owner(binding: dict) -> None:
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


def test_changed_owner_rejected_before_claim(binding: dict) -> None:
    changed = argv(binding)
    changed[changed.index("--owner") + 1] = "c" * 32
    with pytest.raises(ValueError, match="binding"):
        transport.forward(
            binding, changed, io.BytesIO(), io.BytesIO(), io.BytesIO(), sleep=lambda _: None
        )


def test_permanent_failure_is_not_retried(binding: dict) -> None:
    fake = Path(binding["transport"])
    fake.write_text(
        "#!/usr/bin/env python3\nimport sys\nsys.stderr.write('safe-ssh-exec: remote skill digest mismatch')\nraise SystemExit(78)\n"
    )
    result = transport.forward(
        binding, argv(binding), io.BytesIO(), io.BytesIO(), io.BytesIO(), sleep=lambda _: None
    )
    assert result == 78
    assert len(Path(binding["journal"]).read_text().splitlines()) == 1


def test_transient_exhaustion_stops_after_three_attempts_and_cleans(binding: dict) -> None:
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


def test_non_claim_binary_stdin_is_forwarded_once(binding: dict) -> None:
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
