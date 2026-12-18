"""Build the portable zip application from tracked sources in a fresh output directory."""

from __future__ import annotations

import hashlib
import io
import sys
import zipfile
from pathlib import Path


def package(root):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, source in [
            ("__main__.py", "ccfleet.py"),
            ("fleet_acp.py", "fleet_acp.py"),
            ("fleet_verify.py", "verify.py"),
            ("gemini.py", "gemini.py"),
            ("gemini_link.py", "gemini_link.py"),
            ("gemini_project.py", "gemini_project.py"),
        ]:
            data = (root / source).read_bytes().replace(b"\r\n", b"\n")
            compile(data, name, "exec")
            record = zipfile.ZipInfo(name)
            record.create_system = 3
            record.external_attr = 0o100644 << 16
            archive.writestr(record, data)
    return output.getvalue()


if __name__ == "__main__":
    dest = Path(sys.argv[1])
    dest.mkdir(exist_ok=True)
    content = package(Path(__file__).resolve().parent)
    digest = hashlib.sha256(content).hexdigest()
    filename = "ccfleet-windows-0.2.3.pyz"
    with (dest / filename).open("xb") as f:
        f.write(content)
    checksum = f"{digest}  {filename}\n"
    with (dest / "SHA256SUMS").open("xb") as f:
        f.write(checksum.encode("ascii"))
    print(checksum, end="")
