"""Portable tests. Run from the repository or directly on Windows without dependencies."""

from __future__ import annotations

import contextlib
import http.client
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cli = load("ccfleet")
acp = load("fleet_acp")
build = load("build")
DUMMY = "ccf_api_" + "A" * 43
ROUTER = "ccf_or_" + "B" * 43


def status():
    return dict(ready=True, provider="anthropic", mode="sticky", base_url=cli.ORIGIN,
                slots=[dict(id="slot-demo", name="example", ready=True)],
                key=dict(slot_ids=["slot-demo"], provider="anthropic"),
                api_models=[dict(id="fleet-gemini")])


class Windows(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, LOCALAPPDATA=str(self.root),
                         CCFLEET_GATEWAY_TOKEN=DUMMY, CCFLEET_OPENROUTER_TOKEN=ROUTER)
        env.start()
        self.addCleanup(env.stop)
        self.out = io.StringIO()
        redirect = contextlib.redirect_stdout(self.out)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def test_build_is_portable_and_reproducible(self):
        data = build.package(Path(__file__).parent)
        self.assertEqual(data, build.package(Path(__file__).parent))
        path = self.root / "project with spaces 測試.pyz"
        path.write_bytes(data)
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(archive.namelist(), ["__main__.py", "fleet_acp.py",
                                                   "fleet_verify.py", "gemini.py",
                                                   "gemini_link.py",
                                                   "gemini_project.py"])
            self.assertIsNone(archive.testzip())
        result = subprocess.run([sys.executable, "-I", str(path), "--version"],
                                capture_output=True, check=True)
        self.assertIn(cli.VERSION.encode(), result.stdout)

    def test_openssh_locations(self):
        verifier = load("verify")
        system = self.root / "System32/OpenSSH"
        standalone = self.root / "Program Files/OpenSSH"
        for folder in (system, standalone):
            folder.mkdir(parents=True)
        with patch.object(verifier, "windows_folders", return_value=[system, standalone]), \
                patch.object(cli, "__file__", str(self.root / "ccfleet.pyz/__main__.py")), \
                patch.dict(sys.modules, fleet_verify=verifier), \
                patch.dict(os.environ, PATH=str(self.root)):
            (self.root / "ssh.exe").touch()
            (self.root / "ssh-keygen.exe").touch()
            with self.assertRaises(cli.Error):
                cli.system_binary("OpenSSH/ssh.exe")
            (system / "ssh.exe").touch()
            (standalone / "ssh-keygen.exe").touch()
            with self.assertRaises(cli.Error):
                cli.system_binary("OpenSSH/ssh.exe", pair=True)
            self.assertEqual(verifier.openssh_binary("ssh-keygen.exe"),
                             standalone / "ssh-keygen.exe")
            (standalone / "ssh.exe").touch()
            for name in ("ssh.exe", "ssh-keygen.exe"):
                self.assertEqual(cli.system_binary("OpenSSH/" + name, pair=True),
                                 str(standalone / name))
                self.assertEqual(verifier.openssh_binary(name), standalone / name)
            (system / "ssh-keygen.exe").touch()
            self.assertEqual(verifier.openssh_binary("ssh.exe"), system / "ssh.exe")
            with self.assertRaises(ValueError):
                verifier.openssh_binary("../ssh.exe")

    def test_gateway_redaction(self):
        with patch.object(cli, "fetch", return_value=status()) as call:
            self.assertEqual(cli.run(["status", "--slot", "slot-demo", "--json"]), 0)
        call.assert_called_once_with("/api/gateway/status?slot=slot-demo", DUMMY)
        self.assertNotIn(DUMMY, self.out.getvalue())
        self.assertNotIn("example", self.out.getvalue())

    def test_invalid_server_fields(self):
        for bad in ({"base_url": "https://evil.example"}, {"provider": "unknown"},
                    {"ready": "yes"}, {"slots": [{"id": "slot-other", "ready": True}]},
                    {"key": {"slot_ids": ["x1", "x1"]}}, {"api_models": [{"id": "surprise"}]}):
            with patch.object(cli, "fetch", return_value={**status(), **bad}), \
                    self.assertRaises(cli.Error):
                cli.gateway(DUMMY, "")

    def test_reject_duplicates_and_redirects(self):
        with self.assertRaises(cli.Error):
            cli.parse(b'{"ready":false,"ready":true}')
        self.assertIsNone(cli.NoRedirect().redirect_request(None, None, 307, "", {}, "https://x"))

    def test_setup_checks_before_save(self):
        with patch.object(cli, "fetch", return_value={}), patch.object(cli, "save") as save, \
                self.assertRaises(cli.Error):
            cli.run(["setup"])
        save.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows user DPAPI")
    def test_dpapi_roundtrip_on_only_the_synthetic_profile(self):
        with patch.object(cli, "fetch", return_value=status()):
            self.assertEqual(cli.run(["setup"]), 0)
            raw = cli.saved("gateway.dpapi")
            self.assertNotIn(DUMMY.encode(), raw)
            self.assertEqual(cli.protected(raw, decrypt=True), DUMMY.encode())
            with self.assertRaises(cli.Error):
                cli.protected(raw[:-1] + bytes([raw[-1] ^ 1]), decrypt=True)

    def test_no_fallback_and_no_unavailable_model(self):
        with patch.object(cli, "fetch", return_value=dict(status(), ready=False)), \
                patch.object(cli, "launch") as start:
            self.assertEqual(cli.run(["claude", "--check"]), 1)
            with self.assertRaises(cli.Error):
                cli.run(["start"])
            start.assert_not_called()
        with patch.object(cli, "fetch", return_value=status()), self.assertRaises(cli.Error):
            cli.run(["acp", "--model", "fleet-gpt"])

    def test_named_api_checks_require_an_explicit_grant(self):
        with patch.object(cli, "fetch", return_value=status()):
            with self.assertRaises(cli.Error):
                cli.run(["claude", "--check", "--model", "fleet-gpt"])
            self.assertEqual(cli.run(["claude", "--check", "--model", "fleet-gemini"]), 0)

    def test_missing_optional_headers_stay_absent(self):
        with cli.relay(DUMMY, "slot-demo", False, False) as (address, token), \
                patch.object(cli, "connection") as connect:
            upstream = connect.return_value
            response = upstream.getresponse.return_value
            response.status = 200
            response.getheader.side_effect = lambda name, default=None: default
            response.read1.return_value = b""
            with contextlib.closing(http.client.HTTPConnection(address[7:], timeout=4)) as c:
                c.request("POST", "/v1/messages", b"{}", {"x-api-key": token})
                self.assertEqual(c.getresponse().status, 200)
            headers = upstream.request.call_args.args[3]
            self.assertEqual(headers["X-CCFleet-Slot"], "slot-demo")
            for name in ("Anthropic-Beta", "Anthropic-Version", "Accept"):
                self.assertNotIn(name, headers)

    def test_slot_preference(self):
        with patch.object(cli, "fetch", return_value=status()):
            self.assertEqual(cli.run(["use", "slot-demo"]), 0)
            self.assertEqual(cli.saved("slot"), b"slot-demo")
            self.assertEqual(cli.run(["use", "pool"]), 0)
            self.assertEqual(cli.saved("slot"), b"pool")
        with self.assertRaises(cli.Error):
            cli.run(["use", "slot\nBad: true"])

    def test_image_catalog_requires_support(self):
        data = {"data": [{"id": "vendor/text"}]}
        with patch.object(cli, "fetch", return_value=data), self.assertRaises(cli.Error):
            cli.run(["openrouter-images", "--check"])
        data["data"][0]["input_modalities"] = ["image"]
        with patch.object(cli, "fetch", return_value=data):
            self.assertEqual(cli.run(["openrouter-images", "--check"]), 0)

    def test_child_boundaries(self):
        exe = [r"C:\Program Files\Claude\claude.exe"]

        def child(argv, **kw):
            self.assertEqual(argv.count("--settings"), 1)
            data = Path(argv[argv.index("--settings") + 1]).read_text()
            self.assertNotIn(kw["env"]["ANTHROPIC_AUTH_TOKEN"], data)
            for value in [DUMMY, ROUTER, "prompt-in-stdin"]:
                self.assertNotIn(value, repr(argv) + data + repr(kw["env"]))
            self.assertIn("--continue", argv)
            self.assertNotIn("--dangerously-skip-permissions", argv)
            self.assertEqual(kw["input"], b"prompt-in-stdin")
            return SimpleNamespace(returncode=17)

        with patch.object(cli, "claude_binary", return_value=exe), \
                patch.object(cli, "fetch", return_value=status()), \
                patch.object(subprocess, "run", child):
            for _ in range(2):
                self.assertEqual(cli.run(["claude", "-c", "-p", "prompt-in-stdin"]), 17)
        self.assertEqual(len(exe), 1)

    def test_loopback_rejects_unauthorized_requests(self):
        with cli.relay(DUMMY, "", False, False) as (address, token), \
                patch.object(cli, "connection") as conn:
            for path, headers, status_code in [
                ("/v1/messages", {}, 403), ("/other", {"x-api-key": token}, 404),
                ("/v1/messages", {"x-api-key": token, "Origin": "https://example.org"}, 403),
                ("/v1/messages", {"x-api-key": token, "Host": "example.org"}, 403),
            ]:
                with contextlib.closing(http.client.HTTPConnection(address[7:], timeout=3)) as c:
                    c.request("POST", path, b"{}", headers)
                    self.assertEqual(c.getresponse().status, status_code)
            conn.assert_not_called()

    def test_backend_uses_argv_and_strict_ssh(self):
        with patch.object(cli, "system_binary", return_value="system"):
            cmd = cli.backend_command(cli.parser().parse_args(
                ["host", "work", "--cwd", "/tmp/it's here", "--", "claude", "-p", "$(exit)"]))
            self.assertIn("StrictHostKeyChecking=yes", cmd)
            self.assertIn("ForwardAgent=no", cmd)
            self.assertIn("'$(exit)'", cmd[-1])
            self.assertIn("'/tmp/it'", cmd[-1])
            cmd = cli.backend_command(cli.parser().parse_args(
                ["wsl", "--distro", "Ubuntu", "--", "claude", "-p", "$HOME"]))
            self.assertIn("--exec", cmd)
            self.assertEqual(cmd[-1], "$HOME")
            for args in (["host", "invalid alias", "--", "list"],
                         ["host", "dev", "--", "login", "--code", "test"],
                         ["wsl", "--", "gemini", "--acp"]):
                with self.assertRaises(cli.Error):
                    cli.backend_command(cli.parser().parse_args(args))

    def test_acp_map_changes_only_matching_session(self):
        local = r"D:\Example\test"
        remote = "/Users/example/project"
        line = json.dumps({"jsonrpc": "2.0", "method": "session/new",
                           "params": {"cwd": local}}).encode() + b"\n"
        mapped = cli.map_request(line, local, remote)
        self.assertEqual(json.loads(mapped)["params"]["cwd"], remote)
        with self.assertRaises(cli.Error):
            cli.map_request(line, local + "x", remote)
        other = line.replace(b"session/new", b"session/prompt")
        self.assertEqual(cli.map_request(other, local, remote), other)


class Protocol(unittest.TestCase):
    def setUp(self):
        self.stream = io.BytesIO()
        self.adapter = acp.Adapter("fleet-gemini", DUMMY, "", cli.connection, self.stream,
                                   cli.VERSION)
        self.call("initialize", protocolVersion=1)

    def call(self, method, **params):
        ident = None if method == "session/cancel" else 7
        with self.adapter.lock:
            self.adapter.process(dict(jsonrpc="2.0", id=ident, method=method, params=params))
            lines = self.stream.getvalue().splitlines()
            return json.loads(lines[-1])

    def session(self):
        return self.call("session/new", cwd=str(Path.cwd()))["result"]["sessionId"]

    def test_capacity_and_local_status(self):
        a, b = self.session(), self.session()
        self.assertNotEqual(a, b)
        self.assertIn("error", self.call("session/new", cwd=str(Path.cwd())))
        self.call("session/prompt", sessionId=b, prompt=[dict(type="text", text="/access")])
        self.assertIn(b"No file access", self.stream.getvalue())
        self.call("session/close", sessionId=b)
        self.assertNotEqual(a, self.session())

    def test_cancel_is_per_session(self):
        paused, resume = threading.Event(), threading.Event()
        a, b = self.session(), self.session()

        def wait(*_):
            paused.set()
            resume.wait(2)
            return "late output", "end_turn"

        with patch.object(acp, "message", wait):
            self.call("session/prompt", sessionId=a, prompt=[dict(type="text", text="hello")])
            self.assertTrue(paused.wait(2))
            result = self.call("session/cancel", sessionId=a)
            self.assertEqual(result["result"]["stopReason"], "cancelled")
            resume.set()
        self.assertIn(b, self.adapter.sessions)
        self.assertNotIn("channel", self.adapter.sessions[a])

    def test_no_implicit_file_or_tool_access(self):
        sid = self.session()
        with self.assertRaises(acp.Invalid):
            self.call("session/prompt", sessionId=sid, prompt=[dict(type="resource_link")])
        with self.assertRaises(acp.Invalid):
            self.call("session/set_model", sessionId=sid, modelId="fleet-gpt")


if __name__ == "__main__":
    result = unittest.main(exit=False).result
    if os.name == "nt" and (result.testsRun < 19 or result.skipped):
        raise SystemExit("Expected all Windows tests to run without skips")
    sys.exit(not result.wasSuccessful())
