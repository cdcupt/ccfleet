"""Windows workspace operations for a single local Gemini editor thread."""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import os
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from pathlib import Path

from gemini_link import Problem, require

LIMIT = 192 * 1024
OUTPUT_LIMIT = 32000
LOCK = threading.Lock()
DENY = {
    ".git",
    ".ssh",
    ".aws",
    ".azure",
    ".agents",
    ".codex",
    ".ccfleet",
    ".claude",
    ".vscode",
    ".idea",
    ".config",
    ".gemini",
    ".gnupg",
    "node_modules",
    "__pycache__",
    "appdata",
    ".pypirc",
    ".npmrc",
    ".netrc",
    ".venv",
    ".git-credentials",
    ".bash_history",
    ".zsh_history",
    "known_hosts",
    "authorized_keys",
    "ntuser.dat",
    ".kube",
    ".docker",
}
RESERVED = re.compile(
    r"^(con|prn|nul|aux|conin\$|conout\$|com[1-9¹²³]|lpt[1-9¹²³]) *(?:\.|$)", re.I
)
SKILL = re.compile(r"[a-z][a-z0-9_-]{0,63}")


def display(text):
    # Normalize real CRLFs and progress-line CRs. Never unescape literal user text.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(
        c if c in "\n\t" or not unicodedata.category(c).startswith("C") else f"\\u{ord(c):04x}"
        for c in text
    )


def name_ok(name):
    lower = name.casefold()
    return (
        name
        and not name.endswith((".", " "))
        and not RESERVED.match(name)
        and len(name.encode()) <= 255
        and not re.search(r'[:<>?"*|/\\~]', name)
        and not any(unicodedata.category(c).startswith("C") for c in name)
        and lower not in DENY
        and not lower.endswith((".pem", ".key", ".pfx", ".dpapi"))
        and not lower.startswith((".env", "credentials", "secrets", "id_rsa", "id_ed25519"))
    )


def parts(path):
    require(isinstance(path, str) and 0 < len(path.encode()) <= 1024)
    items = path.split("/")
    require(len(items) <= 64 and all(name_ok(s) for s in items))
    return items


def safe(item):
    return not stat.S_ISLNK(item.st_mode) and not getattr(item, "st_file_attributes", 0) & 1024


@contextlib.contextmanager
def pinned(directory):
    """Hold a non-delete-sharing handle while walking each Windows directory."""
    if os.name != "nt":
        require(safe(directory.lstat()) and directory.is_dir())
        yield
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True, winmode=0x800)
    create = kernel.CreateFileW
    create.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_void_p,
    ]
    create.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = create(str(directory), 0, 3, None, 3, 0x02200000, None)
    require(handle not in (None, ctypes.c_void_p(-1).value), "Project directory unavailable.")
    try:
        info = directory.lstat()
        require(safe(info) and stat.S_ISDIR(info.st_mode))
        yield
    finally:
        kernel.CloseHandle(handle)


def regular(info):
    return safe(info) and stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def snapshot(p):
    try:
        info = p.lstat()
    except FileNotFoundError:
        return None
    require(regular(info) and info.st_size <= LIMIT)
    with p.open("rb") as f:
        actual = os.fstat(f.fileno())
        require(regular(actual) and os.path.samestat(info, actual))
        data = f.read(LIMIT + 1)
        require(len(data) <= LIMIT and b"\0" not in data)
        return data.decode(), hashlib.sha256(data).digest()


# The launcher waits for the parent to assign its existing process handle to the
# command's job. No PowerShell or project code runs until that step succeeds.
# Only the fixed launcher is Python source. PowerShell receives the original argv.
_LAUNCHER = (
    "import subprocess, sys\n"
    "if sys.stdin.buffer.read(1) != b'1': sys.exit(125)\n"
    "sys.exit(subprocess.call(sys.argv[1:], stdin=subprocess.DEVNULL))\n"
)


@contextlib.contextmanager
def command_process(argv, **kwargs):
    """Own just this command tree. Never enumerate processes or kill by name."""
    if os.name != "nt":
        with subprocess.Popen(argv, stdin=subprocess.DEVNULL, **kwargs) as proc:
            try:
                yield proc
            finally:
                if proc.poll() is None:
                    proc.kill()
        return

    kernel = ctypes.WinDLL("kernel32", use_last_error=True, winmode=0x800)
    handle = ctypes.c_void_p
    kernel.CreateJobObjectW.argtypes = [handle, ctypes.c_wchar_p]
    kernel.CreateJobObjectW.restype = handle
    kernel.AssignProcessToJobObject.argtypes = [handle, handle]
    kernel.TerminateJobObject.argtypes = [handle, ctypes.c_uint]
    kernel.CloseHandle.argtypes = [handle]
    job = kernel.CreateJobObjectW(None, None)
    require(job, "Could not create an isolated command job.")
    try:
        args = [sys.executable, "-ISB", "-c", _LAUNCHER, *argv]
        with subprocess.Popen(args, stdin=subprocess.PIPE, **kwargs) as proc:
            # CPython's Windows Popen owns this exact native handle until exit.
            native = getattr(proc, "_handle", None)
            if native is None or not kernel.AssignProcessToJobObject(job, int(native)):
                proc.kill()
                raise Problem("Could not attach the Windows command job.")
            try:
                proc.stdin.write(b"1")
                proc.stdin.close()
                yield proc
            except BaseException:
                # Close inherited stdout handles before Popen waits on its pipe reader.
                if not kernel.TerminateJobObject(job, 1) and proc.poll() is None:
                    proc.kill()
                raise
    finally:
        kernel.CloseHandle(job)


def run_command(cli, root, command, cancelled):
    """Only called after explicit local approval. This is a user process, not a sandbox."""
    try:
        ps = cli.system_binary("WindowsPowerShell/v1.0/powershell.exe")
    except cli.Error as exc:
        # Report a failed tool and let the service finish this turn.
        raise Problem(str(exc)) from None
    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper()
        in {
            "PATH",
            "PATHEXT",
            "SYSTEMROOT",
            "WINDIR",
            "COMSPEC",
            "USERPROFILE",
            "LOCALAPPDATA",
            "TEMP",
            "TMP",
            "SYSTEMDRIVE",
            "APPDATA",
            "PROGRAMDATA",
            "PROGRAMFILES",
            "PROGRAMFILES(X86)",
        }
    }
    require(not cancelled())
    with command_process(
        [ps, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command],
        cwd=root,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    ) as proc:
        buf = bytearray()

        def capture():
            try:
                while block := proc.stdout.read1(4096):
                    buf.extend(block[: max(0, OUTPUT_LIMIT + 1 - len(buf))])
            except (OSError, ValueError):
                pass

        reader = threading.Thread(target=capture, daemon=True)
        reader.start()
        end = time.monotonic() + 120
        while proc.poll() is None:
            if cancelled() or time.monotonic() > end:
                raise Problem("Local command cancelled or timed out.")
            time.sleep(0.05)
        reader.join(timeout=2)
        data = bytes(buf)
        rendered = display(data[:OUTPUT_LIMIT].decode("utf-8", "replace")).encode()
        if reader.is_alive() or len(data) > OUTPUT_LIMIT or len(rendered) > OUTPUT_LIMIT:
            marker = b"\n[Output truncated]"
            rendered = rendered[: OUTPUT_LIMIT - len(marker)] + marker
        output = rendered.decode("utf-8", "ignore")
        return {"exit": proc.returncode, "output": output}


class Project:
    def __init__(self, cwd):
        require(isinstance(cwd, str) and cwd and "\x00" not in cwd, "Choose a local project.")
        path = Path(cwd)
        require(
            path.is_absolute()
            and len(path.parts) >= 2
            and ".." not in path.parts
            and all(name_ok(n) for n in path.parts[1:]),
            "Choose a local project folder.",
        )
        if os.name == "nt":
            require(
                re.fullmatch("[A-Za-z]:", path.drive)
                and ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor)) == 3,
                "Choose a project on a fixed local drive.",
            )
        require(path != Path.home(), "Open a project instead of your home folder.")
        for var in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA", "APPDATA"):
            if os.environ.get(var):
                require(not path.is_relative_to(Path(os.environ[var])), "Choose a project folder.")
        self.root = path
        for p in reversed([path, *path.parents]):
            require(safe(p.lstat()), "Links and junctions cannot be project roots.")
        require(
            path.is_dir() and path.resolve(strict=True) == path,
            "Choose an ordinary local project folder.",
        )
        self.identity = path.stat()
        self.pending = {}
        self.seen = {}

    @contextlib.contextmanager
    def access(self, path, directory=False):
        components = [] if directory and path == "." else parts(path)
        with contextlib.ExitStack() as locks:
            for p in reversed([self.root, *self.root.parents]):
                locks.enter_context(pinned(p))
            require(os.path.samestat(self.identity, self.root.stat()), "Project root changed.")
            here = self.root
            for item in components if directory else components[:-1]:
                here = here / item
                locks.enter_context(pinned(here))
            yield here if directory else here / components[-1]

    def listing(self, path):
        return self.scan(path)[0]

    def scan(self, path):
        with self.access(path, True) as folder:
            found = []
            with os.scandir(folder) as entries:
                for i, item in enumerate(entries):
                    if i >= 10000 or len(found) >= 1500:
                        return sorted(found), True
                    if not name_ok(item.name):
                        continue
                    # Windows DirEntry.stat reports zero links even for normal files.
                    try:
                        info = Path(item.path).lstat()
                    except FileNotFoundError:
                        # Active builds can remove an entry between scandir and lstat.
                        continue
                    if safe(info) and (regular(info) or stat.S_ISDIR(info.st_mode)):
                        found.append(item.name + ("/" if stat.S_ISDIR(info.st_mode) else ""))
            return sorted(found), False

    def skills(self):
        found = []
        with contextlib.suppress(Problem, OSError):
            for entry in self.listing("skills"):
                if len(found) >= 64:
                    break
                if entry.endswith("/") and SKILL.fullmatch(entry[:-1]):
                    with contextlib.suppress(Problem, OSError):
                        if "SKILL.md" in self.listing("skills/" + entry[:-1]):
                            found.append(entry[:-1])
        return found

    def action(self, msg, ask, cli, cancelled, shell):
        op = msg.get("op")
        require(not cancelled() and isinstance(op, str))
        schema = {
            "list": {"path"},
            "read": {"path"},
            "approve": {"path", "content"},
            "write": {"path", "content"},
            "mkdir": {"path"},
            "shell": {"command"},
            "test": set(),
        }
        require(op in schema and set(msg) == {"type", "id", "op"} | schema[op])
        if op in ("shell", "test"):
            cmd = msg.get("command") if op == "shell" else "py -3 -m pytest"
            require(
                (op == "test" or shell)
                and isinstance(cmd, str)
                and cmd.strip()
                and len(cmd.encode()) <= 16384
                and cmd == display(cmd)
                and not any(c in cmd for c in "\r\n\t")
            )
            title = "Run PowerShell as your Windows user (not sandboxed): " + cmd
            require(ask(title, "execute", self.root, None))
            with self.access(".", True):
                return run_command(cli, self.root, cmd, cancelled)
        path = msg["path"]
        if op == "list":
            return self.listing(path)
        parts(path)
        if op == "mkdir":
            require(ask("Create folder " + path, "other", self.root / path, None))
            with self.access(path) as target:
                require(not cancelled())
                target.mkdir()
            return True
        if op == "read":
            with self.access(path) as target:
                value = snapshot(target)
            require(value is not None)
            self.seen[path] = value[1]
            return value[0]
        text = msg["content"]
        require(isinstance(text, str) and "\0" not in text and len(text.encode()) <= LIMIT)
        if op == "approve":
            self.pending.pop(path, None)
            with self.access(path) as target:
                value = snapshot(target)
            old, expected = value if value else (None, None)
            require(self.seen.get(path, expected) == expected and len(self.pending) < 32)
            diff = {"type": "diff", "path": str(target), "oldText": old, "newText": text}
            if not ask(("Create " if old is None else "Edit ") + path, "edit", target, diff):
                return False
            self.pending[path] = expected, hashlib.sha256(text.encode()).digest()
            return True
        approval = self.pending.pop(path, None)
        require(approval and approval[1] == hashlib.sha256(text.encode()).digest())
        with LOCK, self.access(path) as target:
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
                staged = Path(tmp.name)
                tmp.write(text.encode())
            try:
                value = snapshot(target)
                require((value[1] if value else None) == approval[0] and not cancelled())
                require(snapshot(staged)[1] == approval[1])
                if value is None:
                    if os.name == "nt":
                        staged.rename(target)
                    else:
                        os.link(staged, target)
                else:
                    os.replace(staged, target)
                self.seen[path] = approval[1]
            finally:
                staged.unlink(missing_ok=True)
        return True
