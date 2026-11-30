"""A transient observation must neither stop content work nor erase evidence."""

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from manual_probe_transport import (
    ProbeOptions,
    ProbeRequest,
    ProbeTransportError,
    ProbeUnavailable,
    read_probe,
)


class Transport(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root)
        self.journal = self.root / "journal"
        self.source = "print('qualified read-only observation')"
        self.pin = hashlib.sha256(self.source.encode()).hexdigest()
        self.argument = json.dumps({"capture with spaces": "a" * 64})
        self.sleep = Mock()
        self.report = Mock()

    def call(self, run, **kwargs):
        request = ProbeRequest(
            Path("/safe-ssh-exec"), "ubuntu-content-recovery", self.source, self.pin, self.argument
        )
        options = ProbeOptions(run=run, sleep=self.sleep, report=self.report, **kwargs)
        return read_probe(request, self.journal, options)

    def test_wrapped_skill_parity_connection_timeout_recovers(self):
        failure = b"safe-ssh-exec: ssh: connect to host 192.0.2.10 port 22: Operation timed out\n"
        run = Mock(
            side_effect=[
                subprocess.CompletedProcess([], 78, b"", failure),
                subprocess.CompletedProcess([], 0, b'{"fresh":true}', b""),
            ]
        )
        self.assertEqual(self.call(run), {"fresh": True})
        self.assertEqual(run.call_count, 2)
        self.assertIn(failure, [p.read_bytes() for p in self.journal.glob("*/stderr.private.bin")])

    def test_success_uses_exact_argv_and_creates_no_disposable_success_journal(self):
        run = Mock(return_value=subprocess.CompletedProcess([], 0, b'{"adopted":false}', b""))
        self.assertEqual(self.call(run), {"adopted": False})
        self.assertEqual(
            run.call_args.args[0],
            [
                "/safe-ssh-exec",
                "--host",
                "ubuntu-content-recovery",
                "--",
                "python3",
                "-c",
                self.source,
                self.argument,
            ],
        )
        self.assertEqual(
            run.call_args.kwargs, {"capture_output": True, "timeout": 45, "check": False}
        )
        self.assertFalse(self.journal.exists())

    def test_timeout_recovers_and_keeps_both_partial_streams_private(self):
        run = Mock(
            side_effect=[
                subprocess.TimeoutExpired(
                    "probe", 45, output=b"partial stdout", stderr=b"partial stderr"
                ),
                subprocess.CompletedProcess([], 0, b'{"adopted":false}', b""),
            ]
        )
        self.assertEqual(self.call(run), {"adopted": False})
        self.assertEqual(run.call_count, 2)
        self.sleep.assert_called_once_with(15)
        records = [json.loads(p.read_bytes()) for p in self.journal.glob("*/attempt.private.json")]
        self.assertEqual({x["kind"] for x in records}, {"timeout", "recovered"})
        self.assertEqual(len({x["request_sha256"] for x in records}), 1)
        self.assertIn(
            b"partial stdout", [p.read_bytes() for p in self.journal.glob("*/stdout.private.bin")]
        )
        self.assertIn(
            b"partial stderr", [p.read_bytes() for p in self.journal.glob("*/stderr.private.bin")]
        )
        self.assertTrue(all((p.stat().st_mode & 0o777) == 0o600 for p in self.journal.glob("*/*")))

    def test_repeated_timeouts_stop_after_three_attempts_without_reusing_failures(self):
        run = Mock(side_effect=subprocess.TimeoutExpired("probe", 45))
        with self.assertRaises(ProbeUnavailable):
            self.call(run)
        self.assertEqual(run.call_count, 3)
        self.assertEqual(len(list(self.journal.glob("*/attempt.private.json"))), 3)
        self.assertEqual([x.args[0] for x in self.sleep.call_args_list], [15, 30])
        recovered = Mock(return_value=subprocess.CompletedProcess([], 0, b'{"fresh":true}', b""))
        self.assertEqual(self.call(recovered), {"fresh": True})
        self.assertEqual(len(list(self.journal.glob("*/attempt.private.json"))), 3)

    def test_only_recognized_ssh_failures_retry(self):
        run = Mock(
            side_effect=[
                subprocess.CompletedProcess([], 255, b"", b"Connection reset by peer"),
                subprocess.CompletedProcess([], 0, b'{"fresh":true}', b""),
            ]
        )
        self.assertEqual(self.call(run), {"fresh": True})
        self.assertEqual(run.call_count, 2)
        for status, stderr in [(255, b"Permission denied"), (1, b"Connection reset by peer")]:
            with self.subTest(status=status, stderr=stderr):
                rejected = Mock(return_value=subprocess.CompletedProcess([], status, b"", stderr))
                with self.assertRaises(ProbeTransportError):
                    self.call(rejected)
                self.assertEqual(rejected.call_count, 1)

    def test_invalid_or_incomplete_json_never_retries(self):
        for raw in [b'{"adopted":', b"[]", b"false", b"refused", b"\xff"]:
            with self.subTest(raw=raw):
                run = Mock(return_value=subprocess.CompletedProcess([], 0, raw, b""))
                with self.assertRaises(ProbeTransportError):
                    self.call(run)
                self.assertEqual(run.call_count, 1)

    def test_changed_probe_source_and_unsafe_journals_are_rejected(self):
        run = Mock()
        with self.assertRaises(ValueError):
            read_probe(
                ProbeRequest(
                    Path("transport"), "host", "changed mutation source", self.pin, self.argument
                ),
                self.journal,
                ProbeOptions(run=run),
            )
        run.assert_not_called()
        self.journal.symlink_to(self.root, target_is_directory=True)
        run = Mock(side_effect=subprocess.TimeoutExpired("probe", 45))
        with self.assertRaises(ValueError):
            self.call(run)

    def test_missing_executable_is_preserved_and_never_retried(self):
        run = Mock(side_effect=FileNotFoundError(2, "missing transport"))
        with self.assertRaises(ProbeTransportError):
            self.call(run)
        self.assertEqual(run.call_count, 1)
        record = json.loads(next(self.journal.glob("*/attempt.private.json")).read_bytes())
        self.assertEqual(record["kind"], "execution_failed")

    def test_existing_connection_disconnect_recovers_both_line_endings(self):
        for newline in [b"\n", b"\r\n"]:
            with self.subTest(newline=newline):
                self.sleep.reset_mock()
                failure = (
                    b"Read from remote host 192.0.2.10: Can't assign requested address"
                    + newline
                    + b"client_loop: send disconnect: Broken pipe"
                    + newline
                )
                run = Mock(
                    side_effect=[
                        subprocess.CompletedProcess([], 255, b"partial observation", failure),
                        subprocess.CompletedProcess([], 0, b'{"fresh":true}', b""),
                    ]
                )
                self.assertEqual(self.call(run), {"fresh": True})
                self.assertEqual(run.call_count, 2)
                self.sleep.assert_called_once_with(15)
                self.assertEqual(run.call_args_list[0].args, run.call_args_list[1].args)
                self.assertIn(
                    failure, [p.read_bytes() for p in self.journal.glob("*/stderr.private.bin")]
                )
                self.assertIn(
                    b"partial observation",
                    [p.read_bytes() for p in self.journal.glob("*/stdout.private.bin")],
                )
                self.assertTrue(
                    all((p.stat().st_mode & 0o777) == 0o600 for p in self.journal.glob("*/*"))
                )

    def test_existing_disconnect_exhausts_three_attempts_then_can_recover(self):
        failure = (
            b"Read from remote host 192.0.2.10: Can't assign requested address\r\n"
            b"client_loop: send disconnect: Broken pipe\r\n"
        )
        run = Mock(return_value=subprocess.CompletedProcess([], 255, b"partial", failure))
        with self.assertRaises(ProbeUnavailable):
            self.call(run)
        self.assertEqual(run.call_count, 3)
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [15, 30])
        records = [json.loads(p.read_bytes()) for p in self.journal.glob("*/attempt.private.json")]
        self.assertEqual(len(records), 3)
        self.assertEqual({r["kind"] for r in records}, {"command_failed"})
        self.assertEqual({r["exit_code"] for r in records}, {255})
        self.assertEqual(len({r["request_sha256"] for r in records}), 1)
        self.assertTrue(
            all(p.read_bytes() == failure for p in self.journal.glob("*/stderr.private.bin"))
        )
        recovered = Mock(return_value=subprocess.CompletedProcess([], 0, b'{"fresh":true}', b""))
        self.assertEqual(self.call(recovered), {"fresh": True})
        self.assertEqual(len(list(self.journal.glob("*/attempt.private.json"))), 3)

    def test_disconnect_frame_cannot_hide_other_faults(self):
        first = b"Read from remote host 192.0.2.10: Can't assign requested address\r\n"
        second = b"client_loop: send disconnect: Broken pipe\r\n"
        failure = first + second
        cases = [
            (78, failure),
            (1, failure),
            (255, first),
            (255, second),
            (255, failure + b"Permission denied\r\n"),
            (255, b"Permission denied\r\n" + failure),
            (255, failure.replace(b"Broken pipe", b"Permission denied")),
            (255, failure.replace(b"192.0.2.10", b"invalid\x00address")),
        ]
        for status, stderr in cases:
            with self.subTest(status=status, stderr=stderr):
                run = Mock(return_value=subprocess.CompletedProcess([], status, b"", stderr))
                with self.assertRaises(ProbeTransportError):
                    self.call(run)
                self.assertEqual(run.call_count, 1)

    def test_disconnect_recovery_does_not_retry_a_malformed_response(self):
        failure = (
            b"Read from remote host 192.0.2.10: Can't assign requested address\n"
            b"client_loop: send disconnect: Broken pipe\n"
        )
        run = Mock(
            side_effect=[
                subprocess.CompletedProcess([], 255, b"", failure),
                subprocess.CompletedProcess([], 0, b'{"adopted":', b""),
            ]
        )
        with self.assertRaises(ProbeTransportError):
            self.call(run)
        self.assertEqual(run.call_count, 2)
        self.sleep.assert_called_once_with(15)
        records = [json.loads(p.read_bytes()) for p in self.journal.glob("*/attempt.private.json")]
        self.assertEqual({r["kind"] for r in records}, {"command_failed", "invalid_response"})


if __name__ == "__main__":
    unittest.main()
