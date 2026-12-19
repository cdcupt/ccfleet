"""Offline checks for cancel-command diagnostics. Run with the local zipapp as argument."""

from __future__ import annotations

import contextlib
import io
import os
import runpy
import subprocess
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

fixture = runpy.run_path(str(Path(__file__).with_name("test_gemini.py")))
probe = fixture["probe"]


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        root = self.enter_workspace()
        folder = root / "project"
        folder.mkdir()
        self.watch = probe.Cancellation(folder, "a", 7)
        self.watch.trace.mkdir(parents=True)
        self.approval = {
            "sessionId": "a",
            "toolCall": {
                "kind": "execute",
                "toolCallId": "tool",
                "rawInput": {"command": probe.COMMAND, "cwd": str(folder)},
            },
        }

    def enter_workspace(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        return stack.enter_context(probe.workspace())

    def progress(self, sid="a", tool="tool", status="in_progress", **extra):
        self.watch.update(
            {
                "sessionId": sid,
                "update": {"status": status, "toolCallId": tool, **extra},
            }
        )

    def test_only_expected_approval_and_start(self):
        with self.assertRaisesRegex(probe.ProbeError, "unexpected command approval"):
            self.watch.approve({**self.approval, "sessionId": "b"})
        self.watch.approve(self.approval)
        self.progress(sid="b")
        self.progress(tool="other")
        self.assertIsNone(self.watch.deadline)
        self.progress()
        with self.assertRaisesRegex(probe.ProbeError, "duplicate command start"):
            self.progress()

    def test_failure_annotation_is_redacted(self):
        output = io.StringIO()
        err = probe.ProbeError("process created / ready marker timed out\n::error::private")
        with mock.patch.dict(os.environ, GITHUB_ACTIONS="true"), contextlib.redirect_stdout(output):
            probe.report_failure("ACP", err)
        self.assertEqual(
            output.getvalue(),
            "::error file=windows/test_gemini.py,line=1::ACP / "
            "process created / ready marker timed out\n",
        )
        self.assertEqual(probe.failure_label(Exception("private")), "test failure")

    def test_pre_launch_failure(self):
        self.watch.approve(self.approval)
        self.progress()
        with self.assertRaisesRegex(probe.ProbeError, "before process creation / tool failed"):
            self.progress(status="failed")

    def test_pre_launch_stall(self):
        self.watch.approve(self.approval)
        self.progress()
        (self.watch.trace / "spawning").touch()
        self.watch.deadline = 0
        with self.assertRaisesRegex(probe.ProbeError, "creating process / ready marker timed out"):
            self.watch.next_message(None, None)

    def test_stale_partial_and_temporarily_locked_marker(self):
        self.watch.marker.write_bytes(b"rea")
        with self.assertRaisesRegex(probe.ProbeError, "stale command marker"):
            probe.Cancellation(self.watch.folder, "a", 7)
        self.assertFalse(self.watch.marker_ready())
        with mock.patch.object(Path, "open", side_effect=PermissionError):
            self.assertFalse(self.watch.marker_ready())
        self.assertTrue(self.watch.marker_busy)
        self.watch.marker.write_bytes(b"ready\r\n")
        self.assertTrue(self.watch.marker_ready())

    def test_late_ready_does_not_extend_the_deadline(self):
        self.watch.approve(self.approval)
        self.progress()
        (self.watch.trace / "created").touch()
        self.watch.marker.write_bytes(b"ready")
        end = self.watch.deadline
        send = mock.Mock()
        with mock.patch.object(time, "monotonic", side_effect=[end - 0.01, end]):
            with self.assertRaisesRegex(probe.ProbeError, "late command marker"):
                self.watch.next_message(None, send)
        send.assert_not_called()

    def test_cancel_once_and_require_ack(self):
        send = mock.Mock()
        self.watch.cancel(send)
        self.watch.cancel(send)
        send.assert_called_once_with(method="session/cancel", params={"sessionId": "a"})
        end = self.watch.deadline
        self.watch.deadline = 0
        with self.assertRaisesRegex(probe.ProbeError, "acknowledgement timed out"):
            self.watch.next_message(None, None)
        self.watch.deadline = end
        inbox = mock.Mock()
        inbox.read.return_value = {"id": 7, "result": {"stopReason": "end_turn"}}
        with self.assertRaisesRegex(probe.ProbeError, "cleanup cancellation unconfirmed"):
            self.watch.abort(inbox, send)
        send.assert_called_once()

    def test_reject_fake_success_and_missing_exit(self):
        self.watch.approve(self.approval)
        self.progress()
        self.watch.cancel(mock.Mock())
        with self.assertRaisesRegex(probe.ProbeError, "unexpected command completion"):
            self.progress(status="failed", rawOutput={"exitCode": 0})
        reply = {"result": {"stopReason": "cancelled"}}
        with self.assertRaisesRegex(probe.ProbeError, "exit unconfirmed"):
            self.watch.verify(reply)
        (self.watch.trace / "exited").touch()
        (self.watch.folder / "finished.txt").touch()
        with self.assertRaisesRegex(probe.ProbeError, "exit unconfirmed"):
            self.watch.verify(reply)

    def test_eof_while_waiting(self):
        inbox = probe.Inbox(io.BytesIO(b""))
        self.watch.approve(self.approval)
        self.progress()
        with self.assertRaisesRegex(probe.ProbeError, "ACP stream closed"):
            self.watch.next_message(inbox, mock.Mock())
        inbox.reader.join(1)
        self.assertFalse(inbox.reader.is_alive())

    def test_secondary_cleanup_error_preserves_primary(self):
        cleanup = mock.Mock(side_effect=PermissionError("private fixture path"))
        errors = io.StringIO()
        with (
            contextlib.redirect_stderr(errors),
            self.assertRaisesRegex(probe.ProbeError, "^first$"),
        ):
            try:
                raise probe.ProbeError("first")
            finally:
                probe.cleanup(cleanup)
        self.assertEqual(errors.getvalue(), "Secondary teardown failure PermissionError\n")
        with self.assertRaisesRegex(probe.ProbeError, "^test cleanup failed / PermissionError$"):
            probe.cleanup(cleanup)

    def test_directory_sharing_error_is_secondary_and_redacted(self):
        failure = PermissionError("private diagnostic")
        failure.winerror = 32
        errors = io.StringIO()
        with mock.patch.object(probe.tempfile, "TemporaryDirectory") as temporary:
            temporary.return_value.name = str(self.watch.folder)
            temporary.return_value.cleanup.side_effect = failure
            with (
                contextlib.redirect_stderr(errors),
                self.assertRaisesRegex(AssertionError, "^first$"),
            ):
                with probe.workspace():
                    raise AssertionError("first")
        temporary.return_value.cleanup.assert_called_once()
        self.assertEqual(
            errors.getvalue(), "Secondary teardown failure PermissionError (WinError 32)\n"
        )

    def test_stalled_child_forces_failure_and_wait(self):
        proc = mock.Mock()
        proc.wait.side_effect = [subprocess.TimeoutExpired("fixture", 3), 0]
        with self.assertRaisesRegex(probe.ProbeError, "forced test child shutdown"):
            probe.reap(proc)
        proc.kill.assert_called_once_with()
        self.assertEqual(proc.wait.call_count, 2)


@unittest.skipUnless(os.name == "nt", "Native Windows command jobs only")
class WindowsCommandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, cls.project = fixture["modules"](APP)
        cls.cli = SimpleNamespace(**runpy.run_path(str(APP), run_name="fixture"))

    def test_shell_environment(self):
        with probe.workspace() as root, mock.patch.dict(os.environ, FLEET_TEST_CANARY="fixture"):
            result = self.project.run_command(
                self.cli,
                root,
                r"if ($env:FLEET_TEST_CANARY) { exit 70 }; "
                r"& ($env:SystemRoot + '\System32\OpenSSH\ssh.exe') -V; exit $LASTEXITCODE",
                lambda: False,
            )
            self.assertEqual(result["exit"], 0)
            self.assertIn("OpenSSH", result["output"])

    def test_powershell_marker_stages(self):
        # Compare both writes inside one real shell. No paths or output in annotations.
        with probe.workspace() as root:
            (root / "note.txt").touch()
            command = (
                "$ErrorActionPreference = 'Stop'; "
                "$timer = [Diagnostics.Stopwatch]::StartNew(); "
                "if (![IO.File]::Exists('note.txt')) { exit 71 }; "
                "[IO.File]::WriteAllText('direct.txt','ready'); "
                "$direct = $timer.ElapsedMilliseconds; "
                "if (!(Test-Path -LiteralPath 'note.txt' -PathType Leaf)) { exit 71 }; "
                "$checked = $timer.ElapsedMilliseconds; "
                "Set-Content -LiteralPath 'running.txt' -Value ready -Encoding Ascii; "
                "[Console]::WriteLine(\"$direct $checked $($timer.ElapsedMilliseconds)\")"
            )
            start = time.monotonic()
            result = self.project.run_command(self.cli, root, command, lambda: False)
            elapsed = round((time.monotonic() - start) * 1000)
            self.assertEqual(result["exit"], 0)
            for name in ("direct.txt", "running.txt"):
                self.assertEqual((root / name).read_bytes().strip(), b"ready")
            direct, checked, written = map(int, result["output"].split())
            self.assertTrue(0 <= direct <= checked <= written)
            if os.environ.get("GITHUB_ACTIONS") == "true":
                print(
                    "::notice file=windows/test_cancel_probe.py::PowerShell ms "
                    f"direct={direct} Test-Path={checked - direct} Set-Content={written - checked} "
                    f"total={elapsed}",
                    flush=True,
                )

    def test_powershell_marker_errors(self):
        with probe.workspace() as root:
            def run():
                return self.project.run_command(self.cli, root, probe.COMMAND, lambda: False)

            self.assertEqual(run()["exit"], 71)
            self.assertFalse((root / "running.txt").exists())
            (root / "note.txt").touch()
            (root / "running.txt").mkdir()
            self.assertEqual(run()["exit"], 72)
            self.assertFalse((root / "finished.txt").exists())

    def test_cancel_one_tree_only(self):
        # The shell's child inherits stdout. If it survives cancellation it can
        # keep the client's pipe blocked AND modify the project after cancel.
        with probe.workspace() as root:
            first, second = root / "first", root / "second"
            for folder in (first, second):
                folder.mkdir()
                (folder / "task.py").write_text(
                    "import time\nfrom pathlib import Path\n"
                    "Path('started').touch()\n"
                    "for _ in range(300):\n"
                    "    if Path('release').is_file(): break\n"
                    "    time.sleep(.05)\n"
                    "Path('finished').touch()\n"
                )
            command = "& '" + sys.executable.replace("'", "''") + "' -IB task.py"
            stop = threading.Event()
            with ThreadPoolExecutor(max_workers=2) as pool:
                a = pool.submit(self.project.run_command, self.cli, first, command, stop.is_set)
                b = pool.submit(self.project.run_command, self.cli, second, command, lambda: False)
                try:
                    deadline = time.monotonic() + probe.START_LIMIT
                    while not all((d / "started").exists() for d in (first, second)):
                        self.assertLess(
                            time.monotonic(), deadline, "external command did not start"
                        )
                        time.sleep(0.05)
                    self.assertFalse(a.done() or b.done())
                    stop.set()
                    with self.assertRaisesRegex(self.project.Problem, "cancelled"):
                        a.result(timeout=probe.CANCEL_LIMIT)
                    self.assertFalse(b.done())
                finally:
                    for folder in (first, second):
                        (folder / "release").touch()
                self.assertEqual(b.result(timeout=6)["exit"], 0)
            self.assertTrue((second / "finished").exists())
            self.assertFalse((first / "finished").exists())

    def test_assignment_failure_runs_no_command(self):
        with probe.workspace() as root:
            kernel = mock.Mock()
            kernel.CreateJobObjectW.return_value = 1
            kernel.AssignProcessToJobObject.return_value = 0
            with mock.patch.object(self.project.ctypes, "WinDLL", return_value=kernel):
                with self.assertRaisesRegex(self.project.Problem, "attach"):
                    with self.project.command_process(
                        [sys.executable, "-IB", "-c", "open('unexpected', 'w').close()"],
                        cwd=root,
                    ):
                        self.fail("unmanaged launcher started")
            kernel.CloseHandle.assert_called_once_with(1)
            self.assertFalse((root / "unexpected").exists())


@unittest.skipIf(os.name == "nt", "Fault injection is confined to the portable fixture")
class PortableProcessTests(unittest.TestCase):
    def test_faults(self):
        self.assertEqual(probe.START_LIMIT, 12)
        for fault, expected in (
            ("missing-shell", "in command runner before spawn / tool failed"),
            ("spawn-error", "process creation failed / tool failed"),
            ("wrong-directory", "project sentinel missing"),
            ("write-error", "marker write failed"),
            ("exit", "command exited before cancellation"),
            ("bad-marker", "incorrect command marker"),
            ("slow", None),
            ("silent", "process created / ready marker timed out"),
        ):
            with self.subTest(fault=fault):
                self.check_process(fault, expected)

    def check_process(self, fault, expected):
        timings = []
        real_abort = probe.Cancellation.abort

        def abort(watch, inbox, send):
            elapsed = time.monotonic() - (watch.deadline - probe.START_LIMIT)
            real_abort(watch, inbox, send)
            timings.append((elapsed, watch.sent))

        stderr = io.StringIO()
        with probe.workspace() as root, contextlib.redirect_stderr(stderr):
            with mock.patch.object(probe.Cancellation, "abort", abort):
                if expected:
                    with self.assertRaises(probe.ProbeError) as caught:
                        fixture["drive"](APP, root, fault)
                    self.assertEqual(str(caught.exception), expected)
                else:
                    fixture["drive"](APP, root, fault)
            trace = root / "profile/trace"
            spawned = fault not in ("missing-shell", "spawn-error")
            self.assertEqual((trace / "created").exists(), spawned)
            self.assertEqual((trace / "exited").exists(), spawned)
            self.assertFalse(list(root.rglob("finished.txt")))
            self.assertFalse(list(root.rglob("denied.txt")))
        self.assertFalse(root.exists())
        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(len(timings), int(expected is not None))
        if timings:
            elapsed, cancelled = timings[0]
            self.assertEqual(cancelled, fault in ("silent", "bad-marker"))
            if fault == "silent":
                self.assertGreaterEqual(elapsed, 12)
            else:
                self.assertLess(elapsed, 12)
            print(f"PASS {fault} after {elapsed:.2f}s / {expected}", flush=True)
        else:
            print("PASS delayed ready marker and in-flight cancellation", flush=True)


if __name__ == "__main__":
    APP = Path(sys.argv.pop()).resolve()
    unittest.main()
