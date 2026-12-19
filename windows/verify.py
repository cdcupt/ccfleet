"""Verify a downloaded Windows release before running its Python application."""

import ctypes
import hashlib
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

PUBLIC = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJAfp/o543ltpXhS4vumv2mParGmmLV8mQ42xW9usGhn'  # noqa: E501
PRINCIPAL = 'ccfleet'
ASSET = "ccfleet-windows-0.2.3.pyz"


def windows_folders():
    """Ask Windows directly. Do not search the project, PATH or a user-supplied directory."""
    buf = ctypes.create_unicode_buffer(32768)
    size = ctypes.windll.kernel32.GetSystemDirectoryW(buf, len(buf))
    if 0 < size < len(buf):
        yield Path(buf.value) / "OpenSSH"
    # CSIDL_PROGRAM_FILES follows the actual installation drive and localized path.
    if ctypes.windll.shell32.SHGetFolderPathW(None, 0x26, None, 0, buf) == 0:
        yield Path(buf.value) / "OpenSSH"


def openssh_binary(name, *, pair=False):
    files = ("ssh.exe", "ssh-keygen.exe")
    if name not in files:
        raise ValueError("Unknown OpenSSH tool")
    single = None
    for folder in windows_folders():
        if not folder.is_absolute() or folder.drive.startswith("\\\\"):
            continue
        try:
            if not plain(folder, stat.S_ISDIR):
                continue
            available = {item for item in files if plain(folder / item, stat.S_ISREG)}
        except OSError:
            continue
        if len(available) == 2:
            return folder / name
        if single is None and name in available:
            single = folder / name
    if single is not None and not pair:
        return single
    raise FileNotFoundError("Check the OpenSSH client in System32 or Program Files.")


def plain(path, expected):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return (expected(info.st_mode)
            and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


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
        binary = openssh_binary("ssh-keygen.exe")
        if binary.is_absolute() and verify(Path(__file__).resolve().parent, binary):
            print(f"Verified the CC Fleet release signature and SHA-256 for {ASSET}.")
            sys.exit(0)
    except (AttributeError, OSError, subprocess.SubprocessError):
        pass
    sys.exit("Verification failed. Do not launch this file. Check OpenSSH in System32 or "
             "Program Files and the release.")
