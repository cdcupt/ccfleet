"""CC Fleet for Windows. Run with py -3 -I ccfleet.py --help."""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import getpass
import http.client
import json
import os
import re
import secrets
import shlex
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath, PureWindowsPath

VERSION = "0.2.3"
ORIGIN = "https://ccfleet.io"
SLOT = re.compile(r"[a-z0-9][a-z0-9-]{1,63}")
MODEL = re.compile(r"[A-Za-z0-9~][A-Za-z0-9_.~-]{0,63}/[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}")
EXTRAS = {"fleet-gemini", "fleet-gpt"}
LIMIT = 256 * 1024


class Error(Exception):
    """A safe error for the terminal. Never include keys, server bodies or child arguments."""


def check(condition, message):
    if not condition:
        raise Error(message)


def object_pairs(pairs):
    value = dict(pairs)
    check(len(value) == len(pairs), "Duplicate JSON field.")
    return value


def parse(data):
    check(0 < len(data) <= LIMIT, "Invalid response size.")
    obj = json.loads(data.decode("utf-8"), object_pairs_hook=object_pairs)
    check(isinstance(obj, dict), "Expected a JSON object.")
    return obj


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(path, key):
    check(path.startswith(("/api/gateway/status", "/openrouter/v1/models?")),
          "Unknown Fleet endpoint.")
    url = ORIGIN + path
    request = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + key, "Accept": "application/json",
        "Accept-Encoding": "identity",
    })
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with client.open(request, timeout=20) as response:
            check(response.status == 200 and response.geturl() == url,
                  "Unexpected Fleet origin or HTTP status.")
            return parse(response.read(LIMIT + 1))
    except urllib.error.HTTPError as exc:
        raise Error(f"Fleet rejected the request (HTTP {exc.code}). Check the endpoint.") from None
    except (OSError, ValueError, RecursionError):
        raise Error("Cannot verify the Fleet endpoint. No model request started.") from None


def protected(data, *, decrypt=False):
    """Current-user DPAPI. No machine-wide protection, interactive UI or key export."""
    check(os.name == "nt" and 0 < len(data) <= 16384, "Invalid Windows profile.")

    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("address", ctypes.c_void_p)]

    crypt = ctypes.WinDLL("crypt32", winmode=0x800)
    kernel = ctypes.WinDLL("kernel32", winmode=0x800)
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                   ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(Blob)]
    fn.restype = ctypes.c_int
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    buf = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.addressof(buf))
    result = Blob()
    try:
        check(fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)),
              "Windows could not protect or open this profile.")
        return ctypes.string_at(result.address, result.size)
    finally:
        ctypes.memset(source.address, 0, source.size)
        if result.address:
            ctypes.memset(result.address, 0, result.size)
            kernel.LocalFree(result.address)


def state(name):
    base = Path(os.environ.get("LOCALAPPDATA", ""))
    check(base.is_absolute() and base.is_dir(), "Windows LocalAppData is unavailable.")
    directory = base / "CCFleet" / "Windows"
    for path in (base, directory.parent, directory, directory / name):
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        check(not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
              and not stat.S_ISLNK(info.st_mode), "Refusing a linked Fleet profile.")
    return directory / name


def save(name, value):
    target = state(name)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as temp:
        temp.write(value)
        temp.flush()
        os.fsync(temp.fileno())
    try:
        os.replace(temp.name, target)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def saved(name):
    path = state(name)
    try:
        with path.open("rb") as stream:
            value = stream.read(16385)
    except FileNotFoundError:
        return None
    check(len(value) <= 16384, "Oversized Fleet profile.")
    return value


def credential(router, setup, *, interactive=True):
    env = "CCFLEET_OPENROUTER_TOKEN" if router else "CCFLEET_GATEWAY_TOKEN"
    name = "openrouter.dpapi" if router else "gateway.dpapi"
    key = os.environ.get(env)
    if not key and not setup:
        raw = saved(name)
        if raw is not None:
            key = protected(raw, decrypt=True).decode("ascii")
    if not key:
        check(interactive and sys.stdin.isatty() and sys.stderr.isatty(),
              "Run setup in an interactive Windows terminal first.")
        key = getpass.getpass("Fleet " + ("OpenRouter" if router else "gateway")
                              + " connection key (hidden): ").strip()
    prefix = "ccf_or_" if router else "ccf_api_"
    check(re.fullmatch(prefix + r"[A-Za-z0-9_-]{43}", key),
          "Expected the matching Fleet connection key.")
    return name, key


def slot_id(value):
    check(isinstance(value, str) and SLOT.fullmatch(value), "Invalid slot ID.")
    return value


def gateway(key, slot):
    suffix = "?slot=" + slot_id(slot) if slot else ""
    data = fetch("/api/gateway/status" + suffix, key)
    message = "Unexpected gateway response."
    info = data.get("key")
    check(data.get("base_url") in (ORIGIN, ORIGIN + "/") and isinstance(info, dict), message)
    ids = info.get("slot_ids")
    check(isinstance(ids, list) and 1 <= len(ids) <= 100
          and len({slot_id(s) for s in ids}) == len(ids), message)
    check(not slot or slot in ids, "This slot is outside the selected gateway.")
    provider = data.get("provider", info.get("provider", "anthropic"))
    check(provider in ("anthropic", "devin") and info.get("provider", provider) == provider
          and data.get("mode") in ("priority", "sticky") and type(data.get("ready")) is bool,
          message)
    rows = data.get("slots")
    check(isinstance(rows, list) and len(rows) <= len(ids), message)
    slots = {}
    for row in rows:
        check(isinstance(row, dict) and row.get("id") in ids
              and (not slot or row["id"] == slot) and type(row.get("ready")) is bool
              and row["id"] not in slots, message)
        slots[row["id"]] = row["ready"]
    extras = data.get("api_models", [])
    check(isinstance(extras, list) and len(extras) <= 2
          and all(isinstance(x, dict) and x.get("id") in ("fleet-gpt", "fleet-gemini")
                  for x in extras), message)
    return dict(ready=data["ready"], provider=provider, mode=data["mode"], slots=slots,
                api_models=[x["id"] for x in extras])


def catalog(key, model, images):
    query = {"discover": "1"}
    if model:
        check(MODEL.fullmatch(model), "Use an OpenRouter model ID such as vendor/model.")
        query["model"] = model
    if images:
        query["images"] = "1"
    data = fetch("/openrouter/v1/models?" + urllib.parse.urlencode(query), key)
    rows = data.get("data")
    check(isinstance(rows, list) and 1 <= len(rows) <= 75, "Empty or invalid model catalog.")
    models = []
    for row in rows:
        check(isinstance(row, dict) and isinstance(row.get("id"), str)
              and MODEL.fullmatch(row["id"]), "Invalid OpenRouter model.")
        if not images or (isinstance(row.get("input_modalities"), list)
                          and "image" in row["input_modalities"]):
            models.append(row["id"])
    check(models and (not model or model in models), "Model unavailable for this input mode.")
    return dict(ready=True, models=models, covered=data.get("fleet_billing") == "admin_covered")


def claude_binary():
    # Do not let a checkout shadow Claude via the Windows executable search order.
    paths = [Path.home() / ".local/bin/claude.exe"]
    if os.environ.get("APPDATA"):
        package = Path(os.environ["APPDATA"]) / "npm/node_modules/@anthropic-ai/claude-code"
        paths.append(package / "bin/claude.exe")
        node = Path(os.environ.get("ProgramFiles", "")) / "nodejs/node.exe"
        if (node.is_absolute() and node.is_file() and package.is_absolute()
                and (package / "cli.js").is_file() and not any(p.is_file() for p in paths)):
            return [str(node), str(package / "cli.js")]
    for path in paths:
        if path.is_absolute() and path.is_file():
            return [str(path)]
    raise Error("Install native Claude Code for this Windows user first.")


def system_binary(name, *, pair=False):
    if name in ("OpenSSH/ssh.exe", "OpenSSH/ssh-keygen.exe"):
        if Path(__file__).is_file():
            import runpy

            openssh_binary = runpy.run_path(str(Path(__file__).with_name("verify.py")))[
                "openssh_binary"
            ]
        else:
            from fleet_verify import openssh_binary

        try:
            return str(openssh_binary(name.split("/")[1], pair=pair))
        except (AttributeError, OSError):
            raise Error("Check the OpenSSH client in System32 or Program Files.") from None
    root = Path(os.environ.get("SystemRoot", ""))
    path = root / "System32" / name
    check(root.is_absolute() and path.is_file(), f"Windows component unavailable: {name}")
    return str(path)


def connection():
    return http.client.HTTPSConnection("ccfleet.io", timeout=900)


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request, client_address):
        # Never print an exception with transport metadata.
        pass


class Messages(BaseHTTPRequestHandler):
    """Keep the Fleet key in the parent and enforce the selected route for every request."""

    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def do_POST(self):
        self.forward()

    def do_GET(self):
        self.forward()

    def forward(self):
        host = f"127.0.0.1:{self.server.server_port}"
        token = self.server.token
        valid = (secrets.compare_digest(self.headers.get("x-api-key", "").encode(),
                                        token.encode())
                 or secrets.compare_digest(self.headers.get("Authorization", "").encode(),
                                           ("Bearer " + token).encode()))
        if (not valid or self.headers.get_all("Host") != [host] or "Origin" in self.headers
                or "Transfer-Encoding" in self.headers or "Content-Encoding" in self.headers):
            self.send_error(403)
            return
        path, _, query = self.path.partition("?")
        allowed = ("/v1/messages", "/v1/messages/count_tokens")
        if (path not in (allowed if self.command == "POST" else ("/v1/models",))
                or len(query) > 512 or not re.fullmatch(r"[a-zA-Z0-9%_=&.+~-]*", query)):
            self.send_error(404)
            return
        lengths = self.headers.get_all("Content-Length", ["0"])
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,8}", lengths[0]):
            self.send_error(400)
            return
        size = int(lengths[0])
        if size > 32 * 1024 * 1024 or bool(size) != (self.command == "POST"):
            self.send_error(413)
            return
        payload = self.rfile.read(size)
        if len(payload) != size:
            self.send_error(400)
            return
        headers = {"Authorization": "Bearer " + self.server.fleet_key,
                   "Content-Type": "application/json", "Accept-Encoding": "identity"}
        for name in ("Anthropic-Version", "Anthropic-Beta", "Accept", "User-Agent"):
            value = self.headers.get(name, "")
            if value and value.isascii() and value.isprintable() and len(value) <= 4096:
                headers[name] = value
        if self.server.slot:
            headers["X-CCFleet-Slot"] = self.server.slot
        if self.server.images:
            headers["X-CCFleet-Input"] = "images"
        upstream = connection()
        sent = False
        try:
            upstream.request(self.command, self.server.prefix + self.path, payload, headers)
            response = upstream.getresponse()
            encoding = response.getheader("Content-Encoding", "identity")
            if 300 <= response.status < 400 or encoding != "identity":
                self.send_error(502)
                return
            self.send_response(response.status)
            for header in ("Content-Type", "Request-Id", "Retry-After"):
                value = response.getheader(header)
                if value and value.isascii() and value.isprintable():
                    self.send_header(header, value)
            self.send_header("Connection", "close")
            self.end_headers()
            sent = True
            while True:
                data = response.read1(65536)
                if not data:
                    break
                self.wfile.write(data)
        except (OSError, http.client.HTTPException):
            if not sent:
                self.send_error(502)
        finally:
            upstream.close()


@contextlib.contextmanager
def relay(key, slot, router, images):
    with LocalServer(("127.0.0.1", 0), Messages) as server:
        server.fleet_key = key
        server.prefix = "/openrouter" if router else ""
        server.images = images
        server.slot = slot
        server.token = secrets.token_urlsafe(32)
        thread = threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", server.token
        finally:
            server.shutdown()
            thread.join()


def launch(args, key, info, slot):
    with relay(key, slot, "models" in info, args.command == "openrouter-images") as endpoint:
        return native(args, info, *endpoint)


def native(args, info, base, token):
    directory = Path(args.project).expanduser().resolve(strict=True)
    check(directory.is_dir(), "Choose an existing local project folder.")
    check(not os.environ.get("CLAUDE_CODE_CLIENT_DATA_URL"),
          "A managed Claude route is active. Contact your administrator.")
    command = list(claude_binary())
    router = "models" in info
    images = args.command == "openrouter-images"
    model = args.model
    route = {
        "ANTHROPIC_BASE_URL": base, "ANTHROPIC_CUSTOM_HEADERS": "",
        "CLAUDE_CODE_USE_BEDROCK": "0", "CLAUDE_CODE_USE_VERTEX": "0",
        "CLAUDE_CODE_USE_FOUNDRY": "0", "CLAUDE_CODE_USE_GATEWAY": "0",
        "CLAUDE_CODE_USE_ANTHROPIC_AWS": "0", "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD": "0",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_TELEMETRY": "1",
        "DISABLE_ERROR_REPORTING": "1", "DISABLE_AUTOUPDATER": "1",
        "CLAUDE_CODE_OAUTH_TOKEN": "", "ANTHROPIC_API_KEY": "",
    }
    options = {"env": route, "apiKeyHelper": ""}
    if router:
        model = model or info["models"][0]
        for alias in ("OPUS", "SONNET", "HAIKU", "FABLE"):
            route[f"ANTHROPIC_DEFAULT_{alias}_MODEL"] = model
        route["ANTHROPIC_SMALL_FAST_MODEL"] = model
        route["ANTHROPIC_MODEL"] = model
        if not images:
            extensions = ("png", "jpg", "jpeg", "gif", "webp", "bmp", "tiff", "svg", "ico")
            options["permissions"] = {"deny": [
                "Read(//**/*." + pattern + ")" for x in extensions for pattern in (x, x.upper())
            ]}
        models = info["models"]
    else:
        models = ["opus", *info["api_models"]] if info["api_models"] else []
    if models:
        options["modelPicker"] = {"replaceBuiltInOptions": True,
                                  "options": [{"model": m, "label": m} for m in models]}
    # The child gets a disposable relay token, never a Fleet connection key.
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("CCFLEET_", "ANTHROPIC_", "CLAUDE_CODE_OAUTH_"))}
    route["NO_PROXY"] = ",".join(filter(None, (env.get("NO_PROXY"), "127.0.0.1", "localhost")))
    env.update(route)
    if args.bare:
        route.pop("ANTHROPIC_API_KEY")
        env["ANTHROPIC_API_KEY"] = token
        command.append("--bare")
    else:
        env["ANTHROPIC_AUTH_TOKEN"] = token
    offset = len(command)
    if args.resume is not None:
        command.append("--resume" + ("=" + args.resume if args.resume else ""))
    elif args.continue_session:
        command.append("--continue")
    if model or (args.resume is None and not args.continue_session):
        command += ["--model", model or "opus"]
    if args.effort:
        command += ["--effort", args.effort]
    if args.permission_mode:
        command += ["--permission-mode", args.permission_mode]
    if args.fork_session:
        command.append("--fork-session")
    if args.name:
        command.append("--name=" + args.name)
    if args.prompt is not None:
        command.append("--print")
        if args.bare:
            command += ["--no-session-persistence", "--tools", ""]
        if args.output_format:
            command += ["--output-format", args.output_format]
    if router:
        print("Fleet covers this OpenRouter account." if info["covered"]
              else "OpenRouter usage is charged to your Fleet balance at cost + 5%.",
              file=sys.stderr)
    # stdin avoids PowerShell metacharacter interpretation and command-line prompt exposure.
    # Pin the local URL above stored project settings. Neither credential belongs
    # in settings or the argument list.
    with tempfile.TemporaryDirectory(prefix="ccfleet-win-") as tmp:
        settings = Path(tmp) / "options.json"
        settings.write_text(json.dumps(options), encoding="utf-8")
        command[offset:offset] = ["--settings", str(settings)]
        return subprocess.run(command, env=env, cwd=directory, check=False,
                              input=args.prompt.encode("utf-8") if args.prompt is not None
                              else None).returncode


def backend_command(args):
    argv = args.arguments
    if argv[:1] == ["--"]:
        argv = argv[1:]
    check(argv and not any("\0" in a for a in argv), "Supply a Fleet subcommand after --.")
    check(argv[0] not in ("proxy", "live-serve") and not argv[0].startswith("__"),
          "Choose a public client command.")
    check(not any(a.split("=")[0] == "--code" for a in argv),
          "Use the interactive pairing prompt on the selected host.")
    cwd = args.cwd
    if cwd:
        check(PurePosixPath(cwd).is_absolute() and ".." not in PurePosixPath(cwd).parts
              and all(c.isprintable() for c in cwd), "Use an absolute project path on the host.")
    acp = argv[0] == "gemini" and "--acp" in argv
    check(not args.map_local or (acp and cwd), "--map-local requires --cwd and gemini --acp.")
    if args.command == "wsl":
        check(not acp, "Subscription ACP requires a paired Mac. Use host or API acp.")
        command = [system_binary("wsl.exe")]
        if args.distro:
            check(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", args.distro),
                  "Invalid WSL distribution.")
            command += ["--distribution", args.distro]
        if cwd:
            command += ["--cd", cwd]
        return [*command, "--exec", "/bin/sh", "-c",
                'exec "$HOME/.local/bin/ccfleet" "$@"', "ccfleet", *argv]
    check(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,126}", args.host),
          "Use an existing SSH host alias.")
    ssh = system_binary("OpenSSH/ssh.exe")
    tty = sys.stdin.isatty() and sys.stdout.isatty() and not acp and argv[0] != "mcp"
    remote = ("cd " + shlex.quote(cwd) + " && " if cwd else "")
    remote += 'exec "$HOME/.local/bin/ccfleet" ' + shlex.join(argv)
    return [ssh, "-t" if tty else "-T", "-o", "BatchMode=yes", "-o",
            "StrictHostKeyChecking=yes", "-o", "UpdateHostKeys=no", "-o", "ForwardAgent=no",
            "-o", "ForwardX11=no", "-o", "ClearAllForwardings=yes", "-o",
            "PermitLocalCommand=no", args.host, remote]


def map_request(line, local, remote):
    check(len(line) <= 8 * 1024 * 1024 and line.endswith(b"\n"), "Invalid ACP input size.")
    msg = json.loads(line.decode("utf-8"), object_pairs_hook=object_pairs)
    check(isinstance(msg, dict) and msg.get("jsonrpc") == "2.0", "Invalid ACP input.")
    if msg.get("method") == "session/new":
        params = msg.get("params")
        check(isinstance(params, dict) and isinstance(params.get("cwd"), str)
              and PureWindowsPath(params["cwd"]) == PureWindowsPath(local),
              "T3 project differs from --map-local. Remote session refused.")
        params["cwd"] = remote
        return json.dumps(msg, allow_nan=False).encode("utf-8") + b"\n"
    return line


def backend(args):
    command = backend_command(args)
    if not args.map_local:
        return subprocess.call(command)
    local = args.map_local
    check(PureWindowsPath(local).is_absolute() and Path(local).is_dir(),
          "Select an absolute, existing Windows folder for the workspace mapping.")
    print("Gemini works on the selected host project. No local file sync.", file=sys.stderr)
    # stdout stays attached to the ACP consumer for server updates and permission requests.
    with subprocess.Popen(command, stdin=subprocess.PIPE) as proc:
        errors = []

        def forward():
            try:
                pending = bytearray()
                while True:
                    chunk = os.read(sys.stdin.fileno(), 65536)
                    if not chunk:
                        check(not pending, "Incomplete ACP input.")
                        break
                    pending.extend(chunk)
                    while b"\n" in pending:
                        line, _, pending = pending.partition(b"\n")
                        proc.stdin.write(map_request(line + b"\n", local, args.cwd))
                        proc.stdin.flush()
                    check(len(pending) <= 8 * 1024 * 1024, "Oversized ACP input.")
            except BrokenPipeError:
                pass
            except (OSError, ValueError, RecursionError, Error):
                errors.append(True)
                proc.terminate()
            finally:
                proc.stdin.close()

        reader = threading.Thread(target=forward, daemon=True)
        reader.start()
        result = proc.wait()
        check(not errors, "Rejected malformed ACP data or a mismatched project root.")
        return result


def doctor(online):
    result = {"version": VERSION, "python": sys.version.split()[0]}
    try:
        result["claude"] = bool(claude_binary())
    except Error:
        result["claude"] = False
    for name, filename in [("ssh", "OpenSSH/ssh.exe"), ("wsl", "wsl.exe")]:
        try:
            exe = system_binary(filename, pair=name == "ssh")
            result[name] = True
            if name == "wsl":
                p = subprocess.run([exe, "--list", "--quiet"], timeout=10, capture_output=True)
                result["wsl_distribution"] = (
                    p.returncode == 0 and bool(p.stdout.decode("utf-16-le", "replace").strip()))
        except (Error, OSError, subprocess.TimeoutExpired):
            result[name] = False
    if online:
        with contextlib.closing(http.client.HTTPSConnection("ccfleet.io", timeout=15)) as conn:
            conn.request("GET", "/healthz")
            result["public_http"] = conn.getresponse().status
    print(json.dumps(result))
    return 0 if result.get("public_http", 200) == 200 else 1


def parser():
    cli = argparse.ArgumentParser(
        prog="ccfleet", allow_abbrev=False,
        description="CC Fleet for Windows. Pair Gemini for local projects or use a Fleet gateway.")
    cli.add_argument("-v", "--version", action="version", version="CC Fleet Windows " + VERSION)
    sub = cli.add_subparsers(dest="command", required=True)
    pair = sub.add_parser("pair", help="Pair this Windows user with Fleet Gemini")
    pair.add_argument("provider", choices=["gemini"])
    pair.add_argument("--replace", action="store_true")
    gemini = sub.add_parser("gemini", help="Use Gemini on a local Windows project")
    modes = gemini.add_mutually_exclusive_group()
    modes.add_argument("--acp", action="store_true", help="Start a T3 ACP provider on stdio")
    modes.add_argument("--editor", action="store_true", help="Use the local interactive editor")
    for name in ("wsl", "host"):
        p = sub.add_parser(name, help="Run the installed Linux client in WSL" if name == "wsl"
                           else "Run a paired client on a trusted SSH host")
        if name == "wsl":
            p.add_argument("--distro", help="Existing WSL distribution")
        else:
            p.add_argument("host", help="Existing SSH alias with a verified host key")
        p.add_argument("--cwd", help="Absolute POSIX directory on that machine")
        p.add_argument("--map-local", help="Map one Windows ACP project to --cwd. No file sync.")
        p.add_argument("arguments", nargs="+", help="Pass -- before the Fleet command and flags")
    acp = sub.add_parser("acp", help="Text-only ACP for a billed Fleet API model")
    acp.add_argument("--model", required=True, choices=sorted(EXTRAS))
    acp.add_argument("--slot")
    doctor_cmd = sub.add_parser("doctor", aliases=["diagnose"],
                                help="Check installed tools without pairing")
    doctor_cmd.add_argument("--online", action="store_true", help="Also check public HTTPS health")
    sub.add_parser("version", help="Show the Windows launcher version")
    sub.add_parser("slots", help="Print the official slots page")
    setup = sub.add_parser("setup", help="Check a gateway connection and save with user DPAPI")
    setup.add_argument("--openrouter", action="store_true")
    use = sub.add_parser("use", help="Choose the default native gateway slot or pool")
    use.add_argument("slot", help="Slot ID or pool")
    p = sub.add_parser("gateway", help="Check HTTPS gateway readiness")
    p.add_argument("action", choices=["status", "setup"])
    p.add_argument("--slot")
    p.add_argument("--json", action="store_true", help="JSON is the default")
    status = sub.add_parser("status", aliases=["list"], help="List gateway slots and readiness")
    status.add_argument("--slot")
    status.add_argument("--json", action="store_true", help="JSON is the default")
    status.add_argument("--remote", action="store_true", help="Gateway status is always remote")
    for name, help_text in (
        ("claude", "Launch native Claude Code in this project"),
        ("start", "Start a native Claude Code conversation"),
        ("sessions", "Open Claude Code's native resume picker"),
        ("openrouter", "Use a Fleet OpenRouter model with text input"),
        ("openrouter-images", "Use a Fleet OpenRouter model with image input"),
    ):
        p = sub.add_parser(name, help=help_text, allow_abbrev=False)
        p.add_argument("--project", default=".")
        p.add_argument("--check", action="store_true", help="Check readiness without inference")
        p.add_argument("--model")
        p.add_argument("--effort", choices=("low", "medium", "high", "xhigh", "max"))
        p.add_argument("--permission-mode", choices=("default", "plan", "acceptEdits", "dontAsk"))
        p.add_argument("--bare", action="store_true",
                       help="Print a one-shot reply without tools, hooks or saved history")
        p.add_argument("--name")
        p.add_argument("--fork-session", action="store_true")
        if not name.startswith("openrouter"):
            p.add_argument("--slot")
        pick = p.add_mutually_exclusive_group()
        pick.add_argument("--continue", "-c", dest="continue_session", action="store_true")
        pick.add_argument("--resume", "-r", nargs="?", const="")
        p.add_argument("-p", "--print", dest="prompt")
        p.add_argument("--output-format", choices=("text", "json"))
    return cli


def run(argv):
    check(not any(re.search(r"(?:agy1-|ccf_(?:pair|enroll|dev)_)", arg, re.I) for arg in argv),
          "Keep codes out of command arguments. Use ccfleet pair gemini in PowerShell.")
    if argv[:1] == ["gemini"] and "--full-access" in argv:
        raise Error("Windows asks before each edit or command. Use /access in a project.")
    if len(argv) == 2 and argv[0] == "_gemini_proxy":
        args = argparse.Namespace(command=argv[0], device=argv[1])
    else:
        args = parser().parse_args(argv)
    action = args.command
    if action in ("pair", "gemini", "_gemini_proxy"):
        import gemini
        return gemini.run(sys.modules[__name__], args)
    if action == "version":
        print("CC Fleet Windows " + VERSION)
        return 0
    if action in ("doctor", "diagnose"):
        return doctor(args.online)
    if action == "slots":
        print(ORIGIN + "/account")
        return 0
    if action in ("wsl", "host"):
        return backend(args)
    if action == "gateway":
        action = args.action
    setup = action == "setup"
    router = action.startswith("openrouter") or getattr(args, "openrouter", False)
    slot = ""
    if not router and not setup:
        value = getattr(args, "slot", None)
        if value is None:
            value = (saved("slot") or b"pool").decode("ascii")
        if value != "pool":
            slot = slot_id(value)
    name, key = credential(router, setup, interactive=action != "acp")
    if router:
        info = catalog(key, getattr(args, "model", ""), action == "openrouter-images")
    else:
        info = gateway(key, slot)
    if not router and getattr(args, "model", None) in EXTRAS:
        check(args.model in info["api_models"],
              "The selected gateway does not offer this API model.")
    if action == "acp":
        check(info["ready"],
              "API model unavailable. Check the explicit Fleet API model grant.")
        from fleet_acp import Adapter

        return Adapter(args.model, key, slot, connection, sys.stdout.buffer, VERSION).serve(
            sys.stdin.buffer)
    if setup:
        save(name, protected(key.encode("ascii")))
        if not router:
            save("slot", b"pool")
        print("Saved the verified Fleet connection for this Windows user.")
    if action == "use":
        check(not slot or slot in info["slots"], "Slot unavailable for this connection.")
        save("slot", (slot or "pool").encode("ascii"))
    if action in ("status", "list", "use", "setup") or args.check:
        print(json.dumps(info))
        return 0 if info["ready"] or action in ("list", "setup", "use") else 1
    check(info["ready"], "No selected gateway route is ready. No model request started.")
    if action == "sessions":
        args.resume = args.resume or ""
        check(not args.continue_session and args.prompt is None, "Use sessions interactively.")
    check(not args.bare or (args.prompt is not None and args.resume is None
                            and not args.continue_session and not args.fork_session),
          "Use --bare with --print and a new conversation.")
    if args.model:
        check(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/~+\[\]-]{0,154}", args.model),
              "Invalid model name.")
    return launch(args, key, info, slot)


def main():
    try:
        check(sys.version_info >= (3, 9), "Use Python 3.9 or newer.")
        return run(sys.argv[1:])
    except Error as exc:
        print(f"CC Fleet: {exc}", file=sys.stderr)
    except (OSError, ValueError, RecursionError, EOFError, subprocess.SubprocessError,
            http.client.HTTPException):
        print("CC Fleet could not read its profile, validate data or launch a tool.",
              file=sys.stderr)
    except KeyboardInterrupt:
        return 130
    return 1


if __name__ == "__main__":
    sys.exit(main())
