"""Verify a downloaded Windows release before running its Python application."""

import hashlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PUBLIC = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJAfp/o543ltpXhS4vumv2mParGmmLV8mQ42xW9usGhn'  # noqa: E501
PRINCIPAL = 'ccfleet'
ASSET = "ccfleet-windows-0.2.0.pyz"


def verify(folder, executable):
    sums = (folder / "SHA256SUMS").read_bytes()
    sig = folder / "SHA256SUMS.sig"
    artifact = folder / ASSET
    if (len(sums) > 1024 or not 0 < sig.stat().st_size <= 8192
            or not 0 < artifact.stat().st_size < 1024 * 1024):
        return False
    expected = hashlib.sha256(artifact.read_bytes()).hexdigest()
    if sums != f"{expected}  {ASSET}\n".encode():
        return False
    with tempfile.TemporaryDirectory() as tmp:
        names = Path(tmp) / "allowed_signers"
        names.write_bytes(f'{PRINCIPAL} namespaces="ccfleet-release" {PUBLIC}\n'.encode())
        # Some Windows OpenSSH builds hang when verifying from a Python stdin pipe.
        # Give the verifier a regular file containing the exact bytes compared above.
        manifest = Path(tmp) / "checksums"
        manifest.write_bytes(sums)
        with manifest.open("rb") as stream:
            result = subprocess.run(
                [str(executable), "-Y", "verify", "-f", str(names), "-I", PRINCIPAL,
                 "-n", "ccfleet-release", "-s", str(sig)], stdin=stream, timeout=15,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return result.returncode == 0


if __name__ == "__main__":
    try:
        binary = Path(os.environ["SystemRoot"]) / "System32/OpenSSH/ssh-keygen.exe"
        if binary.is_absolute() and verify(Path(__file__).resolve().parent, binary):
            print(f"Verified the CC Fleet release signature and SHA-256 for {ASSET}.")
            sys.exit(0)
    except (KeyError, OSError, subprocess.SubprocessError):
        pass
    sys.exit("Verification failed. Do not launch this file. Check Windows OpenSSH and the release.")
