"""Embed the native terminal and ACP adapter in the eight-file signed CLI bundle."""
import base64
import hashlib
import re
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def embed(text, source, name, label):
    digest = hashlib.sha256(source).hexdigest()
    pin = f'{name}_HASH = "{digest}"'
    text, pins = re.subn(rf'^{name}_HASH = "[a-f0-9]{{64}}"$', pin, text, flags=re.M)
    lines = textwrap.wrap(base64.b64encode(source).decode("ascii"), width=92)
    body = "".join(f'    b"{line}"\n' for line in lines)
    resource = name + "_RESOURCE = (\n" + body + ")"
    marker = (rf"(?<=# BEGIN generated {label} resource\n).*?"
              rf"(?=\n# END generated {label} resource)")
    text, blocks = re.subn(marker, resource, text, flags=re.S)
    if (pins, blocks) != (1, 1):
        raise ValueError(f"Could not locate the unique {label} pin and resource in the launcher")
    return text


def main():
    launcher = ROOT / "laptop/ccfleet"
    text = launcher.read_text()
    for module, label in (("native_terminal", "native terminal"), ("acp_client", "ACP client")):
        source = (ROOT / f"ccfleet_agent/gemini_{module}.py").read_bytes()
        text = embed(text, source, module.upper(), label)
    launcher.write_text(text)


if __name__ == "__main__":
    main()
