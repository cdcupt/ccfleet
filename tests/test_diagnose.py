"""The full command uses synthetic data and reports only closed observations."""
import http.server
import json
import runpy
import stat
import threading
from pathlib import Path

import pytest

from ccfleet_agent import client_experience as ux

CLI = Path(__file__).resolve().parents[1] / "laptop/ccfleet"
PRIVATE = "private-slot-name"


@pytest.fixture
def cli(monkeypatch, tmp_path):
    scope = runpy.run_path(str(CLI))["main"].__globals__
    monkeypatch.setitem(scope, "client_experience", lambda: ux)
    monkeypatch.setitem(scope, "home", lambda: tmp_path)
    monkeypatch.setitem(scope, "experience_callbacks", dict)
    monkeypatch.setattr(ux.time, "sleep", lambda _: None)
    monkeypatch.setattr(ux, "public_probe", lambda: {"state": "ready"})
    monkeypatch.setattr(ux, "route_probe", lambda *a: {"state": "ready", "transport": "gateway"})
    monkeypatch.setattr(ux, "doctor", lambda *a, **kw: {
        "kind": "doctor", "transport": "gateway", "checks": [{"code": "gateway_ready"}],
        "secret": PRIVATE})
    return scope


@pytest.mark.parametrize("mode", ["ok", "truncated", "redirect", "denied"])
def test_upload_path_and_stream(cli, monkeypatch, mode):
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            seen.append((self.path, self.headers["Authorization"], self.headers["X-CCFleet-Slot"],
                         self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response({"redirect": 307, "denied": 403}.get(mode, 200))
            self.send_header("Content-Type", "text/event-stream")
            if mode == "redirect":
                self.send_header("Location", "/v1/messages")
            self.end_headers()
            self.wfile.write(b"event: upload\ndata: 1048576\n\n")
            if mode != "truncated":
                self.wfile.write(b"event: complete\ndata: ok\n\n")

    with http.server.HTTPServer(("127.0.0.1", 0), Handler) as server:
        profile = {"base_url": f"http://127.0.0.1:{server.server_port}", "secret": PRIVATE}
        monkeypatch.setitem(cli, "local_route", lambda *a, **k: {
            "gateway": profile, "slot_id": PRIVATE})
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            result = cli["diagnostic_upload"](PRIVATE, True)
        finally:
            server.shutdown()
            worker.join(timeout=2)
    assert seen == [("/api/gateway/diagnose", "Bearer " + PRIVATE, PRIVATE, b"x" * 1048576)]
    assert result["state"] == {"ok": "ready", "truncated": "incomplete_stream",
                               "redirect": "http_error", "denied": "http_error"}[mode]
    assert result["sent_bytes"] == 1048576
    assert PRIVATE not in json.dumps(result)


def test_one_command_explains_long_upload_and_keeps_report_private(cli, monkeypatch,
                                                                  tmp_path, capsys):
    def probe(slot, paced):
        assert slot == PRIVATE
        return {"state": "connection_lost" if paced else "ready", "stage": "upload",
                "paced": paced}

    monkeypatch.setitem(cli, "diagnostic_upload", probe)
    assert cli["main"](["diagnose", "--json", "--slot", PRIVATE]) == 1
    report = json.loads(capsys.readouterr().out)
    assert "long upload failed" in report["findings"][0]
    assert len(report["samples"]) == 3 and len(report["uploads"]) == 2
    assert report["model_requests"] == 0 and not report["ok"]
    saved, = (tmp_path / "diagnostics").iterdir()
    assert json.loads(saved.read_text()) == report and PRIVATE not in saved.read_text()
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    assert cli["main"](["diagnose", "--export", str(saved)]) == 2
    assert json.loads(saved.read_text()) == report


def test_quick_and_interrupted_checks(cli, monkeypatch, tmp_path):
    def quick(slot, paced):
        assert not paced
        return {"state": "ready", "stage": "complete", "paced": False}
    monkeypatch.setitem(cli, "diagnostic_upload", quick)
    assert cli["main"](["diagnose", "--quick"]) == 0

    def cancel(*args):
        raise KeyboardInterrupt
    monkeypatch.setitem(cli, "diagnostic_upload", cancel)
    report = tmp_path / "partial.json"
    assert cli["main"](["diagnose", "--export", str(report)]) == 130
    assert json.loads(report.read_text())["interrupted"]


def test_doctor_measures_latency_uploads_and_streams_by_default(cli, monkeypatch, tmp_path, capsys):
    samples = iter([80, 10, 30])
    monkeypatch.setattr(ux, "public_probe", lambda: {"state": "ready", "total_ms": next(samples)})
    probes = []

    def upload(slot, paced):
        assert slot == PRIVATE
        probes.append(paced)
        return {"state": "ready", "stage": "complete", "paced": paced,
                "first_event_ms": 120, "event_gap_ms": 250}

    monkeypatch.setitem(cli, "diagnostic_upload", upload)
    assert cli["main"](["doctor", "--json", "--slot", PRIVATE]) == 0
    output = capsys.readouterr()
    data = json.loads(output.out)
    assert data["kind"] == "doctor" and data["ok"] and data["transport"] == "gateway"
    assert data["latency"]["public_https_median_ms"] == {
        **dict.fromkeys(ux.MILESTONES), "total_ms": 30}
    assert data["latency"]["route_ready"] == 3 and data["latency"]["route_check_median_ms"] >= 0
    assert probes == [False, True] and data["model_requests"] == 0
    assert "Total 30 ms" in output.err and "First stream event 120 ms" in output.err
    assert PRIVATE not in output.out + output.err and not list(tmp_path.iterdir())


def test_doctor_quick_excludes_failed_probes_from_latency(cli, monkeypatch, capsys):
    samples = iter([{"state": "timeout", "total_ms": 8000},
                    {"state": "ready", "total_ms": 10}, {"state": "ready", "total_ms": 20}])
    monkeypatch.setattr(ux, "public_probe", lambda: next(samples))
    monkeypatch.setattr(ux, "route_probe", lambda *a: {"state": "failed"})

    def upload(slot, paced):
        assert not paced
        return {"state": "http_error", "stage": "response", "http_status": 408, "paced": paced}

    monkeypatch.setitem(cli, "diagnostic_upload", upload)
    assert cli["main"](["doctor", "--quick", "--json"]) == 1
    output = capsys.readouterr()
    report = json.loads(output.out)
    assert report["latency"]["public_https_median_ms"]["total_ms"] == 15
    assert report["latency"]["https_ready"] == 2 and report["latency"]["route_check_median_ms"] is None
    assert len(report["uploads"]) == 1 and report["uploads"][0]["http_status"] == 408
    assert "0/3 ready, median) unavailable" in output.err
    assert "timed out reading the upload" in output.err


def test_bridge_and_intermittent_failure(cli, monkeypatch, tmp_path):
    monkeypatch.setattr(ux, "doctor", lambda *a, **kw: {
        "kind": "doctor", "checks": [{"code": "relay_ready"}]})
    monkeypatch.setitem(cli, "diagnostic_upload", lambda *a: pytest.fail("unexpected upload"))
    samples = iter(["dns_failed", "ready", "ready"])
    monkeypatch.setattr(ux, "public_probe", lambda: {"state": next(samples)})
    report = tmp_path / "network.json"
    assert cli["main"](["diagnose", "--export", str(report)]) == 1
    result = json.loads(report.read_text())
    assert not result["uploads"] and "DNS" in result["findings"][0]


def test_first_run_private_root_and_report_directory(cli, monkeypatch, tmp_path):
    root = tmp_path / "new" / "ccfleet"
    monkeypatch.setitem(cli, "home", lambda: root)
    monkeypatch.setattr(ux, "doctor", lambda *a, **kw: {
        "kind": "doctor", "checks": [{"code": "pairing_missing"}]})
    assert cli["main"](["diagnose"]) == 1
    for path in (root, root / "diagnostics"):
        assert stat.S_IMODE(path.stat().st_mode) == 0o700
    assert cli["load_gateway"]() is None
    assert cli["main"](["diagnose", "--quick"]) == 1
    assert len(list((root / "diagnostics").iterdir())) == 2


def test_refuses_redirected_report_directory(cli, tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir(mode=0o700)
    (tmp_path / "diagnostics").symlink_to(other)
    assert cli["main"](["diagnose"]) == 2
    assert not list(other.iterdir())
