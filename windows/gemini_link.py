"""Fleet workspace registration, pinned SSH over WSS and editor framing.

No host alias, user SSH configuration, local TCP listener or API model is involved.
"""

from __future__ import annotations

import base64
import contextlib
import getpass
import hashlib
import http.client
import json
import os
import queue
import re
import secrets
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
import warnings
from pathlib import Path

HOST = "ccfleet.io"
ENDPOINT = "wss://ccfleet.io/api/cli/connect"
PROFILE = "gemini.dpapi"
MAX = 4 * 1024 * 1024
GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class Problem(Exception):
    """Only fixed, customer-safe messages."""


def require(ok, message="Invalid Fleet workspace response."):
    if not ok:
        raise Problem(message)


def fields(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs))
    return data


def decode(data):
    msg = json.loads(data.decode("utf-8"), object_pairs_hook=fields)
    require(isinstance(msg, dict))
    return msg


def public_key(line):
    require(isinstance(line, str) and len(line) < 4096 and "\n" not in line and "\r" not in line)
    parts = line.split()
    require(
        len(parts) >= 2
        and parts[0]
        in (
            "ssh-ed25519",
            "ssh-rsa",
            "ecdsa-sha2-nistp256",
            "ecdsa-sha2-nistp384",
            "ecdsa-sha2-nistp521",
        )
    )
    key = base64.b64decode(parts[1], validate=True)
    name = parts[0].encode()
    require(key.startswith(struct.pack(">I", len(name)) + name) and len(key) >= 32)
    return " ".join(parts[:2])


def validate(data):
    require(
        isinstance(data, dict)
        and data.get("workspace_only") is True
        and data.get("endpoint") == ENDPOINT
        and data.get("version") == 1
    )
    for name, pattern in (
        ("user", r"[a-zA-Z_][a-zA-Z0-9_-]{0,62}"),
        ("device_id", r"d[0-9a-f]{16}"),
        ("device_token", r"ccf_dev_[A-Za-z0-9_-]{43}"),
    ):
        value = data.get(name)
        require(isinstance(value, str) and re.fullmatch(pattern, value))
    return {
        **{
            k: data[k]
            for k in ("user", "device_id", "device_token", "workspace_only", "endpoint", "version")
        },
        "host_key": public_key(data.get("host_key")),
    }


def register(code, pub):
    require(
        re.fullmatch(r"agy1-ccf_(?:pair|enroll)_[A-Za-z0-9_-]{43}", code),
        "Use a Gemini pairing or setup code, not a Fleet gateway key.",
    )
    body = json.dumps(
        {
            "purpose": "antigravity-workspace",
            "device_name": "Windows",
            "public_key": public_key(pub),
        }
    ).encode()
    with contextlib.closing(http.client.HTTPSConnection(HOST, timeout=30)) as conn:
        conn.request(
            "POST",
            "/api/cli/register",
            body,
            {"Authorization": "Bearer " + code[5:], "Content-Type": "application/json"},
        )
        reply = conn.getresponse()
        require(reply.status == 201, "Pairing failed. Check access and use a fresh Gemini code.")
        raw = reply.read(16385)
        require(len(raw) <= 16384)
        return validate(decode(raw))


def profile(cli):
    raw = cli.saved(PROFILE)
    require(raw, "Run ccfleet pair gemini in PowerShell first.")
    try:
        obj = decode(cli.protected(raw, decrypt=True))
    except cli.Error:
        raise Problem(
            "Windows could not unlock the pairing. Use the same signed-in Windows user "
            "and check the local profile before pairing again."
        ) from None
    folder = obj.get("folder")
    require(isinstance(folder, str) and re.fullmatch("gemini-[a-f0-9]{32}", folder))
    return validate(obj), cli.state(folder)


def check_protection(cli):
    # Check the current logon context before asking for a one-time code.
    probe = b"CC Fleet local pairing check"
    try:
        protected = cli.protected(probe)
        if cli.protected(protected, decrypt=True) == probe:
            return
    except cli.Error:
        pass
    raise Problem(
        "Windows cannot protect this profile. No setup code was requested. "
        "Try PowerShell in your signed-in Windows desktop session."
    )


def pair(cli, replace):
    if cli.saved(PROFILE) is not None and not replace:
        print("Gemini is already paired. Use ccfleet pair gemini --replace to pair again.")
        return
    require(
        os.name == "nt" and sys.stdin.isatty() and sys.stderr.isatty(),
        "Pair in an interactive Windows PowerShell terminal.",
    )
    check_protection(cli)
    keygen = cli.system_binary("OpenSSH/ssh-keygen.exe", pair=True)
    cli.system_binary("OpenSSH/ssh.exe", pair=True)
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            code = getpass.getpass("Paste your Gemini setup code (hidden): ").strip()
        except getpass.GetPassWarning:
            raise Problem("A hidden terminal prompt is required.") from None
    require(
        re.fullmatch(r"agy1-ccf_(?:pair|enroll)_[A-Za-z0-9_-]{43}", code),
        "Use a Gemini pairing or setup code from the subscription page.",
    )
    folder = cli.state("gemini-" + secrets.token_hex(16))
    folder.mkdir(parents=True)
    # OpenSSH creates and owns this user's device identity. Never copy it into the project.
    with contextlib.ExitStack() as cleanup:
        cleanup.callback(folder.rmdir)
        for name in ("identity", "identity.pub", "known_hosts"):
            cleanup.callback((folder / name).unlink, missing_ok=True)
        subprocess.run(
            [keygen, "-q", "-t", "ed25519", "-C", "ccfleet", "-N", "", "-f", "identity"],
            cwd=folder,
            check=True,
            timeout=30,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        result = register(code, (folder / "identity.pub").read_text("ascii").strip())
        with (folder / "known_hosts").open("x", encoding="ascii", newline="\n") as f:
            f.write("fleet-gemini " + result["host_key"] + "\n")
        result["folder"] = folder.name
        cli.save(PROFILE, cli.protected(json.dumps(result).encode()))
        cleanup.pop_all()
    print("Paired this Windows user. Open a project and run ccfleet gemini.")
    if replace:
        print("Check your Gemini device list to retire the previous pairing when no longer used.")


def upgrade(sock, token):
    nonce = base64.b64encode(os.urandom(16))
    end = time.monotonic() + 20
    sock.sendall(
        b"GET /api/cli/connect HTTP/1.1\r\nHost: ccfleet.io\r\n"
        b"Connection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Version: 13\r\n"
        b"Sec-WebSocket-Key: "
        + nonce
        + b"\r\nAuthorization: Bearer "
        + token.encode("ascii")
        + b"\r\n\r\n"
    )
    raw = bytearray()
    while b"\r\n\r\n" not in raw:
        left = end - time.monotonic()
        require(left > 0)
        sock.settimeout(left)
        chunk = sock.recv(4096)
        require(chunk and len(raw) + len(chunk) <= 65536)
        raw.extend(chunk)
    head, initial = bytes(raw).split(b"\r\n\r\n", 1)
    lines = head.split(b"\r\n")
    require(lines[0].startswith(b"HTTP/1.1 101 "), "Fleet did not accept the device.")
    headers = {}
    for line in lines[1:]:
        k, sep, v = line.partition(b":")
        k = k.lower()
        require(sep and re.fullmatch(rb"[a-z0-9-]+", k))
        if k in (b"upgrade", b"connection", b"sec-websocket-accept"):
            require(k not in headers)
        headers[k] = v.strip()
    require(
        headers.get(b"upgrade", b"").lower() == b"websocket"
        and b"upgrade" in [x.strip().lower() for x in headers.get(b"connection", b"").split(b",")]
        and headers.get(b"sec-websocket-accept")
        == base64.b64encode(hashlib.sha1(nonce + GUID).digest())
        and b"sec-websocket-extensions" not in headers
        and b"sec-websocket-protocol" not in headers
    )
    sock.settimeout(None)
    return bytearray(initial)


def frame(data, opcode=2):
    mask = os.urandom(4)
    n = len(data)
    size = (
        bytes([128 + n])
        if n < 126
        else (b"\xfe" + struct.pack(">H", n) if n < 65536 else b"\xff" + struct.pack(">Q", n))
    )
    return bytes([128 + opcode]) + size + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data))


def pump(sock, buf, incoming, outgoing):
    """Full duplex binary SSH, including the first frame coalesced with HTTP 101."""
    lock = threading.Lock()

    def send(data, op):
        with lock:
            sock.sendall(frame(data, op))

    def upload():
        try:
            while chunk := incoming.read(32768):
                send(chunk, 2)
        except OSError:
            pass
        finally:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)

    def take(n):
        while len(buf) < n:
            data = sock.recv(65536)
            if not data:
                raise EOFError
            buf.extend(data)
        result = bytes(buf[:n])
        del buf[:n]
        return result

    threading.Thread(target=upload, daemon=True).start()
    while True:
        a, n = take(2)
        require(a in (130, 136, 137, 138) and n < 128)
        if n == 126:
            n = int.from_bytes(take(2), "big")
        elif n == 127:
            n = int.from_bytes(take(8), "big")
        require(n <= 2097152 and (a == 130 or n <= 125))
        data = take(n)
        if a == 130:
            outgoing.write(data)
            outgoing.flush()
        elif a == 136:
            return
        elif a == 137:
            send(data, 10)


def proxy(cli, ident):
    data, _ = profile(cli)
    require(ident == data["device_id"] and not sys.stdin.isatty() and not sys.stdout.isatty())
    # Raw descriptor reads avoid holding a buffered stdin lock during proxy shutdown.
    with (
        socket.create_connection((HOST, 443), timeout=15) as raw,
        ssl.create_default_context().wrap_socket(raw, server_hostname=HOST) as sock,
    ):
        buf = upgrade(sock, data["device_token"])
        with open(0, "rb", buffering=0, closefd=False) as incoming:
            pump(sock, buf, incoming, sys.stdout.buffer)


def command(ssh, python, app, data):
    # ProxyCommand is parsed a second time by OpenSSH. Never interpolate user/model strings.
    args = []
    for value in [python, app]:
        path = Path(value).absolute().as_posix()
        require(
            not re.search(r'[\x00-\x1f"\x7f%&|<>!^\x60$]', path),
            "Move the Windows app to a plain local folder.",
        )
        args.append('"' + path + '"')
    bridge = f"{args[0]} -I {args[1]} _gemini_proxy {data['device_id']}"
    return [
        ssh,
        "-T",
        "-F",
        "none",
        "-o",
        "ProxyCommand=" + bridge,
        "-o",
        "HostKeyAlias=fleet-gemini",
        "-o",
        "UserKnownHostsFile=known_hosts",
        "-o",
        "GlobalKnownHostsFile=none",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "CheckHostIP=no",
        "-o",
        "UpdateHostKeys=no",
        "-o",
        "BatchMode=yes",
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "IdentityAgent=none",
        "-i",
        "identity",
        "-o",
        "ClearAllForwardings=yes",
        "-o",
        "ForwardAgent=no",
        "-o",
        "ForwardX11=no",
        "-o",
        "PermitLocalCommand=no",
        "-o",
        "ServerAliveInterval=15",
        "-o",
        "ServerAliveCountMax=2",
        "-o",
        "ConnectTimeout=25",
        data["user"] + "@fleet-gemini",
        "ccfleet-gemini-editor-v1",
    ]


def start(cli):
    data, directory = profile(cli)
    for name in ("identity", "known_hosts"):
        leaf = directory / name
        info = leaf.lstat()
        require(
            leaf.is_file()
            and info.st_nlink == 1
            and not leaf.is_symlink()
            and not getattr(info, "st_file_attributes", 0) & 1024
        )
    require(
        (directory / "known_hosts").read_text("ascii") == "fleet-gemini " + data["host_key"] + "\n"
    )
    ssh = cli.system_binary("OpenSSH/ssh.exe", pair=True)
    args = command(ssh, sys.executable, sys.argv[0], data)
    return subprocess.Popen(
        args,
        cwd=directory,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )


def read_exact(stream, size):
    output = bytearray()
    while len(output) < size:
        part = stream.read(size - len(output))
        if not part:
            raise EOFError
        output.extend(part)
    return bytes(output)


def receive(stream):
    n = int.from_bytes(read_exact(stream, 4), "big")
    require(0 < n <= MAX)
    return decode(read_exact(stream, n))


def packet(message):
    raw = json.dumps(message, ensure_ascii=False, allow_nan=False).encode()
    require(0 < len(raw) <= MAX)
    return struct.pack(">I", len(raw)) + raw


class Link:
    def __init__(self, process):
        self.process = process
        self.events = queue.Queue(16)
        self.lock = threading.Lock()
        self.closed = threading.Event()
        threading.Thread(target=self.reader, daemon=True).start()

    def reader(self):
        try:
            while not self.closed.is_set():
                self.enqueue(receive(self.process.stdout))
        except (ValueError, EOFError, OSError, Problem, RecursionError):
            self.enqueue(None)

    def enqueue(self, message):
        # A permission dialog may outlast the queue. Preserve message order and EOF.
        while not self.closed.is_set():
            try:
                self.events.put(message, timeout=0.25)
                return
            except queue.Full:
                continue

    def send(self, msg):
        with self.lock:
            if self.closed.is_set():
                raise EOFError
            self.process.stdin.write(packet(msg))
            self.process.stdin.flush()

    def get(self, timeout=920, *, opening=False):
        try:
            msg = self.events.get(timeout=timeout)
        except queue.Empty:
            if opening:
                raise Problem(
                    "Gemini session startup timed out. Keep any working thread open "
                    "and retry the new thread later."
                ) from None
            raise Problem("The Gemini service timed out. No prompt was replayed.") from None
        require(msg is not None, "Fleet connection closed. Check pairing and slot availability.")
        if msg.get("type") == "error":
            busy = "busy" in str(msg.get("message", "")).lower()
            raise Problem(
                "Gemini is busy. Keep your existing thread and retry later."
                if busy
                else "The Gemini service declined the request. Check slot availability."
            )
        return msg

    def close(self):
        if self.closed.is_set():
            return
        self.closed.set()
        with contextlib.suppress(OSError, ValueError):
            self.process.stdin.close()
        try:
            self.process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)
