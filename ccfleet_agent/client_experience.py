"""Local CC Fleet UX helpers; no provider credentials, history parsing or file uploads.

The executable supplies its existing transport and launch functions as callbacks.
Diagnostic callbacks must be bounded and read-only. Launch callbacks retain the
executable's own consent, pairing, routing and legacy-cleanup protections.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import io
import json
import math
import os
import platform
import re
import secrets
import select
import shutil
import signal
import stat
import statistics
import subprocess
import sys
import tarfile
import tempfile
import time
from collections import Counter, deque
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

MODES = ("acceptEdits", "auto", "bypassPermissions", "manual", "dontAsk", "plan")
EFFORTS = ("low", "medium", "high", "xhigh", "max", "ultracode")
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
VERSION = re.compile(r"\d{1,4}\.\d{1,4}\.\d{1,6}")
MAX_PREFERENCES_BYTES = 128 * 1024
MAX_PROJECTS = 512
COMPATIBILITY_STATES = frozenset({"pending", "passed", "failed", "blocked"})
COMPATIBILITY_CHECKS = frozenset({"native_version", "auth_interface", "usage_parser",
                                 "relay_protocol", "tls_policy"})
COMPATIBILITY_REASONS = frozenset({
    "native_unavailable", "native_version_unknown", "native_version_changed", "native_timeout",
    "native_interface_changed", "native_auth_source", "native_extensions", "usage_pending",
    "usage_unavailable",
    "relay_unavailable",
    "relay_protocol_mismatch", "relay_tls_policy", "account_unbound", "account_transition",
    "sign_in_pending", "credential_unavailable", "probe_busy", "check_interrupted",
})
COMPATIBILITY_VERSION = re.compile(r"[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}\Z")


def _compatibility_report(value: Any, now: Optional[float] = None) -> dict[str, Any]:
    """Copy only public check facts; never import the node-only validator or private digests."""
    if not isinstance(value, Mapping):
        return {}
    state = value.get("state")
    if not isinstance(state, str) or state not in COMPATIBILITY_STATES:
        return {}
    current = time.time() if now is None else now
    out: dict[str, Any] = {"state": state}
    for field in ("checked_at", "next_check_at", "last_success_at", "usage_observed_at"):
        at = value.get(field)
        if (type(at) in (int, float) and 0 < at < 1e11 and math.isfinite(at)):
            if field != "next_check_at" and at > current + 60:
                return {}
            out[field] = float(at)
    if "checked_at" not in out:
        return {}
    version = value.get("native_version")
    if isinstance(version, str) and COMPATIBILITY_VERSION.fullmatch(version):
        out["native_version"] = version
    reason = value.get("reason")
    if isinstance(reason, str) and reason in COMPATIBILITY_REASONS:
        out["reason"] = reason
    checks = value.get("checks")
    if isinstance(checks, Mapping):
        out["checks"] = {key: checks[key] for key in sorted(COMPATIBILITY_CHECKS)
                         if isinstance(checks.get(key), bool)}
    if state == "passed" and ("native_version" not in out or "usage_observed_at" not in out
                              or any(out.get("checks", {}).get(key) is not True
                                     for key in COMPATIBILITY_CHECKS)):
        return {}
    return out


def _compatibility_check_code(value: Mapping[str, Any]) -> str:
    if not value:
        return "compatibility_unverified"
    if value["state"] != "passed" and value.get("reason") in {
            "native_auth_source", "native_extensions"}:
        return "compatibility_operator_review"
    return "compatibility_" + value["state"]


class ExperienceError(ValueError):
    """A safe, actionable local UX error; messages contain no private values."""


def _project_key(project: Path) -> str:
    try:
        resolved = Path(project).expanduser().resolve(strict=True)
        if not resolved.is_dir():
            raise OSError("not a directory")
        return hashlib.sha256(os.fsencode(resolved)).hexdigest()
    except (OSError, ValueError, RuntimeError) as exc:
        raise ExperienceError("project directory is unavailable") from exc


def _values(values: Any, *, changes: bool = False) -> dict[str, Any]:
    if not isinstance(values, dict) or set(values) - {"model", "effort", "mode"}:
        raise ExperienceError("preferences contain unsupported fields")
    for key, value in values.items():
        if changes and value is None:
            continue
        if not isinstance(value, str) or not (
            (key == "model" and MODEL.fullmatch(value))
            or (key == "effort" and value in EFFORTS)
            or (key == "mode" and value in MODES)
        ):
            raise ExperienceError("invalid model, effort or permission preference")
    return dict(values)


def _private_file(fd: int) -> None:
    info = os.fstat(fd)
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
        or info.st_nlink != 1
    ):
        raise ExperienceError("preferences must be private files owned by this user")


class Preferences:
    """Separate private preferences indexed by a hash of the canonical directory.

    No project path, conversation, file content or account/device data is saved.
    Reads do not create files. Writes are locked, atomic and restricted to the
    owning user. Explicit native arguments should override these defaults; do
    not apply saved defaults when resuming a native conversation.
    """

    def __init__(self, directory: Path):
        self.directory = Path(directory).expanduser()
        if not self.directory.is_absolute():
            raise ExperienceError("preferences directory must be absolute")

    def _directory(self, *, create: bool = False) -> Optional[int]:
        try:
            if create:
                self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise ExperienceError("private preferences directory is unavailable") from exc
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            os.close(fd)
            raise ExperienceError("preferences directory must be private and user-owned")
        return fd

    @staticmethod
    def _load(directory: int) -> dict[str, Any]:
        try:
            fd = os.open(
                "preferences.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
            )
        except FileNotFoundError:
            return {"version": 1, "projects": {}}
        try:
            _private_file(fd)
            with os.fdopen(fd, "rb", closefd=False) as stream:
                raw = stream.read(MAX_PREFERENCES_BYTES + 1)
            if len(raw) > MAX_PREFERENCES_BYTES:
                raise ExperienceError("preferences exceed the local storage limit")
            data = json.loads(raw)
            if (
                not isinstance(data, dict)
                or set(data) != {"version", "projects"}
                or type(data["version"]) is not int
                or data["version"] != 1
                or not isinstance(data["projects"], dict)
                or len(data["projects"]) > MAX_PROJECTS
            ):
                raise ExperienceError("preferences have an unsupported format")
            for key, values in data["projects"].items():
                if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key):
                    raise ExperienceError("preferences have an invalid project identifier")
                _values(values)
            return data
        finally:
            os.close(fd)

    def get(self, project: Path) -> dict[str, str]:
        key = _project_key(project)
        directory = self._directory()
        if directory is None:
            return {}
        try:
            return dict(self._load(directory)["projects"].get(key, {}))
        except (OSError, ValueError, RecursionError) as exc:
            if isinstance(exc, ExperienceError):
                raise
            raise ExperienceError("preferences could not be read safely") from exc
        finally:
            os.close(directory)

    def _write(self, project: Path, changes: Optional[dict[str, Any]]) -> dict[str, str]:
        key = _project_key(project)
        checked = _values(changes, changes=True) if changes is not None else None
        directory = self._directory(create=True)
        if directory is None:
            raise ExperienceError("private preferences directory is unavailable")
        lock = None
        temporary = ".preferences-" + secrets.token_hex(16)
        try:
            try:
                lock = os.open("preferences.lock", os.O_RDWR | os.O_CREAT | os.O_EXCL
                               | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=directory)
            except FileExistsError:
                lock = os.open("preferences.lock", os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK,
                               dir_fd=directory)
            _private_file(lock)
            # A crashed writer releases this lock automatically. A short bounded
            # wait prevents an unrelated stale process from hanging the launcher.
            deadline = time.monotonic() + 3
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError as exc:
                    if time.monotonic() >= deadline:
                        raise ExperienceError(
                            "preferences are busy; retry after the other change"
                        ) from exc
                    time.sleep(0.025)
            data = self._load(directory)
            result = dict(data["projects"].get(key, {}))
            if checked is None:
                result = {}
            else:
                for name, value in checked.items():
                    if value is None:
                        result.pop(name, None)
                    else:
                        result[name] = value
            if result:
                data["projects"][key] = result
            else:
                data["projects"].pop(key, None)
            if len(data["projects"]) > MAX_PROJECTS:
                raise ExperienceError("too many saved projects; clear an unused preference")
            raw = (json.dumps(data, sort_keys=True) + "\n").encode()
            if len(raw) > MAX_PREFERENCES_BYTES:
                raise ExperienceError("preferences exceed the local storage limit")
            fd = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=directory,
            )
            with os.fdopen(fd, "wb") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, "preferences.json", src_dir_fd=directory, dst_dir_fd=directory)
            os.fsync(directory)
            return result
        except (OSError, ValueError, RecursionError) as exc:
            if isinstance(exc, ExperienceError):
                raise
            raise ExperienceError("preferences could not be saved safely") from exc
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temporary, dir_fd=directory)
            if lock is not None:
                os.close(lock)
            os.close(directory)

    def set(self, project: Path, values: dict[str, Any]) -> dict[str, str]:
        return self._write(project, values)

    def clear(self, project: Path) -> None:
        self._write(project, None)


# All diagnostic strings are fixed. Neither exception text nor callback output
# is copied into a report. Even a saved device name may contain personal data.
CHECKS = {
    "gateway_ready": ("gateway", "pass", "Your selected HTTPS gateway route is ready.",
                      "No model request was made."),
    "gateway_unavailable": ("gateway", "fail", "Your HTTPS gateway route is unavailable.",
                            "Check API endpoints and slot readiness on Your slots; keep the key."),
    "ssh_ready": ("ssh", "pass", "OpenSSH is available.", "No action needed."),
    "ssh_missing": ("ssh", "fail", "OpenSSH is missing.", "Install OpenSSH, then rerun setup."),
    "claude_ready": ("claude", "pass", "Original local Claude is available.", "No action needed."),
    "claude_missing": (
        "claude",
        "fail",
        "Original local Claude is unavailable.",
        "Rerun the setup installer.",
    ),
    "version_ready": ("version", "pass", "Native Claude version was read.", "No action needed."),
    "version_timeout": (
        "version",
        "warn",
        "Native version check timed out.",
        "Check the local Claude installation; no model request was made.",
    ),
    "version_unavailable": (
        "version",
        "warn",
        "Native version could not be verified.",
        "Check the local Claude installation; no model request was made.",
    ),
    "pairing_ready": (
        "pairing",
        "pass",
        "A saved device pairing was selected.",
        "No action needed.",
    ),
    "pairing_missing": (
        "pairing",
        "fail",
        "No matching paired device is available.",
        "Run setup or select an already paired slot.",
    ),
    "pairing_invalid": (
        "pairing",
        "fail",
        "Saved pairing could not be read safely.",
        "Keep the configuration; check Connected devices before pairing again.",
    ),
    "key_ready": (
        "key",
        "pass",
        "The private SSH key is present and protected.",
        "No action needed.",
    ),
    "key_invalid": (
        "key",
        "fail",
        "The saved private SSH key is missing or unsafe.",
        "Keep the configuration; check Connected devices before pairing again.",
    ),
    "pin_ready": (
        "pin",
        "pass",
        "The saved host-pin file is present and protected.",
        "The relay check verifies the pinned SSH connection.",
    ),
    "pin_invalid": (
        "pin",
        "fail",
        "The saved SSH host-pin file is missing or unsafe.",
        "Do not disable host checking; contact your operator.",
    ),
    "settings_ready": (
        "settings",
        "pass",
        "No managed routing conflict was detected.",
        "No action needed.",
    ),
    "settings_conflict": (
        "settings",
        "fail",
        "Managed settings conflict with the selected-slot route.",
        "Ask the settings administrator to resolve the routing policy.",
    ),
    "settings_unchecked": (
        "settings",
        "warn",
        "Managed routing checks are unavailable.",
        "Update CC Fleet before relying on this check.",
    ),
    "device_ready": (
        "device",
        "pass",
        "The server recognizes this device and assignment.",
        "No action needed.",
    ),
    "device_revoked": (
        "device",
        "fail",
        "The server did not authorize this device.",
        "Check Connected devices on your slot page; pair again only if revoked.",
    ),
    "device_forbidden": (
        "device",
        "fail",
        "The server denied this device's assignment.",
        "Check your slot page or contact your operator.",
    ),
    "device_connection": (
        "device",
        "fail",
        "The server device check could not connect.",
        "Check network access to CC Fleet, then retry; keep the saved pairing.",
    ),
    "device_invalid": (
        "device",
        "fail",
        "The server returned an unsupported device report.",
        "Update CC Fleet or contact your operator.",
    ),
    "device_unchecked": (
        "device",
        "warn",
        "A separate server device check is unavailable.",
        "The relay check still tests the selected device's connection.",
    ),
    "slot_report_ready": (
        "slot",
        "pass",
        "The server reports a held, ready slot.",
        "The direct relay check verifies current reachability.",
    ),
    "slot_report_pending": (
        "slot",
        "warn",
        "The server reports pending slot maintenance or sign-in.",
        "Check the slot page; the direct relay check is the current readiness test.",
    ),
    "slot_report_degraded": (
        "slot",
        "warn",
        "The server reports degraded slot health.",
        "Check the slot page or contact your operator; keep the saved pairing.",
    ),
    "compatibility_passed": (
        "compatibility", "pass",
        "The server reports compatibility checks passed; provider acceptance is unverified.",
        "These checks do not prove provider acceptance.",
    ),
    "compatibility_pending": (
        "compatibility", "warn", "Update compatibility validation is pending.",
        "Check the slot page for maintenance progress; reported model readiness is separate.",
    ),
    "compatibility_failed": (
        "compatibility", "warn",
        "Update compatibility validation failed; operator review is needed.",
        "Contact your operator to review the updated client or relay. Keep the saved pairing.",
    ),
    "compatibility_blocked": (
        "compatibility", "warn", "Update compatibility validation is waiting for prerequisites.",
        "Check the slot page for account maintenance or sign-in instructions.",
    ),
    "compatibility_operator_review": (
        "compatibility", "warn", "Hosted native configuration needs operator review.",
        "Contact your operator to review the hosted native settings. Keep the saved pairing.",
    ),
    "compatibility_unverified": (
        "compatibility", "warn", "Update compatibility status could not be verified.",
        "Check the slot page or contact your operator before assuming validation passed.",
    ),
    "relay_ready": (
        "relay",
        "pass",
        "The assigned slot's inference relay is ready.",
        "No model request was made.",
    ),
    "relay_renewal": (
        "relay",
        "fail",
        "The assigned slot needs Claude sign-in renewal.",
        "Open your slot page; use Sign in again if automatic renewal does not recover.",
    ),
    "relay_disabled": (
        "relay",
        "fail",
        "Inference is not enabled for this slot.",
        "Ask your operator to check the slot's inference policy.",
    ),
    "relay_transition": (
        "relay",
        "fail",
        "The slot's account transition is pending.",
        "Wait for the slot page to confirm completion, then retry.",
    ),
    "relay_connection": (
        "relay",
        "fail",
        "The pinned slot connection could not be completed.",
        "Check network access and Connected devices; do not remove the host pin.",
    ),
    "relay_unchecked": (
        "relay",
        "warn",
        "Relay readiness was not checked.",
        "Repair the preceding pairing or key problem, then rerun doctor.",
    ),
}
PRIVACY = (
    "This check does not scan project files, read conversation history or make a model request.",
    "Supported model requests use the assigned slot; selected identity headers "
    "and structured metadata are removed.",
    "Native prompts and tool results can still contain paths, OS details and private content.",
    "Hooks, plugins, MCP servers and tools may connect directly from this computer.",
    "BWH sees connection metadata, not the inner SSH stream; "
    "the slot administrator can inspect relayed content.",
    "A readiness check is not proof of an actual inference route or zero metadata disclosure.",
)

GATEWAY_PRIVACY = (
    "This check does not scan project files, read conversation history or make a model request.",
    "Model requests use HTTPS directly; no local HTTP listener or laptop SSH carries them.",
    "Our gateway can read model requests; Claude credentials remain on their selected slots.",
    "Native prompts and tool results can still contain paths, OS details and private content.",
    "Hooks, plugins, MCP servers and tools may connect directly from this computer.",
    "A readiness check is not proof of an actual inference route or zero metadata disclosure.",
)


def _gateway_facts(value: Any) -> dict[str, Any]:
    if (not isinstance(value, Mapping) or value.get("transport") != "gateway"
            or type(value.get("ready")) is not bool
            or not isinstance(value.get("routing"), str)
            or value["routing"] not in {"sticky", "priority"}
            or type(value.get("selected_count")) is not int
            or type(value.get("eligible_count")) is not int
            or not 1 <= value["selected_count"] <= 100
            or not 0 <= value["eligible_count"] <= value["selected_count"]):
        return {}
    return {field: value[field] for field in (
        "transport", "ready", "routing", "selected_count", "eligible_count")}


def _check(code: str, version: str = "") -> dict[str, str]:
    identifier, state, message, advice = CHECKS[code]
    item = {"id": identifier, "state": state, "code": code, "message": message, "advice": advice}
    if code == "version_ready" and VERSION.fullmatch(version):
        item["version"] = version
    return item


def _maintenance_env() -> dict[str, str]:
    # Run vendor maintenance outside the checkout and without Fleet/model credentials.
    paths = [p for p in os.environ.get("PATH", os.defpath).split(os.pathsep)
             if os.path.isabs(p)]
    return {"PATH": os.pathsep.join(paths), "HOME": str(Path.home()), "TERM": "dumb",
            "LANG": "C", **{k: os.environ[k] for k in ("DISABLE_UPDATES",) if k in os.environ}}


def _vendor_download(url: str, target: Path, limit: int, env: dict[str, str],
                     *, timeout: int = 25) -> None:
    curl = shutil.which("curl", path=os.defpath)
    if curl is None:
        raise ExperienceError("curl is required to check the agent release")
    subprocess.run([curl, "--disable", "--proto", "=https", "--proto-redir", "=https",
                    "--tlsv1.2", "--fail", "--silent", "--show-error", "--location",
                    "--connect-timeout", "8", "--max-time", str(timeout),
                    "--max-filesize", str(limit),
                    "--output", str(target), url], env=env, cwd=target.parent,
                   stdin=subprocess.DEVNULL, check=True, timeout=timeout + 5)
    if not 0 < target.stat().st_size <= limit:
        raise ExperienceError("the vendor returned an invalid release file")


def _latest_agent(agent: str, stage: Path, env: dict[str, str]) -> str:
    if agent != "claude":
        raise ExperienceError("Antigravity release checks require the paired CCFleet slot")
    path = stage / "release"
    _vendor_download("https://downloads.claude.ai/claude-code-releases/latest", path, 16384, env)
    version = path.read_text().strip()
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise ExperienceError("the vendor returned an invalid agent release version")
    return version


def _verify_google_binary(path: Path) -> None:
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", "-R",
                    ('=identifier "cli" and anchor apple generic and '
                     'certificate leaf[subject.OU] = "EQHXZ8M8AV"'),
                    path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, check=True, timeout=30)


def slot_artifact(command, request, dest, limit, timeout):
    """Receive a bounded artifact from the paired slot."""
    message = json.dumps({"v": 1, **request}, separators=(",", ":")).encode() + b"\n"
    start = time.monotonic()
    while True:
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, start_new_session=True, bufsize=0)
        try:
            try:
                proc.stdin.write(message)
            except BrokenPipeError:
                pass
            proc.stdin.close()
            deadline = time.monotonic() + timeout
            size = 0
            with dest.open("wb") as output:
                while True:
                    left = deadline - time.monotonic()
                    if left <= 0 or not select.select([proc.stdout], [], [], left)[0]:
                        raise ExperienceError("timed out waiting for the paired slot release")
                    data = os.read(proc.stdout.fileno(), min(256 * 1024, limit + 1 - size))
                    if not data:
                        break
                    size += len(data)
                    if size > limit:
                        raise ExperienceError("the slot returned an oversized artifact")
                    output.write(data)
            status = proc.wait(timeout=max(.1, deadline-time.monotonic()))
            if status == 0 and size:
                return
            if status != 255 or size or time.monotonic()-start >= 100:
                raise ExperienceError("the private slot could not supply the requested release; "
                                      "check its workspace service and internet connection")
        finally:
            if proc.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            proc.stdout.close()
            if not proc.stdin.closed:
                proc.stdin.close()
        # A newly paired key is installed by the next private-owner heartbeat.
        time.sleep(2)


def _google_version(binary: Path, stage: Path) -> tuple:
    # Even a version probe must not use the laptop login, updater, or external network.
    _verify_google_binary(binary)
    exe = binary.resolve(strict=True)
    profile = ('(version 1)(allow default)(deny network*)(deny file-write*)'
               '(deny file-read* (subpath (param "USERHOME")))'
               '(allow file-read* (literal (param "EXE")) (subpath (param "STAGE")))'
               '(allow file-write* (subpath (param "STAGE")) (literal "/dev/null"))'
               '(deny mach-lookup (global-name "com.apple.securityd") '
               '(global-name "com.apple.secd"))')
    command = ["/usr/bin/sandbox-exec", "-D", "USERHOME="+str(Path.home().resolve()), "-D",
               "EXE="+str(exe), "-D", "STAGE="+str(stage.resolve()), "-p", profile, str(exe),
               "--version"]
    result = subprocess.run(command, cwd=stage, stdin=subprocess.DEVNULL, capture_output=True,
                            check=True, timeout=15, env={"PATH": os.defpath, "HOME": str(stage),
                            "TMPDIR": str(stage), "AGY_CLI_DISABLE_AUTO_UPDATE": "true",
                            "LANG": "C", "TERM": "dumb"})
    version = re.fullmatch(rb"([0-9]+)\.([0-9]+)\.([0-9]+)", result.stdout.strip())
    if not version:
        raise ExperienceError("the signed Google CLI did not report a release version")
    return tuple(int(x) for x in version.groups())


def _install_google(archive, digest, target, version, stage, replaced):
    checksum = hashlib.sha512()
    with archive.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    if checksum.hexdigest() != digest:
        raise ExperienceError("Google CLI archive checksum mismatch")
    target.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as binary:
        staged = Path(binary.name)
    try:
        with tarfile.open(archive, "r:gz") as package:
            member = package.next()
            if (member is None or member.name not in ("antigravity", "./antigravity")
                    or not member.isfile() or not 0 < member.size < 1024**3):
                raise ExperienceError("Google CLI archive lacks the expected executable")
            with package.extractfile(member) as src, staged.open("wb") as dest:
                shutil.copyfileobj(src, dest, 1024 * 1024)
                dest.flush()
                os.fsync(dest.fileno())
            if package.next() is not None:
                raise ExperienceError("Google CLI archive contains unexpected additional files")
        os.chmod(staged, 0o755)
        if _google_version(staged, stage) != version:
            raise ExperienceError("the signed Google binary does not match the slot release")
        if replaced is None:
            os.link(staged, target)
        else:
            current = target.lstat()
            if (not os.path.samestat(replaced, current)
                    or replaced.st_ctime_ns != current.st_ctime_ns):
                raise ExperienceError("the existing CLI changed before installation")
            os.replace(staged, target)
    finally:
        staged.unlink(missing_ok=True)


def _google_manifest(command, stage):
    arch = {"arm64": "arm64", "x86_64": "amd64"}.get(platform.machine())
    if sys.platform != "darwin" or arch is None or not command:
        raise ExperienceError("Antigravity needs a paired private Mac and a supported local Mac")
    path = stage / "release.json"
    slot_artifact(command, {"op": "manifest", "arch": arch}, path, 16384, 40)
    manifest = json.loads(path.read_bytes())
    if (not isinstance(manifest, dict) or set(manifest) != {"arch", "version", "sha512"}
            or manifest["arch"] != arch or not isinstance(manifest["version"], str)
            or not VERSION.fullmatch(manifest["version"]) or not isinstance(manifest["sha512"], str)
            or not re.fullmatch(r"[0-9a-f]{128}", manifest["sha512"])):
        raise ExperienceError("the slot supplied invalid release metadata")
    return manifest


def _install_slot_google(state, installed, command, stage, manifest, occupied=False):
    version = tuple(map(int, manifest["version"].split(".")))
    arch = manifest["arch"]
    managed = state / "runtime" / "agy"
    default = Path.home() / ".local/bin/agy"
    # An existing default may have failed verification or belong to another tool.
    # Replace it only when it was the verified binary the user chose to update.
    if installed:
        use_default = Path(installed) == default and not default.is_symlink()
    else:
        use_default = not occupied and not os.path.lexists(default)
    target = default if use_default else managed
    replaced = target.lstat() if target.exists() else None
    if replaced and (not stat.S_ISREG(replaced.st_mode) or replaced.st_uid != os.getuid()
                     or replaced.st_nlink != 1 or replaced.st_mode & 0o022):
        raise ExperienceError("the existing Antigravity installation cannot be replaced safely")
    action = "Updating" if installed else "Installing"
    print(f"{action} Google-signed agy {manifest['version']} through your private slot…",
          file=sys.stderr, flush=True)
    archive = stage / "native.tar.gz"
    slot_artifact(command, {"op": "archive", "arch": arch, "sha512": manifest["sha512"]},
                  archive, 256 * 1024**2, 420)
    _install_google(archive, manifest["sha512"], target, version, stage, replaced)
    return str(target)


def _installed_agent_version(binary: str, stage: Path, env: dict[str, str]) -> tuple:
    result = subprocess.run([binary, "--version"], capture_output=True, cwd=stage,
                            env={**env, "DISABLE_AUTOUPDATER": "1"},
                            stdin=subprocess.DEVNULL, check=True, timeout=15)
    version = re.match(rb"^([0-9]+)\.([0-9]+)\.([0-9]+)(?:\s|$)", result.stdout.strip())
    if not version:
        raise ExperienceError("the installed agent did not report a release version")
    return tuple(int(x) for x in version.groups())


def _local_agent(agent, state, find, stage, env):
    binary = find()
    if agent == "claude":
        return (binary, _installed_agent_version(binary, stage, env)) if binary else (None, ())
    paths = [state / "runtime" / "agy"]
    if binary:
        paths.append(Path(binary))
        paths.append(Path.home() / ".local/bin/agy")
    # A PATH entry can be a package-manager shim, another program named agy,
    # or an incompatible build. Never execute it before signature verification.
    # One bad candidate must not hide a valid managed installation.
    versions = []
    for path in dict.fromkeys(paths):
        try:
            if path.is_file():
                versions.append((str(path), _google_version(path, stage)))
        except (OSError, ExperienceError, subprocess.SubprocessError):
            continue
    return max(versions, key=lambda pair: pair[1], default=(None, ()))


def _confirm_agent_update(agent, current, target):
    if not (sys.stdin.isatty() and sys.stdout.isatty() and sys.stderr.isatty()):
        return False
    installed = ".".join(map(str, current))
    print(f"{agent} {installed} is installed; {target} is available. Update now? [y/N] ",
          end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip().lower() in ("y", "yes")


def prepare_agent(agent: str, state: Path, find: Callable[[], Optional[str]],
                  *, slot_command=None, prompt_updates=True) -> str:
    """Install missing local harnesses; updating an existing one requires a terminal opt-in."""
    if agent not in ("claude", "agy"):
        raise ExperienceError("unknown agent")
    if agent == "agy" and (sys.platform != "darwin" or not slot_command):
        raise ExperienceError("Antigravity needs a paired private Mac and a supported local Mac")
    env = _maintenance_env()
    try:
        with tempfile.TemporaryDirectory(prefix="ccfleet-agent-") as raw:
            stage = Path(raw)
            binary, current = _local_agent(agent, state, find, stage, env)
            try:
                manifest = _google_manifest(slot_command, stage) if agent == "agy" else None
                target = manifest["version"] if manifest else _latest_agent(agent, stage, env)
            except (OSError, ValueError, subprocess.SubprocessError):
                if not binary:
                    raise
                print(f"Could not check the latest {agent} release. Starting installed "
                      + ".".join(map(str, current)) + ".", file=sys.stderr)
                return binary
            required = tuple(map(int, target.split(".")))
            disabled = agent == "claude" and env.get("DISABLE_UPDATES") in ("1", "true")
            if binary:
                if current >= required or disabled or not prompt_updates:
                    return binary
                if not _confirm_agent_update(agent, current, target):
                    return binary
            elif disabled:
                raise ExperienceError("Claude installation is disabled by local update policy")

            # Ask outside the lock. Recheck after acquiring it in case another launch installed
            # the harness while this process checked the release or waited for an answer.
            state.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(state / (agent + "-update.lock"),
                         os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "r+b") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                installed, version = _local_agent(agent, state, find, stage, env)
                if installed and (version >= required or not binary):
                    return installed
                if manifest:
                    occupied = not installed and bool(find())
                    return _install_slot_google(state, installed, slot_command, stage, manifest,
                                                occupied=occupied)
                print(f"Installing Claude Code {target}…" if not installed else
                      f"Updating Claude Code to {target}…", file=sys.stderr, flush=True)
                if not installed:
                    script = stage / "install.sh"
                    _vendor_download("https://claude.ai/install.sh", script, 1024 * 1024, env)
                    subprocess.run(["/bin/bash", "-n", script], env=env, cwd=stage, check=True)
                    command = ["/bin/bash", str(script), "latest"]
                elif Path(installed).resolve().is_relative_to(
                        Path.home() / ".local/share/claude/versions"):
                    command = [installed, "install", "latest"]
                else:
                    command = [installed, "update"]
                subprocess.run(command, cwd=stage, env=env, stdin=subprocess.DEVNULL,
                               stdout=sys.stderr, check=True, timeout=240)
                binary, version = _local_agent(agent, state, find, stage, env)
                if binary and version >= required:
                    return binary
                raise ExperienceError(f"Claude Code {target} is unavailable after the update")
    except (OSError, KeyError, json.JSONDecodeError, tarfile.TarError,
            subprocess.SubprocessError) as exc:
        if agent == "agy":
            if isinstance(exc, (json.JSONDecodeError, KeyError)):
                message = "invalid agy release metadata from the paired slot"
            elif isinstance(exc, tarfile.TarError):
                message = "invalid agy release archive from the paired slot"
            elif isinstance(exc, subprocess.SubprocessError):
                message = "agy signature or sandboxed version check failed on this Mac"
            else:
                message = "could not install agy on this Mac; check disk space and permissions"
            raise ExperienceError(message) from exc
        raise ExperienceError("could not verify or install Claude Code: check the vendor "
                              "connection and installation permissions") from exc


def native_version(binary: str, timeout: float = 5) -> str:
    """Bounded native --version; no stdout/stderr or environment is returned."""
    env = {
        "PATH": os.defpath,
        "HOME": str(Path.home()),
        "TERM": "dumb",
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_TELEMETRY": "1",
        "DISABLE_ERROR_REPORTING": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    }
    # The small supervisor keeps its process-group identity alive after the
    # native program exits. Cleanup always precedes reaping that group leader.
    supervisor = """import os,subprocess,sys
try:
    child=subprocess.Popen([sys.argv[1],"--version"],stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL)
    data=child.stdout.read(4097)
    code=child.wait()
    sys.stdout.buffer.write(str(code).encode()+b"\\n"+data)
    sys.stdout.buffer.flush()
finally:
    os.close(1)
    sys.stdin.buffer.read(1)
"""
    process = subprocess.Popen(
        [sys.executable, "-I", "-c", supervisor, binary],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
        start_new_session=True,
    )
    output = bytearray()
    deadline = time.monotonic() + max(0.1, min(timeout, 10))
    try:
        assert process.stdout is not None
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired("native version check", timeout)
            if not select.select([process.stdout], [], [], remaining)[0]:
                raise subprocess.TimeoutExpired("native version check", timeout)
            block = os.read(process.stdout.fileno(), 4114 - len(output))
            if not block:
                break
            output.extend(block)
            if len(output) > 4113:
                raise ExperienceError("native version output is invalid")
        code, separator, version = bytes(output).partition(b"\n")
        if separator != b"\n" or code != b"0" or len(version) > 4096:
            raise ExperienceError("native version check failed")
        match = re.fullmatch(rb"\s*(\d{1,4}\.\d{1,4}\.\d{1,6})(?: \(Claude Code\))?\s*", version)
        if match is None:
            raise ExperienceError("native version output is invalid")
        return match[1].decode("ascii")
    finally:
        # The version process can exit while a child retains stdout. Clean the
        # owned process group even if its original leader has already exited.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=1)
        if process.stdout is not None:
            process.stdout.close()
        if process.stdin is not None:
            process.stdin.close()


def _safe_saved_file(value: Any, *, private: bool) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        info = Path(value).lstat()
        return (
            stat.S_ISREG(info.st_mode)
            and info.st_uid == os.getuid()
            and info.st_nlink == 1
            and not info.st_mode & (0o077 if private else 0o022)
            and info.st_size > 0
        )
    except (OSError, ValueError):
        return False


def _http_status(exc: Exception) -> Optional[int]:
    value = getattr(exc, "status", None)
    return value if type(value) is int else None


def _device_context_checks(context: Any) -> list[dict[str, str]]:
    if (
        not isinstance(context, dict)
        or context.get("authenticated") is not True
        or type(context.get("protocol")) is not int
        or context["protocol"] != 2
        or not isinstance(context.get("device"), dict)
        or context["device"].get("active") is not True
        or not isinstance(context.get("slot"), dict)
    ):
        return [_check("device_invalid")]
    slot = context["slot"]
    if (
        slot.get("state") not in ("claimed", "active", "claiming", "free", "releasing")
        or type(slot.get("ready")) is not bool
        or slot.get("health")
        not in ("ready", "renewal_pending", "degraded", "sign_in_required", "switching")
    ):
        return [_check("device_invalid")]
    if slot["ready"] and slot["health"] == "ready" and slot["state"] in ("claimed", "active"):
        code = "slot_report_ready"
    elif slot["health"] == "degraded":
        code = "slot_report_degraded"
    else:
        code = "slot_report_pending"
    return [_check("device_ready"), _check(code)]


def _report(
    callbacks: Mapping[str, Callable[..., Any]], *, slot: str, privacy: bool, kind: str
) -> dict[str, Any]:
    checks = []
    compatibility = {}
    gateway = None
    if "gateway_context" in callbacks:
        try:
            observed = callbacks["gateway_context"](slot)
            if observed is not None:
                gateway = _gateway_facts(observed)
                checks.append(_check("gateway_ready" if gateway.get("ready") is True
                                     else "gateway_unavailable"))
        except Exception:
            gateway = {}
            checks.append(_check("gateway_unavailable"))
    if kind == "doctor":
        if gateway is None:
            which = callbacks.get("which", shutil.which)
            try:
                available = bool(which("ssh")) and bool(which("ssh-keygen"))
            except Exception:
                available = False
            checks.append(_check("ssh_ready" if available else "ssh_missing"))
        try:
            binary = callbacks["find_local_claude"]()
            if not isinstance(binary, str) or not binary:
                raise ValueError("missing")
        except Exception:
            checks.append(_check("claude_missing"))
        else:
            checks.append(_check("claude_ready"))
            try:
                version = callbacks.get("run_version", native_version)(binary, timeout=5)
                if not isinstance(version, str) or not VERSION.fullmatch(version):
                    raise ValueError("invalid")
                checks.append(_check("version_ready", version))
            except subprocess.TimeoutExpired:
                checks.append(_check("version_timeout"))
            except Exception:
                checks.append(_check("version_unavailable"))
        if "check_managed_route" in callbacks:
            try:
                callbacks["check_managed_route"]()
                checks.append(_check("settings_ready"))
            except Exception:
                checks.append(_check("settings_conflict"))
        else:
            checks.append(_check("settings_unchecked"))
    if gateway is None:
        device = None
        try:
            config = callbacks["load_config"]()
            if not isinstance(config, dict) or not isinstance(config.get("devices"), dict):
                raise ValueError("invalid")
        except Exception:
            checks.append(_check("pairing_invalid"))
        else:
            try:
                device = callbacks["choose_device"](config, slot)
                required = ("device_id", "device_token", "slot_id", "server", "key", "known_hosts")
                if not isinstance(device, dict) or any(
                    not isinstance(device.get(k), str) or not device[k] for k in required
                ):
                    device = None
                    checks.append(_check("pairing_invalid"))
                else:
                    checks.append(_check("pairing_ready"))
            except Exception:
                device = None
                checks.append(_check("pairing_missing"))
        if device is not None:
            key_ok = _safe_saved_file(device.get("key"), private=True)
            pin_ok = _safe_saved_file(device.get("known_hosts"), private=False)
            checks.extend(
                (
                    _check("key_ready" if key_ok else "key_invalid"),
                    _check("pin_ready" if pin_ok else "pin_invalid"),
                )
            )
            if "device_context" in callbacks:
                try:
                    context = callbacks["device_context"](device)
                    context_checks = _device_context_checks(context)
                    checks.extend(context_checks)
                    if (context_checks[0]["code"] == "device_ready"
                            and "compatibility" in context["slot"]):
                        compatibility = _compatibility_report(context["slot"]["compatibility"])
                        checks.append(_check(_compatibility_check_code(compatibility)))
                except Exception as exc:
                    code = {
                        401: "device_revoked",
                        403: "device_forbidden",
                        404: "device_unchecked",
                    }.get(_http_status(exc), "device_connection")
                    checks.append(_check(code))
            else:
                checks.append(_check("device_unchecked"))
            if key_ok and pin_ok:
                try:
                    callbacks["check_inference"](device, timeout=10)
                    checks.append(_check("relay_ready"))
                except Exception as exc:
                    code = {401: "relay_renewal", 403: "relay_disabled",
                            409: "relay_transition"}.get(
                        _http_status(exc), "relay_connection"
                    )
                    checks.append(_check(code))
            else:
                checks.append(_check("relay_unchecked"))
        else:
            checks.append(_check("relay_unchecked"))
    result = {
        "schema": 1,
        "kind": kind,
        "ok": not any(c["state"] == "fail" for c in checks),
        "checks": checks,
        "privacy": list(GATEWAY_PRIVACY if gateway is not None else PRIVACY) if privacy else [],
    }
    if gateway is not None:
        result["transport"] = "gateway"
        if gateway:
            result["gateway"] = gateway
    if compatibility:
        result["compatibility"] = compatibility
    return result


def doctor(
    callbacks: Mapping[str, Callable[..., Any]], *, slot: str = "", privacy: bool = False
) -> dict[str, Any]:
    return _report(callbacks, slot=slot, privacy=privacy, kind="doctor")


def status(callbacks: Mapping[str, Callable[..., Any]], *, slot: str = "") -> dict[str, Any]:
    """Read-only device and relay readiness; no native process/version probe."""
    return _report(callbacks, slot=slot, privacy=False, kind="status")


def safe_report(report: Mapping[str, Any]) -> dict[str, Any]:
    """Rebuild strictly from codes, never serialize arbitrary report fields."""
    if (
        report.get("kind") not in ("doctor", "status")
        or not isinstance(report.get("checks"), list)
        or not 1 <= len(report["checks"]) <= 16
    ):
        raise ExperienceError("unsupported diagnostic report")
    checks = []
    seen = set()
    for item in report["checks"]:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("code"), str)
            or item["code"] not in CHECKS
        ):
            raise ExperienceError("unsupported diagnostic check")
        code = item["code"]
        if CHECKS[code][0] in seen:
            raise ExperienceError("duplicate diagnostic check")
        seen.add(CHECKS[code][0])
        version = item.get("version", "")
        if code == "version_ready" and (
            not isinstance(version, str) or not VERSION.fullmatch(version)
        ):
            raise ExperienceError("unsupported native version in diagnostic report")
        checks.append(_check(code, version if isinstance(version, str) else ""))
    result = {
        "schema": 1,
        "kind": report["kind"],
        "ok": not any(c["state"] == "fail" for c in checks),
        "checks": checks,
        "privacy": list(GATEWAY_PRIVACY if report.get("transport") == "gateway" else PRIVACY)
                   if report.get("privacy") else [],
    }
    if report.get("transport") == "gateway":
        result["transport"] = "gateway"
        if "gateway" in report:
            facts = _gateway_facts(report["gateway"])
            if not facts:
                raise ExperienceError("unsupported gateway observation in diagnostic report")
            result["gateway"] = facts
    if "compatibility" in report:
        compatibility = _compatibility_report(report["compatibility"])
        if not compatibility or _compatibility_check_code(compatibility) not in {
                item["code"] for item in checks}:
            raise ExperienceError("unsupported compatibility observation in diagnostic report")
        result["compatibility"] = compatibility
    return result


def render_report(report: Mapping[str, Any]) -> str:
    clean = safe_report(report)
    if not clean["ok"]:
        title = ": action needed"
    elif any(item["code"] in {"compatibility_failed", "compatibility_operator_review"}
             for item in clean["checks"]):
        title = ": operator review needed"
    elif any(item["state"] == "warn" for item in clean["checks"]):
        title = ": ready with warnings"
    else:
        title = ": ready"
    lines = ["CC Fleet " + clean["kind"] + title]
    for item in clean["checks"]:
        line = f"[{item['state']}] {item['code']}: {item['message']}"
        if "version" in item:
            line += " " + item["version"]
        lines.append(line)
        if item["state"] != "pass":
            lines.append("  " + item["advice"])
    if "gateway" in clean:
        gateway = clean["gateway"]
        lines.append("Routing: " + gateway["routing"] + "; eligible slots: "
                     + str(gateway["eligible_count"]) + "/" + str(gateway["selected_count"]))
    if clean["privacy"]:
        lines.extend(["", "Privacy boundaries:", *clean["privacy"]])
    return "\n".join(lines)


def export_report(report: Mapping[str, Any], destination: Path) -> None:
    """Explicit local export only, never overwrite or upload a file."""
    clean = safe_report(report)
    try:
        fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(clean, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
    except OSError as exc:
        raise ExperienceError(
            "support export could not be created; choose a new private file"
        ) from exc


def launch(
    action: str,
    callbacks: Mapping[str, Callable[..., Any]],
    *,
    project: Path,
    slot: str = "",
    preferences: Optional[Preferences] = None,
    options: Optional[Mapping[str, Any]] = None,
) -> int:
    """Build launch options, then delegate to the executable's protected flow."""
    if action not in ("new", "continue", "resume", "remote"):
        raise ExperienceError("choose a local new, continue, resume or explicit remote session")
    supplied = dict(options or {})
    if action == "remote":
        return callbacks["launch_remote"]({**supplied, "slot": slot})
    _project_key(project)  # Existence/type only; no project files are opened.
    values: dict[str, Any] = {
        "project": str(project),
        "slot": slot,
        "new_session": action == "new",
        "continue_session": action == "continue",
        "resume": "" if action == "resume" else None,
    }
    extras = supplied.get("claude_args") or []
    resuming = (
        action != "new"
        or supplied.get("resume") is not None
        or supplied.get("continue_session") is True
        or any(
            item in ("--resume", "-r", "--continue", "-c")
            or (isinstance(item, str) and item.startswith("--resume="))
            for item in extras
        )
    )
    if not resuming and preferences is not None:
        values.update(preferences.get(project))
    values.update({k: v for k, v in supplied.items() if v is not None})
    values.update(project=str(project), slot=slot)
    # Never imply --yes: the existing local-launch callback owns cleanup consent.
    return callbacks["launch_local"](values)


def menu(
    callbacks: Mapping[str, Callable[..., Any]],
    *,
    project: Path,
    slot: str = "",
    preferences: Optional[Preferences] = None,
    options: Optional[Mapping[str, Any]] = None,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], Any] = print,
    is_tty: Optional[bool] = None,
) -> int:
    """One explicit action, never silently change legacy command defaults."""
    if not (sys.stdin.isatty() if is_tty is None else is_tty):
        raise ExperienceError("the menu needs a terminal; use ccfleet claude or ccfleet doctor")
    workspace_option = "\n7. Open CCFleet Workspace in Ghostty" if "workspace" in callbacks else ""
    gemini_option = ("\n8. Gemini native terminal (choose a model, review local tools)"
                     if "gemini" in callbacks else "")
    output_fn(
        "CC Fleet: local Claude uses this computer's files and your selected model route.\n"
        "1. New local conversation\n2. Continue this folder's last conversation\n"
        "3. Native local resume picker\n4. Remote terminal (slot files)\n"
        "5. This project's new-session preferences\n6. Diagnose connection"
        + workspace_option + gemini_option + "\n0. Quit"
    )
    try:
        last = 8 if gemini_option else 7 if workspace_option else 6
        choice = input_fn(f"Choose [1-{last}, 0]: ").strip()
        if choice == "8" and gemini_option:
            return callbacks["gemini"](project, slot)
        if choice == "7" and workspace_option:
            return callbacks["workspace"]()
        if choice == "0":
            return 0
        if choice in ("1", "2", "3"):
            return launch(
                {"1": "new", "2": "continue", "3": "resume"}[choice],
                callbacks,
                project=project,
                slot=slot,
                preferences=preferences,
                options=options,
            )
        if choice == "4":
            output_fn(
                "Remote Claude uses slot files; it does not share or synchronize this folder."
            )
            if input_fn("Open the remote terminal? [y/N]: ").strip().lower() != "y":
                return 0
            # Local conversation names and cleanup consent are not remote entry
            # arguments. Explicit model/effort/permission choices still apply.
            remote_options = {key: value for key, value in (options or {}).items()
                              if key in ("model", "effort", "mode") and value is not None}
            return launch("remote", callbacks, project=project, slot=slot, options=remote_options)
        if choice == "5":
            if preferences is None:
                raise ExperienceError("project preferences are unavailable")
            current = preferences.get(project)
            output_fn(
                "Saved new-session preferences: "
                + json.dumps(current, sort_keys=True)
                + "\n1. Model\n2. Effort\n3. Permission mode\n4. Clear saved preferences\n0. Back"
            )
            setting = input_fn("Choose a preference [1-4, 0]: ").strip()
            if setting == "0":
                return 0
            if setting == "4":
                preferences.clear(project)
            elif setting in ("1", "2", "3"):
                name = {"1": "model", "2": "effort", "3": "mode"}[setting]
                if name != "model":
                    output_fn("Choices: " + ", ".join(EFFORTS if name == "effort" else MODES))
                value = input_fn("New value (blank clears this preference): ").strip()
                preferences.set(project, {name: value or None})
            else:
                raise ExperienceError("invalid preference selection; nothing changed")
            output_fn(
                "Saved locally for new conversations; no saved preference is applied on resume."
            )
            return 0
        if choice == "6":
            report = doctor(callbacks, slot=slot, privacy=True)
            output_fn(render_report(report))
            return 0 if report["ok"] else 1
        raise ExperienceError("invalid menu selection; no session was started")
    except EOFError:
        return 0


# Management MCP deliberately lives in this already-pinned helper. Adding a new
# helper would make older signed updaters reject the otherwise valid release.
# This is a small stdio-only subset of MCP 2025-06-18 / 2025-11-25: no HTTP server,
# filesystem roots, resources, prompts, sampling, logging or server-initiated RPC.
MCP_PROTOCOLS = ("2025-06-18", "2025-11-25")
MCP_MAX_LINE = 64 * 1024
MCP_MAX_CALLS = 20  # Per process, in a sliding minute; no background polling.
MCP_MAX_COUNTER = 2**53 - 1
MCP_MAX_EPOCH = 253402300799
MCP_MAX_LATENCY = 3_600_000
MCP_FRESH_SECONDS = 300
MCP_QUOTA_FRESH_SECONDS = 600
MCP_OUTCOMES = (
    "success", "auth_errors", "permission_errors", "rate_limits", "upstream_errors",
    "connection_errors", "cancelled", "input_errors",
)
MCP_TIMINGS = ("connect_ms", "first_byte_ms", "total_ms")
MCP_TOKEN_FIELDS = ("input_tokens", "output_tokens", "cache_read_input_tokens",
                    "cache_creation_input_tokens")
MCP_REASONS = {
    "ready": {"credentials_current"},
    "renewal_pending": {"native_renewal_pending", "renewal_due"},
    "degraded": {"observation_stale", "account_unbound", "expiry_unknown"},
    "sign_in_required": {"not_signed_in", "credential_expired"},
    "switching": {"sign_in_pending", "account_transition", "account_mismatch"},
}


def _management_number(value: Any, upper: float = MCP_MAX_EPOCH) -> bool:
    return type(value) in (int, float) and 0 <= value <= upper and math.isfinite(value)


def _management_counter(value: Any) -> bool:
    return type(value) is int and 0 <= value <= MCP_MAX_COUNTER


def _management_slot(status: Any, now: float) -> dict[str, Any]:
    if (not isinstance(status, dict) or status.get("authenticated") is not True
            or type(status.get("protocol")) is not int or status["protocol"] != 2
            or not isinstance(status.get("device"), dict)
            or status["device"].get("active") is not True
            or not isinstance(status.get("slot"), dict)):
        raise ExperienceError("invalid management status")
    slot = status["slot"]
    health, reason, state = slot.get("health"), slot.get("reason"), slot.get("state")
    if (not isinstance(health, str) or health not in MCP_REASONS
            or not isinstance(reason, str) or reason not in MCP_REASONS[health]
            or state not in ("free", "claiming", "claimed", "active", "releasing", "unknown")
            or slot.get("readiness_source") != "reported" or type(slot.get("ready")) is not bool
            or slot["ready"] != (health == "ready")
            or (slot["ready"] and state not in ("claimed", "active"))):
        raise ExperienceError("invalid management health")
    # A malformed known status field invalidates every projection, not just
    # health. Missing/stale observations remain legitimate unknown/stale data.
    _management_observation(slot.get("observed_at"), now, MCP_FRESH_SECONDS)
    if "compatibility" in slot and not _compatibility_report(slot["compatibility"], now):
        raise ExperienceError("invalid management compatibility observation")
    return slot


def _management_observation(value: Any, now: float, fresh_seconds: int) -> dict[str, Any]:
    if value is None:
        return {"observed_at": None, "age_seconds": None, "freshness": "unknown"}
    if not _management_number(value) or value > now + 60:
        raise ExperienceError("invalid management observation time")
    age = max(0, now - value)
    return {"observed_at": float(value), "age_seconds": int(age),
            "freshness": "fresh" if age <= fresh_seconds else "stale"}


def _management_now(now: Optional[float]) -> float:
    value = time.time() if now is None else now
    if not _management_number(value):
        raise ExperienceError("invalid management clock")
    return value


def management_health(status: Any, *, now: Optional[float] = None) -> dict[str, Any]:
    """Project fixed health codes only; a heartbeat is not a provider acceptance test."""
    current = _management_now(now)
    slot = _management_slot(status, current)
    observation = _management_observation(slot.get("observed_at"), current,
                                          MCP_FRESH_SECONDS)
    result = {"source": "cached_slot_report", "slot_state": slot["state"],
            "health": slot["health"], "reason": slot["reason"], **observation,
            "reported_ready": slot["ready"] and observation["freshness"] == "fresh",
            "provider_acceptance_verified": False}
    if "compatibility" in slot:
        result["compatibility"] = _compatibility_report(slot["compatibility"], current)
    return result


def management_quota(status: Any, *, now: Optional[float] = None) -> dict[str, Any]:
    """Cached native subscription percentages, never a refresh or inferred billing value."""
    current = _management_now(now)
    slot = _management_slot(status, current)
    raw = slot.get("quota")
    result: dict[str, Any] = {"source": "cached_native_quota", "available": False,
                             **_management_observation(None, current, MCP_QUOTA_FRESH_SECONDS),
                             "windows": {}}
    if raw is None:
        return result
    if not isinstance(raw, dict):
        raise ExperienceError("invalid management quota")
    # Older servers omit the quota observation. Their percentages cannot be
    # attributed to a fresh/current-account observation, so disclose no numbers.
    if raw.get("checked_at") is None:
        return result
    observation = _management_observation(raw["checked_at"], current, MCP_QUOTA_FRESH_SECONDS)
    windows = {}
    for name in ("session", "week"):
        if name not in raw:
            continue
        window = raw[name]
        if not isinstance(window, dict) or not _management_number(window.get("used_pct"), 100):
            raise ExperienceError("invalid management quota window")
        reset = window.get("resets_at")
        if reset is not None and not _management_number(reset):
            raise ExperienceError("invalid management quota reset")
        used = window["used_pct"]
        windows[name] = {"used_pct": used, "remaining_pct": 100 - used, "resets_at": reset}
    return {**result, **observation, "available": bool(windows), "windows": windows}


def _management_usage(raw: Any, successes: int) -> dict[str, Any]:
    keys = {"eligible", "samples", "cache_read_samples", "cache_creation_samples",
            *MCP_TOKEN_FIELDS}
    if (not isinstance(raw, dict) or set(raw) != keys
            or any(not _management_counter(value) for value in raw.values())
            or not raw["samples"] <= raw["eligible"] <= successes
            or not raw["cache_read_samples"] <= raw["samples"]
            or not raw["cache_creation_samples"] <= raw["samples"]):
        raise ExperienceError("invalid management token coverage")
    for key, count in (("input_tokens", "samples"), ("output_tokens", "samples"),
                       ("cache_read_input_tokens", "cache_read_samples"),
                       ("cache_creation_input_tokens", "cache_creation_samples")):
        if raw[key] > raw[count] * 10**9:
            raise ExperienceError("invalid management token total")
    return {"eligible": raw["eligible"], "samples": raw["samples"],
            "coverage_pct": 100 * raw["samples"] / raw["eligible"] if raw["eligible"] else None,
            "input_tokens": raw["input_tokens"] if raw["samples"] else None,
            "output_tokens": raw["output_tokens"] if raw["samples"] else None,
            "cache_read_samples": raw["cache_read_samples"],
            "cache_creation_samples": raw["cache_creation_samples"],
            "cache_read_input_tokens": (raw["cache_read_input_tokens"]
                                        if raw["cache_read_samples"] else None),
            "cache_creation_input_tokens": (raw["cache_creation_input_tokens"]
                                            if raw["cache_creation_samples"] else None)}


def management_relay_usage(status: Any, *, now: Optional[float] = None) -> dict[str, Any]:
    """Revalidate the fixed seven-UTC-day report without importing another client helper.

    Zero timing/usage samples become null observations, not zero performance or
    free inference. No account binding, model, transcript, or other identifier is
    part of this view; its fixed fields mirror the server's numeric report v1.
    """
    current = _management_now(now)
    slot = _management_slot(status, current)
    result: dict[str, Any] = {
        "source": "cached_relay_aggregates", "available": False,
        "window_days": 7, "window_kind": "utc_calendar_days", "billing": False,
        **_management_observation(None, current, MCP_FRESH_SECONDS),
    }
    raw = slot.get("relay")
    if raw is None:
        return result
    keys = {"version", "observed_at", "window_days", "last_success_at", "latencies",
            "requests", *MCP_OUTCOMES}
    if (not isinstance(raw, dict) or set(raw) - {"token_usage"} != keys
            or type(raw["version"]) is not int or raw["version"] != 1
            or type(raw["window_days"]) is not int or raw["window_days"] != 7
            or not _management_number(raw["observed_at"])
            or any(not _management_counter(raw[key]) for key in ("requests", *MCP_OUTCOMES))
            or sum(raw[key] for key in MCP_OUTCOMES) != raw["requests"]):
        raise ExperienceError("invalid management relay report")
    observation = _management_observation(raw["observed_at"], current, MCP_FRESH_SECONDS)
    if raw["observed_at"] < current - 7 * 86400:
        return result
    last = raw["last_success_at"]
    first_day = max(0, int(raw["observed_at"] // 86400) - 6) * 86400
    if ((raw["success"] == 0 and last is not None)
            or (raw["success"] > 0 and (not _management_number(last)
                or not first_day <= last <= raw["observed_at"]))):
        raise ExperienceError("invalid management relay success time")
    if not isinstance(raw["latencies"], dict) or set(raw["latencies"]) != set(MCP_TIMINGS):
        raise ExperienceError("invalid management relay timings")
    latencies = {}
    for key in MCP_TIMINGS:
        sample = raw["latencies"][key]
        if (not isinstance(sample, dict) or set(sample) != {"count", "mean", "max"}
                or not _management_counter(sample["count"]) or sample["count"] > raw["requests"]
                or not _management_number(sample["mean"], MCP_MAX_LATENCY)
                or not _management_number(sample["max"], MCP_MAX_LATENCY)
                or sample["mean"] > sample["max"]
                or (sample["count"] == 0 and (sample["mean"] != 0 or sample["max"] != 0))):
            raise ExperienceError("invalid management relay timing sample")
        count = sample["count"]
        latencies[key] = {"samples": count, "mean_ms": sample["mean"] if count else None,
                          "max_ms": sample["max"] if count else None}
    usage = _management_usage(raw["token_usage"], raw["success"]) if "token_usage" in raw else None
    return {**result, **observation, "available": True,
            "counts": {key: raw[key] for key in ("requests", *MCP_OUTCOMES)},
            "last_success_at": last, "latency_unit": "milliseconds", "latencies": latencies,
            "token_usage": usage}


_MCP_TOOLS = {
    "ccfleet_health": (management_health,
        "Read cached health, optional public compatibility checks and observation age for the "
        "one paired slot. These observations do not prove live connection or provider acceptance. "
        "Failed update checks, unexpected native auth sources or extensions require "
        "operator review."),
    "ccfleet_quota": (management_quota,
        "Read cached native subscription quota percentages and reset timestamps for the one "
        "paired slot. Missing observations are unknown, not zero. Does not refresh quota."),
    "ccfleet_relay_usage": (management_relay_usage,
        "Read cached numeric relay counts, latency samples and optional token coverage for "
        "seven UTC calendar days, not just today. Not billing or subscription quota. "
        "Missing samples are unknown; completed transfer does not prove task success."),
}


def _mcp_tools() -> list[dict[str, Any]]:
    return [{"name": name, "description": description,
             "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
             "annotations": {"readOnlyHint": True, "destructiveHint": False,
                             "idempotentHint": True, "openWorldHint": False}}
            for name, (_function, description) in _MCP_TOOLS.items()]


def _mcp_unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate field")
        result[key] = value
    return result


def _mcp_constant(_value):
    raise ValueError("nonfinite JSON")


def _mcp_id(value: Any) -> bool:
    # Request IDs are echoed only in the required JSON-RPC envelope, never sent
    # to the status callback or included in tool results, stored, or logged.
    return ((type(value) is int and -MCP_MAX_COUNTER <= value <= MCP_MAX_COUNTER)
            or (isinstance(value, str) and 1 <= len(value) <= 128
                and all(32 <= ord(char) <= 126 for char in value)))


def _mcp_error(identifier: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": identifier, "error": {"code": code, "message": message}}


def _mcp_result(identifier: Any, value: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": identifier, "result": value}


def _mcp_tool_result(value: dict[str, Any], *, error: bool = False) -> dict[str, Any]:
    return {"isError": error, "structuredContent": value,
            "content": [{"type": "text", "text": json.dumps(value, sort_keys=True,
                                                                 allow_nan=False)}]}


def _mcp_failure(exc: Exception) -> dict[str, Any]:
    code = {401: "pairing_unavailable", 403: "access_denied", 404: "service_unavailable",
            409: "assignment_changed"}.get(_http_status(exc), "status_unavailable")
    return _mcp_tool_result({"available": False, "error": code,
                            "message": "The paired-slot observation is unavailable. "
                            "Check CC Fleet in a separate terminal; no changes were made."},
                           error=True)


def serve_mcp(read_status: Callable[[], Any], *, input_stream=None, output_stream=None) -> int:
    """Opt-in, bounded NDJSON management server over stdio; never logs input/output.

    ``read_status`` owns bounded GET-only transport and binding/revocation checks
    for one preselected existing pairing. It must not scan projects, make model
    requests, invoke native clients, follow redirects, or print anything. The
    callback is invoked once per authorized tools/call and receives no caller
    arguments. Discovery/initialization/ping never invoke it. Tools intentionally
    disclose their fixed numeric/code results to the calling MCP client and AI.

    Streams default to binary stdio. Text IO is supported for embedded tests.
    Oversized or unterminated frames close the session; no unbounded draining.
    """
    incoming = sys.stdin.buffer if input_stream is None else input_stream
    outgoing = sys.stdout.buffer if output_stream is None else output_stream
    phase = "new"
    calls: deque[float] = deque()

    def emit(value):
        line = json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":")) + "\n"
        outgoing.write(line if isinstance(outgoing, io.TextIOBase) else line.encode("utf-8"))
        outgoing.flush()

    try:
        while True:
            line = incoming.readline(MCP_MAX_LINE + 1)
            if not line:
                return 0
            try:
                raw = line.encode("utf-8") if isinstance(line, str) else line
            except UnicodeError:
                emit(_mcp_error(None, -32700, "Invalid JSON message"))
                continue
            if len(raw) > MCP_MAX_LINE or not raw.endswith(b"\n"):
                emit(_mcp_error(None, -32600, "Message exceeds framing limits"))
                return 2
            try:
                text = raw[:-1].removesuffix(b"\r").decode("utf-8")
                if "\r" in text:
                    raise ValueError("embedded line break")
                message = json.loads(text, object_pairs_hook=_mcp_unique,
                                     parse_constant=_mcp_constant)
            except (ValueError, UnicodeError, RecursionError, OverflowError):
                emit(_mcp_error(None, -32700, "Invalid JSON message"))
                continue
            if (not isinstance(message, dict) or message.get("jsonrpc") != "2.0"
                    or set(message) - {"jsonrpc", "id", "method", "params"}
                    or not isinstance(message.get("method"), str)
                    or not 1 <= len(message["method"]) <= 128
                    or ("id" in message and not _mcp_id(message["id"]))):
                emit(_mcp_error(None, -32600, "Invalid request"))
                continue
            method, identifier = message["method"], message.get("id")
            params = message.get("params", {})
            if "id" not in message:
                if method == "notifications/initialized" and phase == "initializing" \
                        and isinstance(params, dict) and not set(params) - {"_meta"} \
                        and isinstance(params.get("_meta", {}), dict):
                    phase = "ready"
                # Notifications never invoke a tool and never get a response.
                continue
            if not isinstance(params, dict):
                emit(_mcp_error(identifier, -32602, "Invalid parameters"))
                continue
            # _meta is bounded by framing, discarded, and never reflected or sent
            # to the status callback (including progress tokens or trace context).
            if "_meta" in params and not isinstance(params["_meta"], dict):
                emit(_mcp_error(identifier, -32602, "Invalid parameters"))
                continue
            params = {key: value for key, value in params.items() if key != "_meta"}
            if method == "ping":
                emit(_mcp_error(identifier, -32602, "Invalid parameters") if params else
                     _mcp_result(identifier, {}))
                continue
            if method == "initialize":
                client = params.get("clientInfo")
                if (phase != "new" or set(params) != {
                        "protocolVersion", "capabilities", "clientInfo"}
                        or not isinstance(params["protocolVersion"], str)
                        or re.fullmatch(r"\d{4}-\d{2}-\d{2}", params["protocolVersion"]) is None
                        or not isinstance(params["capabilities"], dict)
                        or not isinstance(client, dict)
                        or any(not isinstance(client.get(key), str)
                               or not 1 <= len(client[key]) <= 256 for key in ("name", "version"))):
                    emit(_mcp_error(identifier, -32602, "Invalid initialization"))
                    continue
                protocol = params["protocolVersion"]
                phase = "initializing"
                emit(_mcp_result(identifier, {
                    "protocolVersion": protocol if protocol in MCP_PROTOCOLS else MCP_PROTOCOLS[-1],
                    "capabilities": {"tools": {"listChanged": False}},
                    # Fixed implementation metadata required by MCP; never the
                    # native Claude, OS, account, slot or clientInfo version.
                    "serverInfo": {"name": "ccfleet-management", "version": "1"},
                    "instructions": "Opt-in read-only access to one paired slot's cached "
                    "health and numeric usage. Tool results are visible to the calling AI. "
                    "No models are invoked and no quota is refreshed. Observations are not "
                    "billing, current-day usage, or a guarantee of provider acceptance.",
                }))
                continue
            if phase != "ready":
                emit(_mcp_error(identifier, -32002, "Server is not initialized"))
                continue
            if method == "tools/list":
                # All three tools fit one page. Any cursor is invalid; echo none.
                emit(_mcp_error(identifier, -32602, "Invalid parameters") if params else
                     _mcp_result(identifier, {"tools": _mcp_tools()}))
            elif method == "tools/call":
                name = params.get("name")
                if (set(params) - {"name", "arguments"} or not isinstance(name, str)
                        or name not in _MCP_TOOLS
                        or not isinstance(params.get("arguments", {}), dict)
                        or params.get("arguments", {})):
                    emit(_mcp_error(identifier, -32602, "Unknown tool or invalid arguments"))
                    continue
                now = time.monotonic()
                while calls and calls[0] <= now - 60:
                    calls.popleft()
                if len(calls) >= MCP_MAX_CALLS:
                    emit(_mcp_result(identifier, _mcp_tool_result(
                        {"available": False, "error": "rate_limited",
                         "message": "Management observation limit reached; try again later."},
                        error=True)))
                    continue
                calls.append(now)
                try:
                    result = _MCP_TOOLS[name][0](read_status())
                except Exception as exc:
                    result = _mcp_failure(exc)
                else:
                    result = _mcp_tool_result(result)
                emit(_mcp_result(identifier, result))
            else:
                emit(_mcp_error(identifier, -32601, "Method not found"))
    except (OSError, UnicodeError):
        return 1
    except KeyboardInterrupt:
        return 130


FLEET_HEALTH = "https://ccfleet.io/healthz"
MILESTONES = ("dns_done_ms", "tcp_connected_ms", "tls_ready_ms", "first_byte_ms", "total_ms")
CURL_FORMAT = "\n%{http_code} %{time_namelookup} %{time_connect} %{time_appconnect} " \
              "%{time_starttransfer} %{time_total}"
CURL_ERRORS = {5: "proxy_dns_failed", 6: "dns_failed", 7: "connect_failed", 28: "timeout",
               35: "tls_failed", 60: "certificate_failed", 77: "certificate_store_failed",
               56: "receive_failed", 52: "empty_reply", 63: "unexpected_response"}


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def run_probe(command, timeout, data=b""):
    # Keep terminal input, stderr and diagnostics from subprocesses out of the report.
    # A timed-out status command can have a broker or SSH child.
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, start_new_session=True) as proc:
        try:
            output, _ = proc.communicate(data, timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.communicate()
            raise
        return proc.returncode, output


def public_probe():
    curl = shutil.which("curl", path=os.defpath)
    if not curl:
        return {"state": "curl_unavailable"}
    command = [curl, "-q", "--silent", "--proto", "=https", "--connect-timeout", "4",
               "--max-time", "8", "--max-filesize", "4096", "--write-out", CURL_FORMAT,
               FLEET_HEALTH]
    try:
        rc, output = run_probe(command, 10)
    except subprocess.TimeoutExpired:
        return {"state": "timeout"}
    except OSError:
        return {"state": "curl_unavailable"}
    body, _, trailer = output.rpartition(b"\n")
    state = CURL_ERRORS.get(rc, "transfer_failed") if rc else "unexpected_response"
    result = {"state": state}
    try:
        status, *times = trailer.decode("ascii").split()
        if not re.fullmatch(r"\d{3}", status) or len(times) != len(MILESTONES):
            return result
        for name, raw in zip(MILESTONES, times):
            seconds = float(raw)
            if math.isfinite(seconds) and 0 <= seconds <= 30:
                result[name] = round(seconds * 1000, 1) if seconds else None
        if status != "000":
            result["http_status"] = int(status)
        if rc == 0 and status != "200":
            result["state"] = "http_error"
        elif rc == 0 and len(body) <= 4096:
            payload = json.loads(body)
            if isinstance(payload, dict) and payload.get("ok") is True:
                result["state"] = "ready"
    except (ValueError, RecursionError):
        pass
    return result


def route_probe(client, slot):
    if not client:
        return {"state": "cli_missing"}
    args = [sys.executable, "-I", client, "status", "--json"] + (["--slot", slot] if slot else [])
    try:
        rc, raw = run_probe(args, 45)
        if rc not in (0, 1) or len(raw) > 64 * 1024:
            return {"state": "status_unavailable"}
        report = json.loads(raw)
        if (not isinstance(report, dict) or report.get("kind") != "status"
                or report.get("schema") != 1 or not isinstance(report.get("checks"), list)
                or type(report.get("ok")) is not bool
                or report.get("transport") not in (None, "gateway")):
            return {"state": "unsupported_status"}
        checks = []
        for item in report["checks"]:
            code = item.get("code") if isinstance(item, dict) else None
            if not isinstance(code, str) or code not in CHECKS:
                return {"state": "unsupported_status"}
            checks.append(code)
        gateway = report.get("transport") == "gateway"
        transport = "gateway" if gateway else "paired_relay"
        if "pairing_missing" in checks or "pairing_invalid" in checks:
            transport = "unresolved"
        ready = "gateway_ready" if gateway else "relay_ready"
        if not report["ok"] or rc != 0:
            state = "failed"
        elif ready not in checks:
            state = "unverified"
        else:
            state = "ready"
        result = {"state": state, "transport": transport, "checks": checks}
        facts = report.get("gateway")
        if gateway and isinstance(facts, dict):
            selected, eligible = facts.get("selected_count"), facts.get("eligible_count")
            if (type(selected) is int and type(eligible) is int and 0 <= eligible <= selected <= 100
                    and facts.get("routing") in ("sticky", "priority")):
                result["gateway"] = {"routing": facts["routing"], "selected": selected,
                                     "eligible": eligible}
        return result
    except subprocess.TimeoutExpired:
        return {"state": "status_timeout"}
    except (OSError, ValueError, RecursionError):
        return {"state": "status_unavailable"}


def slot_history(client, slot):
    """Use the installed client's read-only management interface for this explicit pairing."""
    missing = {"available": False}
    if not client:
        return missing
    messages = [
        {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25",
         "capabilities": {}, "clientInfo": {"name": "ccfleet-diagnose", "version": "1"}}},
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/call", "params": {"name": "ccfleet_relay_usage"}},
    ]
    data = b"".join(json.dumps({"jsonrpc": "2.0", **m}).encode() + b"\n" for m in messages)
    try:
        command = [sys.executable, "-I", client, "mcp", "serve", "--slot", slot]
        rc, raw = run_probe(command, 20, data)
        if rc != 0 or len(raw) > 64 * 1024:
            return missing
        for line in raw.splitlines():
            reply = json.loads(line)
            if reply["id"] != 2:
                continue
            result = reply["result"]
            view = result["structuredContent"]
            if (result["isError"] is not False or view["available"] is not True
                    or view["source"] != "cached_relay_aggregates"
                    or view["window_days"] != 7 or view["window_kind"] != "utc_calendar_days"
                    or view["freshness"] not in ("fresh", "stale")):
                return missing
            counts = {k: view["counts"][k] for k in ("requests", *MCP_OUTCOMES)}
            age = view["age_seconds"]
            if (any(type(v) is not int or not 0 <= v < 2**53 for v in counts.values())
                    or counts["requests"] != sum(counts[k] for k in MCP_OUTCOMES)
                    or type(age) is not int or age < 0):
                return missing
            timing = view["latencies"]["first_byte_ms"]
            n = timing["samples"]
            if type(n) is not int or not 0 <= n <= counts["requests"]:
                return missing
            clean = {"samples": n}
            if n:
                for k in ("mean_ms", "max_ms"):
                    value = timing[k]
                    if type(value) not in (int, float) or not 0 <= value <= 3600000:
                        return missing
                    clean[k] = round(value, 1)
            return {"available": True, "window": "seven_utc_calendar_days",
                    "freshness": view["freshness"], "age_seconds": age,
                    "counts": counts, "first_byte": clean}
    except (OSError, subprocess.TimeoutExpired, KeyError, TypeError, ValueError, RecursionError):
        pass
    return missing


def timed(probe, *args):
    at = utc_now()
    start = time.monotonic()
    result = probe(*args)
    return {"at_utc": at, "elapsed_ms": round((time.monotonic() - start) * 1000), **result}


def write_report(report, destination):
    # Publish only a complete, private file. A previous report is never replaced.
    with tempfile.NamedTemporaryFile(dir=destination.parent, mode="w", encoding="utf-8") as tmp:
        json.dump(report, tmp, indent=2, allow_nan=False)
        tmp.write("\n")
        tmp.flush()
        os.fsync(tmp.fileno())
        os.link(tmp.name, destination)


def connection_diagnostic(args, client):
    """Sample from this computer using the same verified CLI that started this run."""
    filename = datetime.now(timezone.utc).strftime("ccfleet-connection-%Y%m%dT%H%M%S%fZ.json")
    destination = Path(args.export).expanduser() if args.export else Path(filename)
    if destination.exists() or destination.is_symlink():
        raise ExperienceError("choose a new filename because the report file already exists")
    stream = sys.stderr if args.json else sys.stdout
    report = {"schema": 1, "scope": "ccfleet_claude_connection", "started_utc": utc_now(),
              "public_endpoint": FLEET_HEALTH, "model_requests": 0, "samples": [],
              "requested_samples": args.samples, "interval_seconds": args.interval,
              "selection": "explicit_slot" if args.slot else "client_default"}
    if args.slot and re.fullmatch(r"slot-[0-9]{4}", args.slot):
        report["slot"] = args.slot
    if args.privacy:
        report["privacy"] = [
            "The public health check contacts ccfleet.io. Route checks use the configured client.",
            "The report contains UTC times, fixed status codes and numeric measurements.",
            "A numbered slot label is included when explicitly selected.",
            "The report is saved locally. You choose whether to share it.",
        ]
        for line in report["privacy"]:
            print(line, file=stream)
    if args.symptom:
        report["symptom"] = args.symptom
    interrupted = False
    print("Checking Fleet HTTPS and your configured Claude route. Press Ctrl-C to save early.",
          file=stream, flush=True)
    try:
        for i in range(args.samples):
            row = {}
            report["samples"].append(row)
            row["public_https"] = timed(public_probe)
            row["configured_route"] = timed(route_probe, client, args.slot)
            print(f"{i+1}/{args.samples}  {row['public_https']['at_utc']}  "
                  f"Fleet HTTPS {row['public_https']['state']}  "
                  f"Claude route {row['configured_route']['state']} "
                  f"({row['configured_route']['elapsed_ms']} ms)", file=stream, flush=True)
            if i + 1 < args.samples:
                time.sleep(args.interval)
        if args.slot:
            routes = [r["configured_route"] for r in report["samples"]]
            # Gateway routing resolves live names ahead of old saved pairings. MCP
            # addresses a local pairing. Only join their evidence on the bridge route.
            if all(r.get("transport") == "paired_relay" and "pairing_ready" in r["checks"]
                   for r in routes):
                report["named_pairing_history"] = slot_history(client, args.slot)
            else:
                report["named_pairing_history"] = {"available": False,
                                                   "reason": "pairing_not_verified_for_route"}
    except KeyboardInterrupt:
        interrupted = True
    report["interrupted"] = interrupted
    report["finished_utc"] = utc_now()
    summary = {}
    for key, label in (("public_https", "Fleet HTTPS"), ("configured_route", "Claude route")):
        observations = [row[key] for row in report["samples"] if key in row]
        states = Counter(o["state"] for o in observations)
        times = [o["elapsed_ms"] for o in observations if o["state"] == "ready"]
        summary[key] = {"states": dict(states), "completed": len(observations),
                        "ready_median_ms": statistics.median(times) if times else None,
                        "ready_max_ms": max(times) if times else None}
        print(f"{label} ready in {states['ready']}/{len(observations)} completed checks.",
              file=stream)
    public = summary["public_https"]
    route = summary["configured_route"]
    if not public["completed"] or not route["completed"]:
        print("The sample window ended before both checks completed.", file=stream)
    elif public["states"].get("ready", 0) < public["completed"]:
        print("At least one public HTTPS check did not complete successfully. "
              "The report includes its last measured connection stage.", file=stream)
    elif route["states"].get("ready", 0) < route["completed"]:
        print("Fleet HTTPS responded throughout. The configured route has a failed or "
              "incomplete check. Support can inspect the pairing, gateway or relay codes.",
              file=stream)
    else:
        print("Both checks passed during this window. For a slow reply or stopped stream, "
              "support can match these UTC times to slot request logs.", file=stream)
    report["summary"] = summary
    try:
        write_report(report, destination)
    except OSError:
        print("Could not save the report. Choose a new filename in a writable folder.",
              file=sys.stderr)
        return 2
    print(f"Saved {destination}. Share this file with support. "
          "Model replies and streaming were not tested.", file=stream)
    if args.json:
        print(json.dumps(report, allow_nan=False, sort_keys=True))
    if interrupted:
        return 130
    return int(any(s["states"].get("ready", 0) != args.samples for s in summary.values()))


def _latency(samples):
    """Medians for successful probes. HTTPS milestones are cumulative from request start."""
    public = [s["public_https"] for s in samples if s["public_https"]["state"] == "ready"]
    routes = [s["configured_route"]["elapsed_ms"] for s in samples
              if s["configured_route"]["state"] == "ready"]
    milestones = {}
    for key in MILESTONES:
        values = [row[key] for row in public if row.get(key) is not None]
        milestones[key] = round(statistics.median(values), 1) if values else None
    return {"public_https_median_ms": milestones, "https_ready": len(public),
            "route_check_median_ms": statistics.median(routes) if routes else None,
            "route_ready": len(routes)}


def _ms(value):
    return f"{value:g} ms" if value is not None else "unavailable"


def _diagnosis(report, local):
    """Return only local, fixed advice. A passing sample cannot explain a past failure."""
    findings = []
    checks = local.get("checks", [])
    for check in checks:
        if check["state"] != "pass" and check["code"] != "gateway_unavailable":
            findings.append(check["advice"])
    for sample in report["samples"]:
        public = sample["public_https"]
        state = public["state"]
        if state in ("dns_failed", "proxy_dns_failed"):
            findings.append("Name resolution failed. Check your DNS and proxy settings.")
        elif state in ("tls_failed", "certificate_failed", "certificate_store_failed"):
            findings.append("TLS verification failed. Check your clock and certificate trust.")
        elif state == "curl_unavailable":
            findings.append("Install curl to check public HTTPS timing.")
        elif state != "ready":
            findings.append("Public HTTPS failed. Check your network and the Fleet status page.")
        elif sample["configured_route"]["state"] != "ready":
            findings.append("HTTPS worked but route readiness failed. Check your slot and pairing.")
    for probe in report["uploads"]:
        if probe["state"] == "ready":
            continue
        status = probe.get("http_status")
        if status in (401, 403):
            findings.append("The gateway rejected access. Check your endpoint and selected slot.")
        elif status == 404:
            findings.append("The gateway lacks the diagnostic endpoint. Check its server version.")
        elif status in (429, 503):
            findings.append("The gateway reported limited capacity. Retry the diagnostic later.")
        elif status == 408:
            findings.append("The gateway timed out reading the upload. Check upstream bandwidth "
                            "and compare runs on your usual and VPN routes if permitted.")
        elif probe["stage"] == "stream":
            findings.append("The test stream was incomplete or invalid. Check proxy buffering "
                            "and connection drops.")
        elif probe["stage"] == "route":
            findings.append("The configured gateway could not be verified. Check ccfleet status.")
        elif probe["paced"] and report["uploads"][0]["state"] == "ready":
            findings.append("The short upload passed but the long upload failed. Check gateway "
                            "and proxy timeouts, especially near 30 seconds.")
        else:
            findings.append("The upload or its reply failed. Check the network and gateway logs "
                            "at the UTC time in the report.")
    if any(p.get("event_gap_ms", 250) < 50 for p in report["uploads"]):
        findings.append("Both stream events arrived together. A proxy may be buffering "
                        "streaming responses.")
    if report.get("interrupted"):
        findings.append("Interrupted. Run ccfleet diagnose again for the remaining checks.")
    return list(dict.fromkeys(findings))


def diagnose(args, client, version, callbacks, upload, root):
    """Combine existing redacted checks with an authenticated synthetic transport test."""
    stream = sys.stderr if args.json else sys.stdout

    def say(message):
        print(message, file=stream, flush=True)

    is_doctor = args.command == "doctor"
    destination = None
    if args.export:
        destination = Path(args.export).expanduser()
    elif not is_doctor:
        # mkdir(parents=True) would create a new credential root with the default
        # umask, causing the client's owner-only profile checks to fail.
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder = root / "diagnostics"
        for directory in (root, folder):
            if directory == folder:
                directory.mkdir(mode=0o700, exist_ok=True)
            info = directory.lstat()
            if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o077):
                raise ExperienceError("Fleet directories must be private and user-owned. "
                                      "Use --export FILE to save the report elsewhere.")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        destination = folder / f"ccfleet-diagnose-{stamp}.json"
    if destination is not None and (destination.exists() or destination.is_symlink()):
        raise ExperienceError("choose a new report filename; existing files are never replaced")
    report = {"schema": 1, "scope": "ccfleet_diagnose", "client_version": version,
              "started_utc": utc_now(), "model_requests": 0, "samples": [], "uploads": [],
              "selection": "explicit_slot" if args.slot else "client_default",
              "quick": args.quick, "interrupted": False}
    say(f"CCFleet {version} · Checking local Claude and your selected route. No model calls.")
    local = {"kind": "doctor", "checks": [], "privacy": [], "ok": False}
    try:
        local = safe_report(doctor(callbacks, slot=args.slot,
                                   privacy=getattr(args, "privacy", False)))
        say(render_report(local))
        for index in range(3):
            public = timed(public_probe)
            route = timed(route_probe, client, args.slot)
            report["samples"].append({"public_https": public, "configured_route": route})
            say(f"{index+1}/3  {public['at_utc']}  HTTPS {public['state']} "
                f"({public['elapsed_ms']} ms)  Route {route['state']} ({route['elapsed_ms']} ms)")
            if index < 2:
                time.sleep(1)
        if local.get("transport") == "gateway":
            for paced in ([False] if args.quick else [False, True]):
                label = "32-second paced upload" if paced else "Standard upload"
                say(f"{label} · Sending 1 MiB of synthetic data and checking two stream events…")
                probe = timed(upload, args.slot, paced)
                report["uploads"].append(probe)
                status = f" HTTP {probe['http_status']}" if "http_status" in probe else ""
                say(f"{probe['at_utc']}  {probe['stage']}  {probe['state']}{status} "
                    f"({probe['elapsed_ms']} ms)")
                if "first_event_ms" in probe:
                    say(f"  First stream event {_ms(probe['first_event_ms'])} from upload start"
                        f" · Event gap {_ms(probe.get('event_gap_ms'))}")
                if probe["state"] != "ready":
                    break
        else:
            say("Gateway checks skipped. No HTTPS gateway route was selected.")
    except KeyboardInterrupt:
        report["interrupted"] = True
    report["finished_utc"] = utc_now()
    if is_doctor:
        report.update(local)  # Preserve doctor's top-level local checks and privacy fields.
    else:
        report["local"] = local
    latency = report["latency"] = _latency(report["samples"])
    https = latency["public_https_median_ms"]
    say(f"Public HTTPS latency ({latency['https_ready']}/3 ready, median from request start)\n"
        f"  DNS {_ms(https['dns_done_ms'])} · TCP {_ms(https['tcp_connected_ms'])} · "
        f"TLS {_ms(https['tls_ready_ms'])} · First byte {_ms(https['first_byte_ms'])} · "
        f"Total {_ms(https['total_ms'])}")
    say(f"Selected route readiness check ({latency['route_ready']}/3 ready, median) "
        f"{_ms(latency['route_check_median_ms'])}")
    report["findings"] = _diagnosis(report, local)
    report["ok"] = (not report["interrupted"] and local.get("ok") is True
                    and len(report["samples"]) == 3
                    and all(row[k]["state"] == "ready" for row in report["samples"]
                            for k in ("public_https", "configured_route"))
                    and all(row["state"] == "ready" for row in report["uploads"]))
    if not report["ok"] and not report["findings"]:
        report["findings"].append("Check the failed local or route checks above and run again.")
    say("All attempted checks passed." if report["ok"] else "Some checks failed or did not finish.")
    for finding in report["findings"]:
        say("• " + finding)
    say("These checks cover this window only. They do not test model generation.")
    if destination is not None:
        try:
            write_report(report, destination)
        except OSError:
            print("Could not save the report. Use --export with a new writable path.",
                  file=sys.stderr)
            return 2
        if is_doctor:
            say("Private report saved.")
        else:
            say(f"Private report saved to {destination}. Review before sharing.")
    if args.json:
        print(json.dumps(report, allow_nan=False, sort_keys=True))
    return 130 if report["interrupted"] else int(not report["ok"])
