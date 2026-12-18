"""Compare the Windows build with the signed manifest and optional public release."""

from __future__ import annotations

import argparse
import hashlib
import os
import runpy
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VERSION = "0.2.3"
ASSET = f"ccfleet-windows-{VERSION}.pyz"
BASE = f"https://github.com/cdcupt/ccfleet/releases/download/windows-v{VERSION}/"


class AssetRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        uri = urllib.parse.urlsplit(newurl)
        if uri.scheme != "https" or uri.netloc not in (
                "release-assets.githubusercontent.com", "objects.githubusercontent.com"):
            raise ValueError("Unexpected GitHub release redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(name):
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}), AssetRedirect())
    for attempt in range(4):
        try:
            with client.open(BASE + name, timeout=20) as response:
                if response.status != 200:
                    raise ValueError("Unexpected release response")
                return response.read(1024 * 1024)
        except OSError:
            if attempt == 3:
                raise RuntimeError("Public asset unavailable") from None
            time.sleep(10)


def check_release(folder, published):
    app = runpy.run_path(str(ROOT / "build.py"))["package"](ROOT)
    signed = ROOT / "releases" / VERSION
    assets = {name: (signed / name).read_bytes() for name in ("SHA256SUMS", "SHA256SUMS.sig")}
    assets[ASSET] = app
    for name, expected in assets.items():
        data = download(name) if published else expected
        if data != expected:
            raise RuntimeError(f"Release mismatch for {name}")
        (folder / name).write_bytes(data)
    verifier = runpy.run_path(str(ROOT / "verify.py"))
    if os.name == "nt":
        binary = verifier["openssh_binary"]("ssh-keygen.exe")
    else:
        binary = Path("/usr/bin/ssh-keygen")
    verify = verifier["verify"]
    if not verify(folder, binary):
        raise RuntimeError("Original signature did not verify")
    print("Public release" if published else "Local build", "verified",
          hashlib.sha256(app).hexdigest(), flush=True)
    command = [sys.executable, "-I"]
    result = subprocess.run([*command, str(folder / ASSET), "--version"],
                            check=True, capture_output=True, text=True, timeout=15)
    if result.stdout.strip() != "CC Fleet Windows " + VERSION:
        raise RuntimeError("Unexpected application version")
    subprocess.run([*command, str(ROOT / "test_acp.py"), str(folder / ASSET)],
                   check=True, timeout=45)
    subprocess.run([*command, str(ROOT / "test_gemini.py"), str(folder / ASSET)],
                   check=True, timeout=90)
    subprocess.run([*command, str(ROOT / "test_sessions.py"), str(folder / ASSET)],
                   check=True, timeout=90)
    changed = app + b"x"
    (folder / ASSET).write_bytes(changed)
    if verify(folder, binary):
        raise RuntimeError("Altered application passed verification")
    checksum = hashlib.sha256(changed).hexdigest()
    (folder / "SHA256SUMS").write_bytes(f"{checksum}  {ASSET}\n".encode())
    if verify(folder, binary):
        raise RuntimeError("Replaced checksums passed verification")
    print("PASS: rejected altered app and replacement checksums")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--published", action="store_true")
    opts = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        check_release(Path(tmp), opts.published)
