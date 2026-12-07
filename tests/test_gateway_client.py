"""Direct HTTPS native launches and endpoint keys use private, bounded local storage."""
from __future__ import annotations

import json
import os
import runpy
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SECRET = "ccf_api_" + "x" * 43


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CCFLEET_HOME", str(tmp_path / "ccfleet"))
    loaded = runpy.run_path(str(ROOT / "laptop/ccfleet"))
    scope = loaded["cmd_local"].__globals__
    monkeypatch.setitem(scope, "prepare_agent", lambda name, **kw: scope["find_local_claude"]())
    device = {"device_id": "device", "device_token": "synthetic-device-token",
              "server": "https://fleet.invalid", "slot_id": "slot-one", "slot_name": "one"}
    loaded["save_config"]({"devices": {"device": device}, "active": "device"})
    monkeypatch.setitem(scope, "find_local_claude", lambda: "/synthetic/claude")
    monkeypatch.setitem(scope, "check_managed_route", lambda: None)
    monkeypatch.setitem(scope, "retire_live_grants", lambda *a, **kw: None)
    monkeypatch.setitem(scope, "inference_client", lambda: pytest.fail("SSH bridge helper loaded"))
    monkeypatch.setitem(scope, "check_inference", lambda *a, **kw: pytest.fail("laptop SSH opened"))
    calls = []
    def launch(command, **kwargs):
        path = Path(command[command.index("--settings") + 1])
        calls.append((command, kwargs, path, json.loads(path.read_text()), path.stat().st_mode & 0o777))
        return 0
    monkeypatch.setattr(loaded["subprocess"], "call", launch)
    return SimpleNamespace(loaded=loaded, scope=scope, device=device, calls=calls, project=tmp_path)


def profile(client, **changes):
    value = {"version": 1, "device_id": "device", "base_url": "https://fleet.invalid",
             "secret": SECRET, "key_id": "gsynthetic", "slot_ids": ["slot-one", "slot-two"],
             "mode": "sticky", **changes}
    client.loaded["save_gateway"](value)
    return value


def status(client, monkeypatch, **changes):
    calls = []
    def api(url, token, *a, **kw):
        calls.append((url, token, kw))
        return {"ready": True, "mode": "sticky", **changes}
    monkeypatch.setitem(client.scope, "api_json", api)
    return calls


def invoke(client, *flags):
    return client.loaded["main"](["claude", "--project", str(client.project), *flags])


def test_gateway_launch_uses_remote_https_no_bridge_and_removes_secret_settings(client, monkeypatch, capsys):
    profile(client)
    rpc = status(client, monkeypatch)
    assert invoke(client) == 0
    command, kwargs, path, settings, mode = client.calls[0]
    assert rpc == [("https://fleet.invalid/api/gateway/status", SECRET, {"method": "GET"})]
    assert mode == 0o600 and not path.exists()
    assert settings["env"]["ANTHROPIC_BASE_URL"] == "https://fleet.invalid"
    assert settings["env"]["ANTHROPIC_AUTH_TOKEN"] == SECRET
    assert settings["env"]["ANTHROPIC_CUSTOM_HEADERS"] == ""
    assert SECRET not in " ".join(command)
    captured = capsys.readouterr()
    assert SECRET not in captured.out + captured.err
    assert "HTTPS gateway" in captured.err


def test_explicit_slot_pins_header_without_cross_account_fallback(client, monkeypatch):
    profile(client)
    rpc = status(client, monkeypatch)
    assert invoke(client, "--slot", "one") == 0
    assert rpc[0][0] == "https://fleet.invalid/api/gateway/status"
    assert rpc[-1][0].endswith("?slot=slot-one")
    assert client.calls[0][3]["env"]["ANTHROPIC_CUSTOM_HEADERS"] == "X-CCFleet-Slot: slot-one"


def test_gateway_readiness_failure_starts_no_claude_no_bridge(client, monkeypatch, capsys):
    profile(client)
    status(client, monkeypatch, ready=False)
    assert invoke(client) == 2
    assert not client.calls
    assert "No model request or bridge fallback" in capsys.readouterr().err


def test_gateway_error_body_cannot_leak_key_to_terminal(client, monkeypatch, capsys):
    profile(client)
    def api(*a, **kw):
        raise client.loaded["CliError"]("server reflected " + SECRET, status=403)
    monkeypatch.setitem(client.scope, "api_json", api)
    assert invoke(client) == 2
    assert SECRET not in capsys.readouterr().err


def test_gateway_without_profile_requires_explicit_setup(client, capsys):
    assert invoke(client, "--transport", "gateway") == 2
    assert "ccfleet gateway setup" in capsys.readouterr().err
    assert not client.calls


def test_profile_is_separate_private_and_roundtrips(client):
    saved = profile(client)
    path = client.loaded["home"]() / "gateway.json"
    assert path.stat().st_mode & 0o777 == 0o600
    assert client.loaded["load_gateway"]() == saved
    assert SECRET not in client.loaded["config_path"]().read_text()


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "fifo", "public"])
def test_unsafe_gateway_file_rejected(client, kind, tmp_path):
    profile(client)
    path = client.loaded["home"]() / "gateway.json"
    if kind == "public":
        path.chmod(0o644)
    else:
        original = tmp_path / "original"
        path.rename(original)
        if kind == "symlink":
            path.symlink_to(original)
        elif kind == "hardlink":
            os.link(original, path)
        else:
            os.mkfifo(path, 0o600)
    with pytest.raises(client.loaded["CliError"]):
        client.loaded["load_gateway"]()


def test_gateway_save_rejects_symlink_directory_without_changing_target(client, tmp_path, monkeypatch):
    value = profile(client)
    target = tmp_path / "target"
    target.mkdir(mode=0o755)
    alias = tmp_path / "alias"
    alias.symlink_to(target, target_is_directory=True)
    monkeypatch.setenv("CCFLEET_HOME", str(alias))
    with pytest.raises(client.loaded["CliError"]):
        client.loaded["save_gateway"](value)
    assert target.stat().st_mode & 0o777 == 0o755 and not list(target.iterdir())


@pytest.mark.parametrize("url", ["http://evil.invalid", "https://user:secret@fleet.invalid",
                                 "https://fleet.invalid/path", "https://fleet.invalid?token=x",
                                 "https://fleet.invalid/#fragment", "https://fleet.invalid:bad"])
def test_gateway_url_refuses_credential_unsafe_destinations(client, url):
    with pytest.raises(client.loaded["CliError"]):
        profile(client, base_url=url)


def test_setup_selects_only_own_slots_in_user_order_and_never_prints_key(client, monkeypatch, capsys):
    calls = []
    def api(url, token, payload=None, method="POST", **kwargs):
        calls.append((url, token, payload, method))
        if url.endswith("/api/gateway/status"):
            return {"ready": True}
        if url.endswith("/options"):
            return {"available": True, "base_url": "https://fleet.invalid",
                    "slots": [{"id": "slot-one", "name": "one"}, {"id": "slot-two", "name": "two"}]}
        return {"base_url": "https://fleet.invalid", "secret": SECRET,
                "key": {"id": "gsynthetic", "slot_ids": payload["slot_ids"], "mode": payload["mode"]}}
    monkeypatch.setitem(client.scope, "api_json", api)
    assert client.loaded["main"](["gateway", "setup", "--slots", "two", "one", "--routing", "priority"]) == 0
    assert calls[1][2]["slot_ids"] == ["slot-two", "slot-one"]
    assert client.loaded["load_gateway"]()["mode"] == "priority"
    output = capsys.readouterr()
    assert SECRET not in output.out + output.err
    assert "no local HTTP listener" in output.out


def test_bad_slot_choice_never_enrolls(client, monkeypatch):
    calls = []
    def api(url, token, *a, **kw):
        calls.append(url)
        return {"available": True, "base_url": "https://fleet.invalid",
                "slots": [{"id": "slot-one", "name": "one"}]}
    monkeypatch.setitem(client.scope, "api_json", api)
    assert client.loaded["main"](["gateway", "setup", "--slots", "somebody-elses-slot"]) == 2
    assert len(calls) == 1 and client.loaded["load_gateway"]() is None


def test_pin_an_owned_endpoint_slot_without_pairing_ssh_to_it(client, monkeypatch):
    profile(client)
    rpc = status(client, monkeypatch, slots=[{"id": "slot-two", "name": "two", "ready": True},
                                            {"id": "slot-one", "name": "one", "ready": False}])
    assert invoke(client, "--slot", "two") == 0
    assert rpc[-1][0].endswith("?slot=slot-two")
    assert client.calls[0][3]["env"]["ANTHROPIC_CUSTOM_HEADERS"] == "X-CCFleet-Slot: slot-two"


def test_endpoint_metadata_refreshed_after_web_routing_change(client, monkeypatch):
    profile(client, slot_ids=["slot-two"], mode="sticky")
    status(client, monkeypatch, key={"id": "gsynthetic", "slot_ids": ["slot-one"], "mode": "priority"})
    assert invoke(client, "--slot", "one") == 0
    assert client.calls[0][3]["env"]["ANTHROPIC_CUSTOM_HEADERS"] == "X-CCFleet-Slot: slot-one"


def test_gateway_doctor_uses_healthy_backup_without_ssh_or_original_slot_failure(client, monkeypatch):
    from ccfleet_agent import client_experience
    profile(client)
    status(client, monkeypatch, slots=[{"id": "slot-one", "ready": False},
                                     {"id": "slot-two", "ready": True}])
    callbacks = client.loaded["experience_callbacks"]()
    callbacks["which"] = lambda _name: pytest.fail("SSH dependencies checked for gateway")
    callbacks["run_version"] = lambda _binary, **kwargs: "2.1.0"
    callbacks["device_context"] = lambda _device: pytest.fail("original slot checked")
    callbacks["check_inference"] = lambda *a, **kw: pytest.fail("SSH relay checked")
    report = client_experience.safe_report(client_experience.doctor(callbacks, privacy=True))
    assert report["ok"] is True and report["transport"] == "gateway"
    assert report["gateway"] == {"transport": "gateway", "ready": True, "routing": "sticky",
                                 "selected_count": 2, "eligible_count": 1}
    text = json.dumps(report)
    assert SECRET not in text and "slot-one" not in text and "slot-two" not in text
    assert "Our gateway can read" in text and "inner SSH" not in text


def test_gateway_failure_diagnostic_never_falls_back_or_exports_raw_error(client, monkeypatch):
    from ccfleet_agent import client_experience
    profile(client)
    def api(*a, **kw):
        raise RuntimeError("reflected " + SECRET)
    monkeypatch.setitem(client.scope, "api_json", api)
    callbacks = client.loaded["experience_callbacks"]()
    callbacks["device_context"] = lambda _device: pytest.fail("fallback device checked")
    report = client_experience.safe_report(client_experience.status(callbacks))
    assert report["ok"] is False and report["transport"] == "gateway"
    assert SECRET not in json.dumps(report)
    assert [check["code"] for check in report["checks"]] == ["gateway_unavailable"]


def retry_clock(client, monkeypatch):
    clock = {"now": 0.0, "sleeps": []}
    monkeypatch.setattr(client.loaded["time"], "monotonic", lambda: clock["now"])
    def sleep(seconds):
        clock["sleeps"].append(seconds)
        clock["now"] += seconds
    monkeypatch.setattr(client.loaded["time"], "sleep", sleep)
    return clock


def test_fresh_gateway_setup_enrolls_once_then_waits_read_only_for_service_key(client, monkeypatch, capsys):
    clock = retry_clock(client, monkeypatch)
    calls, probes = [], []
    def api(url, token, payload=None, method="POST", **kwargs):
        calls.append((url, method, payload))
        if url.endswith("/options"):
            return {"available": True, "base_url": "https://fleet.invalid",
                    "slots": [{"id": "slot-one", "name": "one"}]}
        if url.endswith("/api/gateway/status"):
            probes.append(kwargs["timeout"])
            return {"ready": len(probes) >= 3}
        assert url.endswith("/api/cli/gateway") and method == "POST"
        return {"base_url": "https://fleet.invalid", "secret": SECRET,
                "key": {"id": "gsynthetic", "slot_ids": ["slot-one"], "mode": "sticky"}}
    monkeypatch.setitem(client.scope, "api_json", api)
    assert client.loaded["main"](["gateway", "setup"]) == 0
    assert len([call for call in calls if call[1] == "POST"]) == 1
    assert probes == [20, 20, 20] and clock["sleeps"] == [5, 5]
    output = capsys.readouterr()
    assert output.err.count("Waiting for selected slots") == 1
    assert SECRET not in output.out + output.err
    assert client.loaded["load_gateway"]()["secret"] == SECRET


def test_gateway_setup_deadline_keeps_key_without_reenrolling_or_fallback(client, monkeypatch, capsys):
    saved = profile(client)
    clock = retry_clock(client, monkeypatch)
    monkeypatch.setitem(client.scope, "SETUP_WAIT_SECONDS", 32)
    budgets = []
    def api(url, token, *args, **kwargs):
        assert kwargs["method"] == "GET" and url.endswith("/api/gateway/status")
        budgets.append(kwargs["timeout"])
        clock["now"] += kwargs["timeout"]
        raise client.loaded["CliError"]("synthetic connection failure")
    monkeypatch.setitem(client.scope, "api_json", api)
    with pytest.raises(client.loaded["CliError"], match="configuration is saved"):
        client.loaded["wait_for_gateway_setup"](saved)
    assert budgets == [20, 7] and clock["now"] == 32
    assert client.loaded["load_gateway"]()["key_id"] == "gsynthetic"
    assert SECRET not in capsys.readouterr().err


def test_gateway_setup_denied_key_is_never_retried_or_removed(client, monkeypatch):
    saved = profile(client)
    clock = retry_clock(client, monkeypatch)
    calls = []
    def api(*args, **kwargs):
        calls.append(kwargs)
        raise client.loaded["CliError"]("reflected " + SECRET, status=401)
    monkeypatch.setitem(client.scope, "api_json", api)
    with pytest.raises(client.loaded["CliError"], match="check was denied") as captured:
        client.loaded["wait_for_gateway_setup"](saved)
    assert len(calls) == 1 and clock["sleeps"] == []
    assert SECRET not in str(captured.value)
    assert client.loaded["load_gateway"]()["key_id"] == "gsynthetic"


def test_changed_gateway_setup_keeps_previous_key_for_running_launches(client, monkeypatch, capsys):
    previous = profile(client, slot_ids=["slot-one"])
    calls = []
    replacement = "ccf_api_" + "y" * 43
    def api(url, token, payload=None, method="POST", **kwargs):
        calls.append((url, token, payload, method))
        if url.endswith("/options"):
            return {"available": True, "base_url": "https://fleet.invalid",
                    "slots": [{"id": "slot-one", "name": "one"}, {"id": "slot-two", "name": "two"}]}
        if url.endswith("/api/gateway/status"):
            assert token in {previous["secret"], replacement}
            return {"ready": True}
        assert url.endswith("/api/cli/gateway")
        return {"base_url": "https://fleet.invalid", "secret": replacement,
                "key": {"id": "gnew", "slot_ids": payload["slot_ids"], "mode": payload["mode"]}}
    monkeypatch.setitem(client.scope, "api_json", api)
    assert client.loaded["main"](["gateway", "setup", "--slots", "one", "two"]) == 0
    assert not any(url.endswith("/revoke") for url, *_ in calls)
    assert client.loaded["load_gateway"]()["key_id"] == "gnew"
    output = capsys.readouterr()
    assert "previous endpoint key was kept so existing launches can finish" in output.err
    assert previous["secret"] not in output.out + output.err and replacement not in output.out + output.err


def test_paired_explicit_gateway_slot_keeps_its_legacy_history_and_cleanup_scope(client, monkeypatch):
    profile(client)
    second = {**client.device, "device_id": "second", "slot_id": "slot-two", "slot_name": "two"}
    config = client.loaded["load_config"]()
    config["devices"]["second"] = second
    client.loaded["save_config"](config)
    legacy = client.loaded["home"]() / "local" / client.loaded["hashlib"].sha256(b"slot-two").hexdigest()[:16]
    legacy.mkdir(mode=0o700, parents=True)
    status(client, monkeypatch)
    cleanup = []
    monkeypatch.setitem(client.scope, "retire_live_grants", lambda selected, **kw: cleanup.append(selected["device_id"]))
    assert invoke(client, "--slot", "two", "--legacy-history") == 0
    assert cleanup == ["second"]
    assert client.calls[0][1]["env"]["CLAUDE_CONFIG_DIR"] == str(legacy)
    assert client.calls[0][3]["env"]["ANTHROPIC_CUSTOM_HEADERS"] == "X-CCFleet-Slot: slot-two"


def test_unpaired_explicit_gateway_slot_uses_its_own_legacy_preview_history(client, monkeypatch):
    profile(client)
    legacy = client.loaded["home"]() / "local" / client.loaded["hashlib"].sha256(b"slot-two").hexdigest()[:16]
    legacy.mkdir(mode=0o700, parents=True)
    status(client, monkeypatch, slots=[{"id": "slot-two", "name": "two", "ready": True}])
    assert invoke(client, "--slot", "two", "--legacy-history") == 0
    assert client.calls[0][1]["env"]["CLAUDE_CONFIG_DIR"] == str(legacy)


def test_fixed_gateway_slot_failure_never_uses_a_ready_backup(client, monkeypatch):
    profile(client)
    calls = []
    def api(url, token, *a, **kw):
        calls.append(url)
        if url.endswith("/api/gateway/status"):
            return {"ready": True, "slots": [{"id": "slot-one", "name": "one", "ready": False},
                                             {"id": "slot-two", "name": "two", "ready": True}]}
        assert url.endswith("?slot=slot-one")
        return {"ready": False, "slots": [{"id": "slot-two", "name": "two", "ready": True}]}
    monkeypatch.setitem(client.scope, "api_json", api)
    assert invoke(client, "--slot", "one") == 2
    assert calls == ["https://fleet.invalid/api/gateway/status",
                     "https://fleet.invalid/api/gateway/status?slot=slot-one"]
    assert not client.calls


def test_gateway_launch_describes_fixed_account_and_pool_mode(client, monkeypatch, capsys):
    profile(client, slot_ids=["slot-one"])
    status(client, monkeypatch)
    assert invoke(client) == 0
    assert "one fixed selected account; automatic switching is disabled" in capsys.readouterr().err
    profile(client, mode="priority")
    assert invoke(client) == 0
    assert "priority order for each request" in capsys.readouterr().err


def selected_devin_status(client, monkeypatch, *, ready=True):
    """An existing Devin key belongs to slot two, not the paired Claude slot one."""
    profile(client, slot_ids=["slot-two"], provider="devin")
    return status(client, monkeypatch, ready=ready, provider="devin",
                  key={"id": "gsynthetic", "slot_ids": ["slot-two"], "mode": "sticky",
                       "provider": "devin"},
                  slots=[{"id": "slot-two", "name": "two", "ready": ready}])


def test_use_paired_claude_slot_overrides_saved_devin_route(client, monkeypatch, capsys):
    rpc = selected_devin_status(client, monkeypatch)
    checked = []
    monkeypatch.setitem(client.scope, "check_inference",
                        lambda device, **kw: checked.append(device["slot_id"]))
    before_key = (client.loaded["home"]() / "gateway.json").read_bytes()
    assert client.loaded["main"](["use", "one"]) == 0
    assert invoke(client, "--check") == 0
    assert checked == ["slot-one"] and not client.calls
    assert all(url.endswith("/api/gateway/status") for url, *_ in rpc)
    assert (client.loaded["home"]() / "gateway.json").read_bytes() == before_key
    output = capsys.readouterr()
    assert "one" in output.err and "Anthropic" in output.err and "bridge" in output.err
    assert SECRET not in output.out + output.err


def test_forced_gateway_never_substitutes_unselected_paired_slot(client, monkeypatch):
    rpc = selected_devin_status(client, monkeypatch)
    assert client.loaded["main"](["use", "one"]) == 0
    assert invoke(client, "--check", "--transport", "gateway") == 2
    assert not client.calls
    assert all("?slot=" not in url for url, *_ in rpc)


def test_use_current_unpaired_gateway_slot_persists_canonical_selection(client, monkeypatch, capsys):
    rpc = selected_devin_status(client, monkeypatch)
    assert client.loaded["main"](["use", "two"]) == 0
    assert invoke(client) == 0
    assert rpc[-1][0].endswith("?slot=slot-two")
    assert client.calls[0][3]["env"]["ANTHROPIC_CUSTOM_HEADERS"] == "X-CCFleet-Slot: slot-two"
    assert client.loaded["load_config"]()["devices"] == {"device": client.device}
    output = capsys.readouterr()
    assert "Devin" in output.err and "two" in output.err and "HTTPS" in output.err
    assert client.loaded["main"](["list"]) == 0
    listing = capsys.readouterr().out
    assert "Local route: fixed to two" in listing and "*" not in listing
    assert "(slot-two)" not in listing


def test_use_gateway_current_name_cannot_resurrect_retired_pairing(client, monkeypatch):
    selected_devin_status(client, monkeypatch)
    config = client.loaded["load_config"]()
    config["devices"]["retired-device"] = {
        **client.device, "device_id": "retired-device", "slot_id": "retired-slot", "slot_name": "two"}
    client.loaded["save_config"](config)
    assert client.loaded["main"](["use", "two"]) == 0
    assert invoke(client) == 0
    assert client.calls[0][3]["env"]["ANTHROPIC_CUSTOM_HEADERS"] == "X-CCFleet-Slot: slot-two"
    assert client.loaded["load_config"]()["devices"]["retired-device"]["slot_id"] == "retired-slot"


@pytest.mark.parametrize("failure", [401, 403, 429, 500, "bad-slots", "not-ready"])
def test_explicit_choice_never_switches_route_after_gateway_failure(client, monkeypatch, failure):
    selected_devin_status(client, monkeypatch)
    assert client.loaded["main"](["use", "two"]) == 0
    def api(*a, **kw):
        if isinstance(failure, int):
            raise client.loaded["CliError"]("synthetic denied", status=failure)
        return {"ready": failure != "not-ready", "provider": "devin",
                "key": {"id": "gsynthetic", "slot_ids": ["slot-two"], "mode": "sticky"},
                "slots": [{"id": "outside-key" if failure == "bad-slots" else "slot-two",
                           "name": "two"}]}
    monkeypatch.setitem(client.scope, "api_json", api)
    assert invoke(client, "--check") == 2
    assert not client.calls


def test_use_does_not_change_selection_when_fresh_metadata_is_denied(client, monkeypatch):
    selected_devin_status(client, monkeypatch)
    before = client.loaded["config_path"]().read_bytes()
    def denied(*a, **kw):
        raise client.loaded["CliError"]("synthetic denied", status=403)
    monkeypatch.setitem(client.scope, "api_json", denied)
    assert client.loaded["main"](["use", "one"]) == 2
    assert client.loaded["config_path"]().read_bytes() == before


def test_diagnostics_do_not_report_old_devin_gateway_for_selected_claude_slot(client, monkeypatch):
    selected_devin_status(client, monkeypatch)
    assert client.loaded["main"](["use", "one"]) == 0
    # None delegates to the selected pairing's normal bridge diagnostics.
    assert client.loaded["gateway_diagnostic_context"]() is None


def test_unpaired_install_without_gateway_keeps_normal_pairing_diagnostics(client):
    client.loaded["save_config"]({"devices": {}, "active": ""})
    assert client.loaded["gateway_diagnostic_context"]() is None


def test_selected_claude_launch_uses_only_its_bridge_and_keeps_history(client, monkeypatch):
    selected_devin_status(client, monkeypatch)
    checked, commands, lifecycle = [], [], []
    monkeypatch.setitem(client.scope, "check_inference",
                        lambda device, **kw: checked.append(device["slot_id"]))
    monkeypatch.setitem(client.scope, "inference_command",
                        lambda device: ["synthetic-relay", device["slot_id"]])
    class Bridge:
        base_url = "http://127.0.0.1:19001"
        secret = "synthetic-local-bridge-secret"
        def __init__(self, command, environment):
            commands.append(command())
        def start(self):
            lifecycle.append("start")
        def close(self):
            lifecycle.append("close")
    monkeypatch.setitem(client.scope, "inference_client", lambda: SimpleNamespace(Bridge=Bridge))
    assert client.loaded["main"](["use", "one"]) == 0
    assert invoke(client, "--continue") == 0
    assert checked == ["slot-one"] and commands == [["synthetic-relay", "slot-one"]]
    command, kwargs, path, settings, _ = client.calls[0]
    assert "--continue" in command and "CLAUDE_CONFIG_DIR" not in kwargs["env"]
    assert settings["env"]["ANTHROPIC_BASE_URL"] == Bridge.base_url
    assert settings["env"]["ANTHROPIC_AUTH_TOKEN"] == Bridge.secret
    assert lifecycle == ["start", "close"] and not path.exists()


def test_selected_unpaired_devin_slot_cannot_use_auth_pairings_claude_bridge(client, monkeypatch):
    selected_devin_status(client, monkeypatch)
    assert client.loaded["main"](["use", "two"]) == 0
    assert invoke(client, "--check", "--transport", "bridge") == 2
    assert not client.calls


def test_incomplete_endpoint_metadata_cannot_authorize_bridge_selection(client, monkeypatch):
    profile(client, slot_ids=["slot-two"], provider="devin")
    status(client, monkeypatch, slots=[{"id": "slot-two", "name": "two"}])
    assert invoke(client, "--slot", "one", "--check") == 2
    assert not client.calls


def test_unpaired_gateway_choice_does_not_cleanup_auth_pairings_other_slot(client, monkeypatch):
    selected_devin_status(client, monkeypatch)
    cleanup = []
    monkeypatch.setitem(client.scope, "retire_live_grants",
                        lambda device, **kw: cleanup.append(device["slot_id"]))
    assert client.loaded["main"](["use", "two"]) == 0
    assert invoke(client) == 0
    assert cleanup == []


def test_canonical_gateway_id_cannot_borrow_retired_display_names_credentials(client, monkeypatch):
    selected_devin_status(client, monkeypatch)
    config = client.loaded["load_config"]()
    config["devices"]["retired-device"] = {
        **client.device, "device_id": "retired-device", "slot_id": "retired-slot",
        "slot_name": "slot-two"}
    client.loaded["save_config"](config)
    cleanup = []
    monkeypatch.setitem(client.scope, "retire_live_grants",
                        lambda device, **kw: cleanup.append(device["slot_id"]))
    assert client.loaded["main"](["use", "two"]) == 0
    assert invoke(client) == 0
    assert cleanup == []
    assert invoke(client, "--check", "--transport", "bridge") == 2


@pytest.mark.parametrize("gateway_exists", [True, False])
def test_saved_choice_cannot_move_to_another_endpoint_with_same_slot_id(client, monkeypatch,
                                                                     gateway_exists):
    selected_devin_status(client, monkeypatch)
    assert client.loaded["main"](["use", "two"]) == 0
    config = client.loaded["load_config"]()
    config["devices"]["other-endpoint-device"] = {
        **client.device, "device_id": "other-endpoint-device", "slot_id": "slot-two",
        "slot_name": "different-slot", "server": "https://other-fleet.invalid"}
    client.loaded["save_config"](config)
    if gateway_exists:
        profile(client, device_id="other-endpoint-device", base_url="https://other-fleet.invalid",
                slot_ids=["slot-two"], provider="devin")
    else:
        (client.loaded["home"]() / "gateway.json").unlink()
    monkeypatch.setitem(client.scope, "api_json", lambda *a, **kw: pytest.fail("wrong endpoint contacted"))
    assert invoke(client, "--check") == 2
    assert not client.calls


@pytest.mark.parametrize("provider,label", [("anthropic", "Claude"), ("devin", "Devin")])
def test_native_picker_has_three_explicit_model_routes(client, monkeypatch, provider, label):
    profile(client, slot_ids=["slot-one"], provider=provider)
    status(client, monkeypatch, provider=provider,
           api_models=[{"id": "fleet-gpt"}, {"id": "fleet-gemini"}])
    assert invoke(client) == 0
    settings = client.calls[0][3]
    assert settings["modelPicker"] == {"replaceBuiltInOptions": True, "options": [
        {"model": "opus", "label": label + " · subscription"},
        {"model": "fleet-gpt", "label": "GPT · API"},
        {"model": "fleet-gemini", "label": "Gemini · API"},
    ]}


def test_openrouter_launch_uses_account_key_and_catalog_without_slot(client, monkeypatch):
    token = "ccf_or_" + "a" * 43
    ids = ["deepseek/deepseek-v4.1-flash", "deepseek/deepseek-v4-pro"]
    monkeypatch.setenv("CCFLEET_OPENROUTER_TOKEN", token)
    monkeypatch.setitem(client.scope, "load_config", lambda: pytest.fail("slot pairing read"))
    def catalog(url, secret, method):
        assert url.startswith("https://ccfleet.io/openrouter/v1/models?discover=1")
        assert (secret, method) == (token, "GET")
        return {"data": [{"id": m} for m in ids]}
    monkeypatch.setitem(client.scope, "api_json", catalog)
    assert client.loaded["main"](["openrouter", "--check"]) == 0
    assert not client.calls
    assert client.loaded["main"](["openrouter", "--model", ids[1]]) == 0
    command, kwargs, path, settings, mode = client.calls[0]
    assert mode == 0o600 and not path.exists() and token not in command
    assert "CCFLEET_OPENROUTER_TOKEN" not in kwargs["env"]
    assert settings["env"]["ANTHROPIC_AUTH_TOKEN"] == token
    assert settings["env"]["ANTHROPIC_API_KEY"] == ""
    assert settings["env"]["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == ids[1]
    assert [v["model"] for v in settings["modelPicker"]["options"]] == ids


def test_openrouter_input_modes_are_session_scoped(client, monkeypatch, capsys):
    monkeypatch.setenv("CCFLEET_OPENROUTER_TOKEN", "ccf_or_" + "x" * 43)
    monkeypatch.setenv("ANTHROPIC_CUSTOM_HEADERS", "X-CCFleet-Input: images")
    main = client.loaded["main"]
    rows = [{"id": "test/text"}, {"id": "test/vision", "input_modalities": ["text", "image"]}]
    monkeypatch.setitem(client.scope, "api_json", lambda *a, **kw: {"data": rows})
    assert main(["openrouter-images", "--model", "test/text"]) == 2
    assert main(["openrouter-images", "--check"]) == 0
    assert "Default: test/vision" in capsys.readouterr().out
    assert not client.calls
    assert main(["openrouter-images"]) == 0
    command, kwargs, _, settings, _ = client.calls[-1]
    assert kwargs["env"]["ANTHROPIC_CUSTOM_HEADERS"] == "X-CCFleet-Input: images"
    assert settings["env"]["ANTHROPIC_CUSTOM_HEADERS"] == "X-CCFleet-Input: images"
    assert [m["model"] for m in settings["modelPicker"]["options"]] == ["test/vision"]
    assert "deny" not in settings["permissions"]
    assert main(["openrouter", "--", "--continue"]) == 0
    command, kwargs, _, settings, _ = client.calls[-1]
    assert kwargs["env"]["ANTHROPIC_CUSTOM_HEADERS"] == settings["env"]["ANTHROPIC_CUSTOM_HEADERS"] == ""
    assert "Read(//**/*.[pP][nN][gG])" in settings["permissions"]["deny"]
    assert "--append-system-prompt" in command
    rows[1].pop("input_modalities")
    assert main(["openrouter-images"]) == 2 and len(client.calls) == 2


def test_openrouter_remembered_default_override_and_picker(client, monkeypatch, capsys):
    saved, other, unused = "example/saved", "example/prior", "example/unused"
    monkeypatch.setenv("CCFLEET_OPENROUTER_TOKEN", "ccf_or_" + "b" * 43)
    rows = [{"id": m, "fleet_recent": m != unused} for m in (saved, other, unused)]
    monkeypatch.setitem(client.scope, "api_json", lambda *a, **kw: {"data": rows})
    main = client.loaded["main"]
    assert main(["openrouter", "--check"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert "Default: " + saved in lines
    assert "Recently used: " + saved + ", " + other in lines
    assert not client.calls
    assert main(["openrouter"]) == 0
    assert main(["openrouter", "--model", unused]) == 0
    for call, expected in zip(client.calls, (saved, unused)):
        command, _, _, settings, _ = call
        assert command[command.index("--model") + 1] == expected
        options = settings["modelPicker"]["options"]
        assert [o["model"] for o in options] == [saved, other, unused]
        assert ["Recent" in o["label"] for o in options] == [True, True, False]


def test_openrouter_owner_pricing_from_authenticated_catalog(client, monkeypatch, capsys):
    monkeypatch.setenv("CCFLEET_OPENROUTER_TOKEN", "ccf_or_" + "c" * 43)
    monkeypatch.setitem(client.scope, "api_json", lambda *a, **kw: {
        "data": [{"id": "example/one"}], "fleet_billing": "admin_covered"})
    assert client.loaded["main"](["openrouter"]) == 0
    assert "Fleet covers" in capsys.readouterr().err
    assert "Fleet $0" in client.calls[0][3]["modelPicker"]["options"][0]["label"]


def test_openrouter_saves_after_validation_reuses_and_forgets(client, monkeypatch, capsys):
    monkeypatch.delenv("CCFLEET_OPENROUTER_TOKEN", raising=False)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    token = "ccf_or_" + "a" * 43
    prompts = []
    def prompt(_):
        prompts.append(True)
        return token
    monkeypatch.setattr(client.loaded["getpass"], "getpass", prompt)
    catalog = {"data": [{"id": "deepseek/deepseek-v4.1-flash"}]}
    calls = []
    def api(url, key, method):
        calls.append((url, key, method))
        return catalog
    monkeypatch.setitem(client.scope, "api_json", api)
    main = client.loaded["main"]
    store = client.loaded["home"]() / "openrouter.json"
    assert main(["openrouter", "--check"]) == 0
    assert json.loads(store.read_text()) == {"token": token}
    assert store.stat().st_mode & 0o777 == 0o600
    assert main(["openrouter"]) == 0
    assert client.calls[-1][3]["env"]["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == "1048576"
    assert prompts == [True]
    assert calls == [("https://ccfleet.io/openrouter/v1/models?discover=1", token, "GET")] * 2
    out = capsys.readouterr()
    assert token not in out.out + out.err
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert main(["openrouter", "--check"]) == 0
    assert main(["openrouter", "--forget-key"]) == 0
    assert main(["openrouter", "--forget-key"]) == 0
    assert not store.exists() and main(["openrouter", "--check"]) == 2


def test_openrouter_does_not_cache_invalid_or_environment_keys(client, monkeypatch):
    saved, entered, env = ["ccf_or_" + c * 43 for c in "abc"]
    main = client.loaded["main"]
    monkeypatch.delenv("CCFLEET_OPENROUTER_TOKEN", raising=False)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    prompts = []
    def prompt(_):
        prompts.append(True)
        return entered
    monkeypatch.setattr(client.loaded["getpass"], "getpass", prompt)
    accepted = {env}
    def api(url, token, method):
        if token not in accepted:
            raise client.loaded["CliError"]("rejected", 401)
        return {"data": [{"id": "example/one"}]}
    monkeypatch.setitem(client.scope, "api_json", api)
    path = client.loaded["home"]() / "openrouter.json"
    assert main(["openrouter", "--check"]) == 2 and not path.exists()
    client.loaded["write_private_profile"]("openrouter.json", {"token": saved})
    monkeypatch.setenv("CCFLEET_OPENROUTER_TOKEN", env)
    assert main(["openrouter", "--check"]) == 0 and json.loads(path.read_text())["token"] == saved
    monkeypatch.delenv("CCFLEET_OPENROUTER_TOKEN")
    assert main(["openrouter", "--check"]) == 2 and json.loads(path.read_text())["token"] == saved
    accepted.add(entered)
    assert main(["openrouter", "--check"]) == 0
    assert json.loads(path.read_text())["token"] == entered and len(prompts) == 3
    def offline(*a, **kw):
        raise client.loaded["CliError"]("unavailable", 503)
    monkeypatch.setitem(client.scope, "api_json", offline)
    assert main(["openrouter", "--check"]) == 2
    assert json.loads(path.read_text())["token"] == entered and len(prompts) == 3


@pytest.mark.parametrize("billing", ["admin_covered", "usage_plus_fee"])
def test_openrouter_permission_default_and_overrides(client, monkeypatch, tmp_path, billing):
    monkeypatch.setenv("CCFLEET_OPENROUTER_TOKEN", "ccf_or_" + "d" * 43)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(client.scope, "api_json", lambda *a, **kw: {
        "data": [{"id": "example/model"}], "fleet_billing": billing})
    main = client.loaded["main"]
    def launch(*args):
        assert main(["openrouter", *args]) == 0
        command, _, _, settings, _ = client.calls[-1]
        return command, settings
    _, settings = launch()
    assert settings["permissions"]["defaultMode"] == "bypassPermissions"
    command, settings = launch("--permission-mode", "auto")
    assert "defaultMode" not in settings["permissions"] and command[command.index("--permission-mode") + 1] == "auto"
    command, settings = launch("--", "--permission-mode=plan")
    assert "defaultMode" not in settings["permissions"] and "--permission-mode=plan" in command
    for option in ("--continue", "-r", "--resume=some-session", "--restricted", "--safe-mode"):
        _, settings = launch("--", option)
        assert "defaultMode" not in settings["permissions"]
    config = tmp_path / "claude" / "settings.json"
    config.parent.mkdir()
    config.write_text('{"permissions":{"defaultMode":"manual"}}')
    _, settings = launch()
    assert "defaultMode" not in settings["permissions"]
    assert json.loads(config.read_text())["permissions"]["defaultMode"] == "manual"
    config.write_text('{"permissions":{"disableBypassPermissionsMode":"disable"}}')
    _, settings = launch()
    assert "defaultMode" not in settings["permissions"]

def test_openrouter_exact_url_validated_and_queried(client, monkeypatch, capsys):
    slug = "deepseek/deepseek-v4.1-flash-1017"
    monkeypatch.setenv("CCFLEET_OPENROUTER_TOKEN", "ccf_or_" + "x" * 43)
    urls = []
    def lookup(url, *args, **kwargs):
        urls.append(url)
        return {"data": [{"id": slug, "context_length": 1048576}]}
    monkeypatch.setitem(client.scope, "api_json", lookup)
    run = client.loaded["main"]
    assert run(["openrouter", "--check", "--model", "https://openrouter.ai/" + slug]) == 0
    assert "Selected: " + slug in capsys.readouterr().out
    assert urls == ["https://ccfleet.io/openrouter/v1/models?discover=1&model=deepseek%2Fdeepseek-v4.1-flash-1017"]
    assert run(["openrouter", "--model", "https://openrouter.ai@example.com/" + slug]) == 2
    assert len(urls) == 1 and not client.calls


def test_devin_trial_uses_checked_hidden_key_and_standard_permissions(client, monkeypatch, capsys):
    token = "cct_" + "a" * 64
    main = client.loaded["main"]
    monkeypatch.delenv("CCFLEET_DEVIN_TRIAL_KEY", raising=False)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr(client.loaded["getpass"], "getpass", lambda _: token)
    calls = status(client, monkeypatch, state="ready", model="claude-opus-5-5")
    path = client.loaded["home"]() / "devin-trial.json"
    assert main(["devin", "--check"]) == 0 and not client.calls
    assert calls == [("https://ccfleet.io/trial/v1/status", token, {"method": "GET"})]
    assert path.stat().st_mode & 0o777 == 0o600
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert main(["devin", "-c", "-p", "hello"]) == 0
    cmd, kwargs, tmp, settings, mode = client.calls[-1]
    assert cmd[-4:] == ["--continue", "-p", "--", "hello"]
    assert cmd[cmd.index("--permission-mode") + 1] == "default"
    assert token not in " ".join(cmd) and mode == 0o600 and not tmp.exists()
    assert settings["env"]["ANTHROPIC_BASE_URL"] == "https://ccfleet.io/trial"
    assert kwargs["env"]["ANTHROPIC_AUTH_TOKEN"] == token
    assert main(["devin", "--forget-key"]) == 0 and not path.exists()
    out = capsys.readouterr()
    assert token not in out.out + out.err


@pytest.mark.parametrize("state", ["busy", "unavailable", "paused", "limit", None, {}])
def test_devin_denied_trial_never_launches_or_caches(client, monkeypatch, state):
    monkeypatch.setenv("CCFLEET_DEVIN_TRIAL_KEY", "cct_" + "b" * 64)
    status(client, monkeypatch, state=state, model="claude-opus-5-5")
    assert client.loaded["main"](["devin"]) == 2 and not client.calls
    assert not (client.loaded["home"]() / "devin-trial.json").exists()


def test_devin_private_requires_live_provider_and_never_uses_trial(client, monkeypatch):
    main = client.loaded["main"]
    profile(client, provider="devin", slot_ids=["slot-one"])
    status(client, monkeypatch, provider="anthropic")
    assert main(["devin", "--private"]) == 2 and not client.calls
    status(client, monkeypatch, provider="devin")
    assert main(["devin", "--private"]) == 0
    assert client.calls[-1][3]["env"]["ANTHROPIC_BASE_URL"] == "https://fleet.invalid"
