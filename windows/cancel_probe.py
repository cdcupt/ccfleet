"""Test-only observation and teardown for the packaged Gemini ACP client."""

from __future__ import annotations

import contextlib
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

START_LIMIT = 12
CANCEL_LIMIT = 6
# Time the actual PowerShell process, independently of cmdlet discovery.
# The native suite exercises Test-Path and Set-Content separately.
COMMAND = (
    "$ErrorActionPreference = 'Stop'; "
    "if (![IO.File]::Exists('note.txt')) { exit 71 }; "
    "try { [IO.File]::WriteAllText('running.txt','ready') } "
    "catch { exit 72 }; [Threading.Thread]::Sleep(30000); "
    "[IO.File]::WriteAllText('finished.txt','late')"
)


class ProbeError(AssertionError):
    """Fixed diagnostic categories only. Never include paths, command output or protocol data."""


def failure_label(exc):
    """Only return allowlisted categories, never exception strings or tool data."""
    if isinstance(exc, ProbeError):
        for label in (
            "approval timed out",
            "progress timed out",
            "ACP stream closed",
            "project sentinel missing",
            "marker write failed",
            "command exited before cancellation",
            "process creation failed",
            "creating process",
            "before process creation",
            "in command runner before spawn",
            "incorrect command marker",
            "late command marker",
            "access denied observed",
            "process created / ready marker timed out",
            "command exited / ready marker timed out",
            "cancel acknowledgement timed out",
            "cancellation or process exit unconfirmed",
            "unexpected command approval",
            "forced test child shutdown",
            "test cleanup failed",
        ):
            if label in str(exc):
                return label
        return "ACP probe failure"
    if isinstance(exc, PermissionError) and getattr(exc, "winerror", None) == 32:
        return "Windows sharing violation"
    if isinstance(exc, subprocess.TimeoutExpired):
        return "subprocess timed out"
    return "test failure"


def report_failure(phase, exc):
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    frame = exc.__traceback__
    line = 1
    while frame:
        if Path(frame.tb_frame.f_code.co_filename).name == "test_gemini.py":
            line = frame.tb_lineno
        frame = frame.tb_next
    print(
        f"::error file=windows/test_gemini.py,line={line}::{phase} / {failure_label(exc)}",
        flush=True,
    )


class Inbox:
    """Keep draining the provider's pipe while checking the filesystem."""

    def __init__(self, stream):
        self.messages = queue.Queue()

        def pump():
            try:
                while line := stream.readline():
                    self.messages.put(line)
            finally:
                self.messages.put(b"")

        self.reader = threading.Thread(target=pump, daemon=True)
        self.reader.start()

    def read(self, timeout=45):
        try:
            line = self.messages.get(timeout=timeout)
        except queue.Empty:
            return None
        if not line:
            self.messages.put(b"")  # Teardown also needs to see EOF.
            raise ProbeError("ACP stream closed")
        return json.loads(line)


class Cancellation:
    def __init__(self, folder, sid, request_id):
        self.folder = folder
        self.marker = folder / "running.txt"
        self.trace = folder.parent / "profile/trace"
        self.sid, self.request_id = sid, request_id
        self.tool_id = None
        self.deadline = None
        self.sent = False
        self.terminal = False
        self.marker_busy = False
        if self.marker.exists() or (folder / "finished.txt").exists():
            raise ProbeError("stale command marker")

    def approve(self, args):
        tool = args["toolCall"]
        if (
            self.tool_id is not None
            or args["sessionId"] != self.sid
            or tool["kind"] != "execute"
            or tool.get("rawInput") != {"command": COMMAND, "cwd": str(self.folder)}
        ):
            raise ProbeError("unexpected command approval")
        self.tool_id = tool["toolCallId"]

    def update(self, args):
        event = args["update"]
        if args["sessionId"] != self.sid or self.tool_id is None:
            return
        if event.get("toolCallId") != self.tool_id:
            return
        state = event["status"]
        if state == "in_progress":
            if self.deadline is not None:
                raise ProbeError("duplicate command start")
            self.deadline = time.monotonic() + START_LIMIT
        elif state in ("failed", "completed"):
            self.terminal = True
            if not self.sent:
                code = event.get("rawOutput", {}).get("exitCode")
                if code == 71:
                    raise ProbeError("project sentinel missing")
                if code == 72:
                    raise ProbeError("marker write failed")
                if code is not None:
                    raise ProbeError("command exited before cancellation")
                raise ProbeError(self.stage() + " / tool failed")
            if state != "failed" or "rawOutput" in event:
                raise ProbeError("unexpected command completion after cancellation")

    def stage(self):
        for flag, label in (
            ("exited", "command exited"),
            ("created", "process created"),
            ("spawn-error", "process creation failed"),
            ("spawning", "creating process"),
            ("runner", "in command runner before spawn"),
        ):
            if (self.trace / flag).exists():
                return label
        return "before process creation"

    def cancel(self, send):
        if not self.sent and not self.terminal:
            send(method="session/cancel", params={"sessionId": self.sid})
            self.sent = True
            self.deadline = time.monotonic() + CANCEL_LIMIT

    def marker_ready(self):
        try:
            with self.marker.open("rb") as f:
                value = f.read(16).strip()
        except FileNotFoundError:
            return False
        except PermissionError:
            # The writer can briefly hold the file exclusively on Windows.
            self.marker_busy = True
            return False
        if value != b"ready" and not b"ready".startswith(value):
            raise ProbeError("incorrect command marker")
        return value == b"ready"

    def next_message(self, inbox, send):
        while self.deadline is not None:
            if time.monotonic() >= self.deadline:
                if self.sent:
                    raise ProbeError("cancel acknowledgement timed out")
                detail = " / ready marker timed out"
                if self.marker_busy:
                    detail += " (access denied observed)"
                raise ProbeError(self.stage() + detail)
            if not self.sent and self.stage() == "process created" and self.marker_ready():
                if time.monotonic() >= self.deadline:
                    raise ProbeError("late command marker")
                self.cancel(send)
            remaining = max(0, self.deadline - time.monotonic())
            message = inbox.read(min(0.05, remaining))
            if message is not None:
                return message
        message = inbox.read()
        if message is None:
            raise ProbeError("approval timed out" if self.tool_id is None else "progress timed out")
        return message

    def verify(self, message):
        if not self.sent:
            raise ProbeError(self.stage() + " / prompt ended before cancellation")
        if (
            not self.terminal
            or self.stage() != "command exited"
            or message.get("result", {}).get("stopReason") != "cancelled"
            or (self.folder / "finished.txt").exists()
        ):
            raise ProbeError("cancellation or process exit unconfirmed")

    def abort(self, inbox, send):
        # Allow the actual ACP cancellation path to stop its shell before closing stdin.
        self.cancel(send)
        end = self.deadline if self.sent else time.monotonic() + CANCEL_LIMIT
        while time.monotonic() < end:
            reply = inbox.read(0.1)
            if reply and reply.get("id") == self.request_id:
                if self.sent and reply.get("result", {}).get("stopReason") != "cancelled":
                    raise ProbeError("cleanup cancellation unconfirmed")
                return
        raise ProbeError("cleanup response missing")


def reap(proc, *, timeout=3):
    """Only operate on a child handle obtained by this test."""
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=3)
        raise ProbeError("forced test child shutdown") from None


def cleanup(action):
    """A secondary teardown error must never replace the original failure."""
    failing = sys.exc_info()[0] is not None
    try:
        action()
    except Exception as exc:
        category = type(exc).__name__
        code = getattr(exc, "winerror", None)
        if type(code) is int:
            category += f" (WinError {code})"
        if not failing:
            raise ProbeError("test cleanup failed / " + category) from None
        print("Secondary teardown failure", category, file=sys.stderr)


@contextlib.contextmanager
def workspace():
    tmp = tempfile.TemporaryDirectory(dir=Path.home(), prefix="Windows Gemini test ")
    try:
        yield Path(tmp.name)
    finally:
        cleanup(tmp.cleanup)
