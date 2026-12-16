"""Gemini maintenance stays inside the authorized Fleet boundary, including cold starts."""

import hashlib
import io
import json
import runpy
import sys
from pathlib import Path

import pytest

from ccfleet_agent import client_experience as ux
from ccfleet_agent import gemini_distribution as dist

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = b"public-release-fixture"
SUM = hashlib.sha512(ARCHIVE).hexdigest()
MANIFEST = {
    "version": "1.5.14",
    "url": "https://storage.googleapis.com/antigravity-public/"
    "antigravity-cli/1.5.14/darwin-arm/cli.tar.gz",
    "sha512": SUM,
}


def invoke(home, fields, authorize=lambda: True):
    data = io.BytesIO(json.dumps({"v": 1, **fields}).encode() + b"\n")
    out = io.BytesIO()
    return dist.serve(data, out, home, authorize), out.getvalue()


def test_slot_is_fixed_release_source_and_caches_verified_archives(tmp_path, monkeypatch):
    (tmp_path / ".config/ccfleet/private-owner").mkdir(parents=True)
    urls = []

    def fetch(url, dest, limit, timeout):
        urls.append(url)
        dest.write_bytes(ARCHIVE if url == MANIFEST["url"] else json.dumps(MANIFEST).encode())

    monkeypatch.setattr(dist, "_fetch", fetch)
    status, data = invoke(tmp_path, {"op": "helper"})
    assert status == 0 and data == (ROOT / "ccfleet_agent/gemini_preview.py").read_bytes()
    assert not urls
    status, data = invoke(tmp_path, {"op": "manifest", "arch": "arm64"})
    assert json.loads(data) == {"arch": "arm64", "version": "1.5.14", "sha512": SUM}
    assert urls == [dist.BASE + "darwin_arm64.json"]
    q = {"op": "archive", "arch": "arm64", "sha512": SUM}
    assert invoke(tmp_path, q) == (0, ARCHIVE)
    assert invoke(tmp_path, q) == (0, ARCHIVE)
    assert urls.count(MANIFEST["url"]) == 1
    assert invoke(tmp_path, {**q, "sha512": "a" * 128}) == (2, b"")


@pytest.mark.parametrize(
    "q",
    [
        {"op": "manifest", "arch": "arm64", "url": "https://other.invalid"},
        {"op": "helper", "token": "synthetic"},
        {"op": "editor-client", "path": "/tmp/other"},
        {"op": "workspace-tools", "arch": "arm64"},
        {"op": "../../unknown"},
        {"op": []},
        {"op": "manifest", "arch": "linux"},
        {"op": "archive", "arch": "amd64", "sha512": "bad"},
    ],
)
def test_rejects_unrecognized_input_before_any_fetch(q, tmp_path, monkeypatch):
    monkeypatch.setattr(dist, "_fetch", lambda *_: pytest.fail("unexpected network"))
    assert invoke(tmp_path, q) == (2, b"")
    assert invoke(tmp_path, {"op": "helper"}, lambda: False) == (2, b"")


def test_slot_refuses_changed_origin_bad_payload_and_revoked_grant(tmp_path, monkeypatch):
    (tmp_path / ".config/ccfleet/private-owner").mkdir(parents=True)
    manifest = {**MANIFEST, "url": "https://unrelated.invalid/archive.tar.gz"}

    def fetch(url, dest, *rest):
        dest.write_bytes(b"wrong" if url == MANIFEST["url"] else json.dumps(manifest).encode())

    monkeypatch.setattr(dist, "_fetch", fetch)
    with pytest.raises(ValueError, match="unrecognized"):
        invoke(tmp_path, {"op": "manifest", "arch": "arm64"})
    manifest.update(MANIFEST)
    with pytest.raises(ValueError, match="verification"):
        invoke(tmp_path, {"op": "archive", "arch": "arm64", "sha512": SUM})
    lease = iter((True, False))
    assert invoke(tmp_path, {"op": "manifest", "arch": "amd64"}, lambda: next(lease)) == (2, b"")


def test_bounded_slot_transport(tmp_path):
    dest = tmp_path / "release"
    code = "import json,sys; q=json.load(sys.stdin); print(q['op'])"
    ux.slot_artifact([sys.executable, "-I", "-c", code], {"op": "manifest"}, dest, 32, 5)
    assert dest.read_text().strip() == "manifest"
    with pytest.raises(ValueError, match="oversized"):
        ux.slot_artifact([sys.executable, "-I", "-c", code], {"op": "manifest"}, dest, 2, 5)


def test_source_and_pairing_fail_closed(tmp_path, monkeypatch):
    cli = runpy.run_path(str(ROOT / "laptop/ccfleet"))
    scope = cli["preview_helper"].__globals__
    from ccfleet_agent import client_release

    def absent(*_):
        raise cli["CliError"]("missing")

    monkeypatch.setenv("CCFLEET_HOME", str(tmp_path.resolve()))
    monkeypatch.setitem(scope, "packaged_helper", absent)
    monkeypatch.setitem(scope, "client_release", lambda: client_release)
    monkeypatch.setitem(scope, "client_experience", lambda: ux)
    monkeypatch.setattr(client_release, "download", lambda *_: pytest.fail("external download"))

    def wrong(command, request, dest, *rest):
        dest.write_bytes(b"wrong")

    monkeypatch.setattr(ux, "slot_artifact", wrong)
    with pytest.raises(cli["CliError"], match="checksum"):
        cli["preview_helper"](["paired-slot"])
    calls = []

    def good(command, request, dest, *rest):
        calls.append(request)
        dest.write_bytes((ROOT / "ccfleet_agent/gemini_preview.py").read_bytes())

    monkeypatch.setattr(ux, "slot_artifact", good)
    for _ in range(2):
        assert callable(cli["preview_helper"](["paired-slot"]).run)
    assert calls == [{"op": "helper"}]
    with pytest.raises(cli["CliError"], match="ccfleet.io"):
        cli["api_json"]("https://other.invalid/api/cli/register", "x", {}, fleet_only=True)
    monkeypatch.setitem(scope, "open_websocket", lambda *_: pytest.fail("outside Fleet"))
    with pytest.raises(cli["CliError"], match="ccfleet.io"):
        cli["proxy"](
            {"server": "https://ccfleet.io", "endpoint": "wss://other.invalid"}, fleet_only=True
        )


@pytest.mark.parametrize("installed", [True, False])
def test_client_always_checks_slot_and_never_runs_vendor_updater(tmp_path, monkeypatch, installed):
    home = tmp_path / "home"
    home.mkdir()
    state = home / "config"
    target = home / ".local/bin/agy"
    target.parent.mkdir(parents=True)
    calls = []
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(ux.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(ux, "_vendor_download", lambda *_: pytest.fail("direct download"))
    monkeypatch.setattr(ux, "_installed_agent_version", lambda *_: pytest.fail("unsandboxed probe"))
    monkeypatch.setattr(ux, "_google_version", lambda *_: (1, 5, 14))

    def transfer(command, q, dest, *rest):
        assert command == ["paired-slot"]
        calls.append(q["op"])
        dest.write_bytes(
            json.dumps({"version": "1.5.14", "arch": "arm64", "sha512": SUM}).encode()
            if q["op"] == "manifest"
            else ARCHIVE
        )

    def install(archive, digest, path, version, stage, replaced):
        assert digest == SUM and archive.read_bytes() == ARCHIVE
        path.write_bytes(ARCHIVE)

    monkeypatch.setattr(ux, "slot_artifact", transfer)
    monkeypatch.setattr(ux, "_install_google", install)
    if installed:
        target.write_bytes(ARCHIVE)
    for _ in range(2):
        path = ux.prepare_agent(
            "agy",
            state,
            lambda: str(target) if target.exists() else None,
            slot_command=["paired-slot"],
        )
        assert Path(path) == target
    assert calls == (["manifest", "manifest"] if installed else ["manifest", "archive", "manifest"])
    with pytest.raises(ux.ExperienceError, match="paired"):
        ux.prepare_agent("agy", state, lambda: None)


@pytest.mark.skipif(sys.platform != "darwin", reason="Apple sandbox")
def test_offline_version_probe_blocks_network_and_uses_temporary_home(tmp_path, monkeypatch):
    # A local fixture executable observes the same sandbox and environment as the real version probe.
    stage = tmp_path / "stage"
    stage.mkdir()
    spy = tmp_path / "spy"
    spy.write_text(
        "#!/usr/bin/python3\nimport os,socket\ns=socket.socket()\n"
        "try: s.bind(('127.0.0.1',0))\nexcept PermissionError: pass\n"
        "else: raise SystemExit(9)\nassert os.environ['HOME']==os.getcwd()\nprint('1.2.3')\n"
    )
    spy.chmod(0o700)
    monkeypatch.setattr(ux, "_verify_google_binary", lambda _: None)
    assert ux._google_version(spy, stage) == (1, 2, 3)

@pytest.mark.parametrize("op", ["workspace-tools", "editor-client"])
def test_approved_slot_distributes_all_signed_editor_generations(tmp_path, monkeypatch, op):
    versions = [version for version, _, _ in dist.EDITOR_HISTORY] + [dist.EDITOR_VERSION]
    generations = [(version + " " + op).encode("ascii") for version in versions]
    pins = [hashlib.sha256(component).hexdigest() for component in generations]
    name = dist.EDITOR_FILES[op]
    history = [(v, revision, {op: pin}) for (v, revision, _), pin in zip(dist.EDITOR_HISTORY, pins)]
    monkeypatch.setattr(dist, "EDITOR_HISTORY", history)
    monkeypatch.setattr(dist, "__file__", str(tmp_path / "gemini_distribution.py"))
    monkeypatch.setattr(dist, "_fetch", lambda *_: pytest.fail("unexpected upstream request"))
    for component, version in zip(generations, versions):
        (tmp_path / dist.editor_snapshot(name, version)).write_bytes(component)
    assert invoke(tmp_path, {"op": op}) == (0, generations[0])
    for pin, expected in zip(pins, generations):
        fields = {"op": op, "sha256": pin}
        assert invoke(tmp_path, fields) == (0, expected)
        assert invoke(tmp_path, fields, lambda: False) == (2, b"")
        authorized = iter([True, False])
        assert invoke(tmp_path, fields, authorized.__next__) == (2, b"")
    for digest in ("0" * 64, "../path", None):
        assert invoke(tmp_path, {"op": op, "sha256": digest}) == (2, b"")
    assert invoke(tmp_path, {"op": op, "sha256": pins[-1], "path": "another.py"}) == (2, b"")
    snapshot = tmp_path / dist.editor_snapshot(name)
    snapshot.unlink()
    snapshot.symlink_to(tmp_path / name)
    assert invoke(tmp_path, {"op": op, "sha256": pins[-1]}) == (2, b"")
    (tmp_path / name).write_bytes(generations[-1])
    assert invoke(tmp_path, {"op": op}) == (2, b"")


@pytest.mark.parametrize("version", ["0.2.18", "0.2.20", "0.2.21"])
def test_acp_component_requires_its_own_signed_digest(tmp_path, monkeypatch, version):
    op = "acp-client"
    name = dist.EDITOR_FILES[op]
    content = b"verified T3 helper fixture"
    pin = hashlib.sha256(content).hexdigest()
    monkeypatch.setattr(dist, "__file__", str(tmp_path / "gemini_distribution.py"))
    monkeypatch.setattr(dist, "_fetch", lambda *_: pytest.fail("unexpected network request"))
    # Installed clients fetch their own ACP helper by its signed digest.
    old_pins = next(pins for v, _, pins in dist.EDITOR_HISTORY if v == version)
    assert old_pins[op] != pin
    old = b"earlier T3 helper fixture"
    old_pin = hashlib.sha256(old).hexdigest()
    history = [(v, revision, {**pins, op: old_pin} if v == version else pins)
               for v, revision, pins in dist.EDITOR_HISTORY]
    monkeypatch.setattr(dist, "EDITOR_HISTORY", history)
    (tmp_path / dist.editor_snapshot(name, version)).write_bytes(old)
    (tmp_path / dist.editor_snapshot(name)).write_bytes(content)
    assert invoke(tmp_path, {"op": op, "sha256": pin}) == (0, content)
    assert invoke(tmp_path, {"op": op, "sha256": old_pin}) == (0, old)
    for request in ({"op": op}, {"op": op, "sha256": "0" * 64},
                    {"op": op, "sha256": pin, "path": name},
                    {"op": "editor-client", "sha256": pin}):
        assert invoke(tmp_path, request) == (2, b"")
    assert invoke(tmp_path, {"op": op, "sha256": pin}, iter([True, False]).__next__) == (2, b"")


@pytest.mark.parametrize("accept", [False, True])
def test_only_explicit_approval_downloads_an_agy_update(tmp_path, monkeypatch, accept):
    state = tmp_path / "fleet"
    vendor = tmp_path / "external" / "agy"
    vendor.parent.mkdir()
    vendor.write_bytes(b"existing package-manager binary")
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(ux, "_google_manifest", lambda *_: {"arch":"arm64","version":"2.0.0","sha512":SUM})
    monkeypatch.setattr(ux, "_google_version", lambda *_: (1, 0, 0))
    prompts, actions = [], []
    monkeypatch.setattr(ux, "_confirm_agent_update", lambda *args: (prompts.append(args), accept)[1])
    def transfer(command, request, dest, *_):
        actions.append(request["op"])
        dest.write_bytes(ARCHIVE)
    monkeypatch.setattr(ux, "slot_artifact", transfer)
    def install(archive, digest, target, version, stage, replaced):
        assert target == state / "runtime/agy" and replaced is None and version == (2,0,0)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(archive.read_bytes())
    monkeypatch.setattr(ux, "_install_google", install)
    path = ux.prepare_agent("agy", state, lambda: str(vendor), slot_command=["paired-slot"])
    assert prompts == [("agy", (1,0,0), "2.0.0")]
    assert actions == (["archive"] if accept else [])
    assert path == str(state / "runtime/agy" if accept else vendor)
    assert vendor.read_bytes() == b"existing package-manager binary"


@pytest.mark.parametrize("existing", ["external", "default", "default-link"])
def test_unverified_agy_is_preserved_and_managed_binary_reused(tmp_path, monkeypatch, existing):
    home = tmp_path / "home"
    state = home / "fleet"
    managed = state / "runtime/agy"
    default = home / ".local/bin/agy"
    default.parent.mkdir(parents=True)
    external = home / "unrelated"
    external.write_bytes(b"unrelated executable")
    if existing == "default-link":
        default.symlink_to(external)
    elif existing == "default":
        default.write_bytes(external.read_bytes())
    path = external if existing == "external" else default
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(ux, "_google_manifest", lambda *_: {"arch":"arm64","version":"2.0.0","sha512":SUM})
    def version(candidate, stage):
        if candidate == managed:
            return (2, 0, 0)
        raise ux.subprocess.CalledProcessError(1, ["codesign"])
    monkeypatch.setattr(ux, "_google_version", version)
    actions = []
    def transfer(command, request, dest, *_):
        actions.append(request["op"])
        dest.write_bytes(ARCHIVE)
    def install(archive, digest, target, version, stage, replaced):
        assert target == managed and replaced is None
        target.parent.mkdir(parents=True)
        target.write_bytes(archive.read_bytes())
    monkeypatch.setattr(ux, "slot_artifact", transfer)
    monkeypatch.setattr(ux, "_install_google", install)
    for _ in range(2):
        assert ux.prepare_agent("agy", state, lambda: str(path), slot_command=["slot"]) == str(managed)
    assert actions == ["archive"]
    assert path.read_bytes() == external.read_bytes() == b"unrelated executable"
    assert default.is_symlink() == (existing == "default-link")


def test_bad_download_is_never_treated_as_an_existing_candidate(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(ux, "_google_manifest", lambda *_: {"arch":"arm64","version":"2.0.0","sha512":SUM})
    monkeypatch.setattr(ux, "slot_artifact", lambda _, q, dest, *_args: dest.write_bytes(ARCHIVE))
    def reject(*args):
        raise ux.subprocess.CalledProcessError(1, ["codesign", "private-path"])
    monkeypatch.setattr(ux, "_install_google", reject)
    with pytest.raises(ux.ExperienceError, match="signature") as error:
        ux.prepare_agent("agy", tmp_path / "config", lambda: None, slot_command=["slot"])
    assert "private-path" not in str(error.value)
    assert not (tmp_path / ".local/bin/agy").exists()
