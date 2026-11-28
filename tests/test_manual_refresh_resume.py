"""A pinned continuation may retry observation, never an ambiguous mutation."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from manual_probe_transport import ProbeTransportError
from manual_refresh_resume import bind_probe_transport, load_controller


def controller(tmp_path):
    source = "print('read-only observation')"
    prior = Mock()
    instance = SimpleNamespace(
        PROBE=source,
        TRANSPORT=Path("/safe-ssh-exec"),
        HOST="ubuntu-content-recovery",
        HERE=tmp_path,
        remote=prior,
        save=Mock(),
    )
    return instance, prior, hashlib.sha256(source.encode()).hexdigest()


def test_wrapped_timeout_recovers_only_the_exact_pinned_probe(tmp_path):
    instance, prior, pin = controller(tmp_path)
    failure = b"safe-ssh-exec: ssh: connect to host 192.0.2.10 port 22: Operation timed out\n"
    run = Mock(
        side_effect=[
            subprocess.CompletedProcess([], 78, b"", failure),
            subprocess.CompletedProcess([], 0, b'{"received":60}', b""),
        ]
    )
    sleep = Mock()
    bind_probe_transport(instance, pin, tmp_path / "journal", run=run, sleep=sleep)
    assert json.loads(instance.remote("python3", "-c", instance.PROBE)) == {"received": 60}
    assert run.call_count == 2
    prior.assert_not_called()
    sleep.assert_called_once_with(15)
    assert instance.save.call_count == 1
    assert failure in [p.read_bytes() for p in (tmp_path / "journal").glob("*/stderr.private.bin")]


@pytest.mark.parametrize("timeout", [False, True])
def test_uncertain_service_dispatch_is_never_repeated(tmp_path, timeout):
    instance, prior, pin = controller(tmp_path)
    prior.side_effect = (
        subprocess.TimeoutExpired("dispatch", 90) if timeout else RuntimeError("uncertain dispatch")
    )
    run = Mock()
    bind_probe_transport(instance, pin, tmp_path / "journal", run=run)
    args = ("systemctl", "--user", "--no-block", "start", "existing.service")
    with pytest.raises((RuntimeError, subprocess.TimeoutExpired)):
        instance.remote(*args)
    prior.assert_called_once_with(*args)
    run.assert_not_called()


def test_changed_source_cannot_gain_transport_retries(tmp_path):
    instance, prior, pin = controller(tmp_path)
    run = Mock()
    bind_probe_transport(instance, pin, tmp_path / "journal", run=run)
    instance.PROBE = "changed source"
    with pytest.raises(ValueError, match="probe source changed"):
        instance.remote("python3", "-c", instance.PROBE)
    run.assert_not_called()
    prior.assert_not_called()


@pytest.mark.parametrize(
    "stderr",
    [
        b"safe-ssh-exec: cross-host-cli digest mismatch",
        b"safe-ssh-exec: Permission denied",
        b"safe-ssh-exec: ssh: connect to host 192.0.2.10 port 22: Operation timed out\npolicy failure",
    ],
)
def test_nontransport_helper_faults_do_not_retry(tmp_path, stderr):
    instance, prior, pin = controller(tmp_path)
    run = Mock(return_value=subprocess.CompletedProcess([], 78, b"", stderr))
    bind_probe_transport(instance, pin, tmp_path / "journal", run=run)
    with pytest.raises(ProbeTransportError):
        instance.remote("python3", "-c", instance.PROBE)
    assert run.call_count == 1
    prior.assert_not_called()


def test_controller_pin_verified_before_import(tmp_path):
    path = tmp_path / "controller.py"
    marker = tmp_path / "would-execute"
    path.write_text("from pathlib import Path\nPath(" + repr(str(marker)) + ").touch()\n")
    with pytest.raises(ValueError, match="controller digest"):
        load_controller(path, "0" * 64)
    assert not marker.exists()


def test_bound_controller_guard_methods_and_journals_are_preserved(tmp_path):
    instance, prior, pin = controller(tmp_path)
    instance.main = Mock()
    main = instance.main
    save = instance.save
    counters = tmp_path / "native-restart-attempts.private.json"
    captures = tmp_path / "fixed-capture-inputs.private.json"
    counters.write_text('{"attempts_without_progress":3}')
    captures.write_text('{"source":"unchanged"}')
    before = {p: p.read_bytes() for p in [counters, captures]}
    bind_probe_transport(instance, pin, tmp_path / "journal")
    assert tmp_path == instance.HERE
    assert instance.main is main and instance.save is save
    assert before == {p: p.read_bytes() for p in before}
    prior.assert_not_called()


def test_exhausted_observation_round_waits_and_recovers_in_the_same_manual_owner(tmp_path):
    instance, prior, pin = controller(tmp_path)
    failure = b"safe-ssh-exec: ssh: connect to host 192.0.2.10 port 22: Operation timed out\n"
    run = Mock(
        side_effect=[subprocess.CompletedProcess([], 78, b"", failure)] * 3
        + [subprocess.CompletedProcess([], 0, b'{"received":61}', b"")]
    )
    sleep = Mock()
    bind_probe_transport(instance, pin, tmp_path / "journal", run=run, sleep=sleep)
    assert json.loads(instance.remote("python3", "-c", instance.PROBE)) == {"received": 61}
    assert run.call_count == 4
    assert [call.args[0] for call in sleep.call_args_list] == [15, 30, 60]
    prior.assert_not_called()
    records = [
        json.loads(p.read_bytes()) for p in (tmp_path / "journal").glob("*/attempt.private.json")
    ]
    assert len(records) == 3
    assert [v["attempt"] for v in sorted(records, key=lambda x: x["attempt"])] == [1, 2, 3]
    assert any(
        call.args[1]["state"] == "awaiting_ubuntu_transport_recovery"
        for call in instance.save.call_args_list
    )
