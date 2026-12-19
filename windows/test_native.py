"""Check the frozen CI build and isolated profile. This does not verify a release signature."""

from __future__ import annotations

import hashlib
import os
import platform
import re
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

# Independent of the unsigned checksum produced by build.py.
EXPECTED = "d506b64e414bf147121b6b2e441227cf6fb8facc72f606969ddf8c86b6694de5"
VERSION = "CC Fleet Windows 0.2.3"
PROBE = b"synthetic profile roundtrip"


def check_package(app):
    if hashlib.sha256(app.read_bytes()).hexdigest() != EXPECTED:
        raise SystemExit("Candidate digest mismatch")
    result = subprocess.run(
        [sys.executable, "-IB", app, "--version"], capture_output=True, timeout=15, check=True
    )
    if result.stdout.decode().splitlines() != [VERSION] or result.stderr:
        raise SystemExit("Candidate version mismatch")
    print("PASS", VERSION, EXPECTED)


def check_tools(cli):
    ssh, keygen = [
        Path(cli.system_binary("OpenSSH/" + name, pair=True))
        for name in ("ssh.exe", "ssh-keygen.exe")
    ]
    assert ssh.parent == keygen.parent
    ps = cli.system_binary("WindowsPowerShell/v1.0/powershell.exe")
    for name, command, pattern in [
        ("OpenSSH", [ssh, "-V"], r"OpenSSH(?:_for_Windows)?_[0-9.]+(?:p[0-9]+)?"),
        ("PowerShell", [ps, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                        "$PSVersionTable.PSVersion.ToString()"], r"[0-9]+(?:\.[0-9]+){1,3}"),
    ]:
        result = subprocess.run(command, capture_output=True, timeout=10, check=True)
        version = re.search(pattern, (result.stdout + result.stderr).decode("ascii", "replace"))
        assert version, "component version unavailable"
        print(name, version.group())
    print("Windows", sys.getwindowsversion().build, "Python", platform.python_version())


def check_profile(cli, link, app):
    # A disposable user state directory is set before making any call to saved() or save().
    if os.name == "nt":
        def invoke(action, data):
            child = subprocess.run(
                [sys.executable, "-IB", __file__, action, app],
                input=data, capture_output=True, timeout=15,
            )
            assert child.returncode == 0 and not child.stderr, action
            return child.stdout

        raw = invoke("protect", PROBE)
        assert raw and PROBE not in raw
        cli.save(link.PROFILE, raw)
        assert not invoke("read", cli.saved(link.PROFILE))
        damaged = raw[:-1] + bytes([raw[-1] ^ 1])
        cli.save(link.PROFILE, damaged)
        try:
            link.profile(cli)
        except link.Problem as exc:
            assert "unlock the pairing" in str(exc) and PROBE.decode() not in str(exc)
        else:
            raise AssertionError("damaged profile accepted")
        assert cli.saved(link.PROFILE) == damaged
        print("PASS cross-process DPAPI roundtrip and corrupt profile rejection")
    else:
        cli.save(link.PROFILE, b"synthetic-corrupt-profile")
        print("SKIP native Windows tools and cross-process DPAPI")
    stored = cli.saved(link.PROFILE)
    assert stored
    with patch.object(link.getpass, "getpass") as ask, patch.object(link, "register") as register:
        failure = cli.Error(PROBE.decode())
        with patch.object(cli, "protected", side_effect=failure), patch.object(cli, "save") as save:
            try:
                link.profile(cli)
            except link.Problem as exc:
                assert "unlock the pairing" in str(exc) and PROBE.decode() not in str(exc)
            else:
                raise AssertionError("locked profile accepted")
            save.assert_not_called()
        ask.assert_not_called()
        register.assert_not_called()
    result = subprocess.run(
        [sys.executable, "-IB", app, "gemini", "--full-access"],
        stdin=subprocess.DEVNULL, capture_output=True, timeout=10,
    )
    assert result.returncode == 1 and not result.stdout
    assert b"asks before each edit or command" in result.stderr and b"/access" in result.stderr
    assert PROBE not in result.stderr and b"Traceback" not in result.stderr
    assert cli.saved(link.PROFILE) == stored
    print("PASS unlock failure and full-access refusal preserve the existing profile")


if __name__ == "__main__":
    path = Path(sys.argv[-1]).resolve()
    option = sys.argv[1] if len(sys.argv) == 3 else None
    if option == "--require-windows" and os.name != "nt":
        raise SystemExit("Native Windows runner required")
    if option in (None, "--require-windows"):
        check_package(path)
    sys.path.insert(0, str(path))
    import gemini_link

    module = type(sys)("fixture")
    module.__dict__.update(runpy.run_path(str(path), run_name="fixture"))
    if option in (None, "--require-windows"):
        with tempfile.TemporaryDirectory() as home:
            os.environ["LOCALAPPDATA"] = home
            if os.name == "nt":
                check_tools(module)
            check_profile(module, gemini_link, path)
    else:
        assert os.name == "nt"
        data = sys.stdin.buffer.read(16385)
        if option == "protect":
            assert data == PROBE
            sys.stdout.buffer.write(module.protected(PROBE))
        else:
            assert option == "read" and module.protected(data, decrypt=True) == PROBE
