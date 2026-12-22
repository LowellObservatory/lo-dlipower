# SPDX-FileCopyrightText: dlipower contributors
# SPDX-License-Identifier: BSD-3-Clause

"""Network-independent tests for communications, restricted outlets and cycling."""

import io
import multiprocessing
from pathlib import Path
import runpy
import sys

import requests
import pytest

from dlipower import DLIPowerException, PowerSwitch


BASE_URL = "http://switch.example"
SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


class ParallelSwitch(PowerSwitch):
    """Use a picklable switch with deterministic operations in child processes."""

    def status(self, outlet):
        if outlet == 0:
            raise DLIPowerException("Unavailable outlet")
        return str(outlet)


def outlet_table(state="ON"):
    return f"""<table><tbody><tr><th>#</th></tr>
        <tr><td>2</td><td>camera</td><td><font>ON</font></td><td></td><td></td></tr>
        <tr><td>5</td><td>mount-control</td><td><font>{state}</font></td><td></td><td></td></tr>
        </tbody></table>"""


@pytest.fixture
def switch(requests_mock, monkeypatch, tmp_path):
    monkeypatch.setattr("dlipower.dlipower.CONFIG_FILE", str(tmp_path / "config.json"))
    requests_mock.get(BASE_URL, text="<html></html>")
    requests_mock.get(f"{BASE_URL}/index.htm", text=outlet_table())
    return PowerSwitch(hostname="switch.example", userid="operator", password="test", retries=2)


@pytest.mark.parametrize("outlet", [5, "5", "05", " mount-control "])
def test_restricted_outlet_lookup(switch, outlet):
    assert switch.determine_outlet(outlet) == 5
    assert switch.status(outlet) == "ON"


@pytest.mark.parametrize("outlet", [0, 1, "1", 3, "3", 6, "unavailable", None])
def test_restricted_outlets_reject_unavailable_numbers(switch, outlet):
    with pytest.raises(DLIPowerException):
        switch.determine_outlet(outlet)


def test_restricted_outlet_command(switch, requests_mock):
    command = requests_mock.get(f"{BASE_URL}/outlet?5=ON", text="OK")
    assert switch.command_on_outlets("on", ["5"]) is False
    assert command.called_once


@pytest.mark.parametrize("outlet", ["5", "mount-control"])
def test_restricted_outlet_name_setter(switch, requests_mock, outlet):
    def rename(request, context):
        requests_mock.get(f"{BASE_URL}/index.htm", text=outlet_table().replace("mount-control", "new-name"))
        return "OK"

    command = requests_mock.get(f"{BASE_URL}/unitnames.cgi?outname5=new-name", text=rename)
    assert switch.set_outlet_name(outlet, "new-name") is True
    assert command.called_once


def test_request_retries_then_succeeds(switch, requests_mock):
    responses = requests_mock.get(f"{BASE_URL}/index.htm", [
        {"exc": requests.exceptions.ConnectionError},
        {"text": outlet_table()},
    ])
    assert switch.verify() is True
    assert responses.call_count == 2


def test_network_failure_raises_after_retries(switch, requests_mock, capsys):
    responses = requests_mock.get(f"{BASE_URL}/index.htm", exc=requests.exceptions.ConnectionError)
    with pytest.raises(DLIPowerException, match="Communication failure") as exc:
        switch.on(5)
    assert isinstance(exc.value.__cause__, requests.exceptions.ConnectionError)
    assert responses.call_count == 2
    assert switch.verify() is False
    assert "UNCONNECTED" in repr(switch)
    assert "UNCONNECTED" in switch._repr_html_()
    switch.printstatus()
    assert "Unable to communicate" in capsys.readouterr().out


def test_http_failure_reports_status(switch, requests_mock):
    responses = requests_mock.get(f"{BASE_URL}/index.htm", status_code=503)
    with pytest.raises(DLIPowerException, match="HTTP 503"):
        switch.geturl()
    assert responses.call_count == 2


def test_authenticated_session_failure(switch, requests_mock):
    responses = requests_mock.get(f"{BASE_URL}/index.htm", status_code=403)
    with requests.Session() as session:
        switch.session = session
        switch.secure_login = True
        with pytest.raises(DLIPowerException, match="HTTP 403"):
            switch.geturl()
    assert responses.call_count == 2


def test_missing_status_table_raises_library_error(switch, requests_mock):
    requests_mock.get(f"{BASE_URL}/index.htm", text="<html>no status table</html>")
    with pytest.raises(DLIPowerException, match="Unable to read outlet status"):
        switch.on(5)
    with pytest.raises(DLIPowerException, match="Unable to read outlet status"):
        len(switch)


@pytest.mark.parametrize("use_https", [False, True])
def test_unreachable_switch_login(requests_mock, monkeypatch, tmp_path, use_https):
    monkeypatch.setattr("dlipower.dlipower.CONFIG_FILE", str(tmp_path / "config.json"))
    base_url = "https://switch.example" if use_https else BASE_URL
    requests_mock.get(base_url, exc=requests.exceptions.ConnectTimeout)
    requests_mock.get(f"{base_url}/index.htm", exc=requests.exceptions.ConnectionError)
    switch = PowerSwitch(hostname="switch.example", use_https=use_https, retries=1)
    assert switch.verify() is False
    with pytest.raises(DLIPowerException):
        switch.status("5")


def test_cycle_on_outlet_uses_native_command(switch, requests_mock):
    command = requests_mock.get(f"{BASE_URL}/outlet?5=CCL", content=b"")
    assert switch.cycle("mount-control") is False
    assert command.called_once
    assert not any("=OFF" in request.url or "=ON" in request.url for request in requests_mock.request_history)


@pytest.mark.parametrize("failure", [{"status_code": 503}, {"exc": requests.exceptions.ConnectionError}])
def test_cycle_on_outlet_reports_command_failure(switch, requests_mock, failure):
    command = requests_mock.get(f"{BASE_URL}/outlet?5=CCL", **failure)
    with pytest.raises(DLIPowerException, match="Communication failure"):
        switch.cycle(5)
    assert command.call_count == 2


@pytest.mark.parametrize("turns_on", [True, False])
def test_cycle_off_outlet_returns_on_result(switch, requests_mock, turns_on):
    requests_mock.get(f"{BASE_URL}/index.htm", text=outlet_table("OFF"))

    def turn_on(request, context):
        if turns_on:
            requests_mock.get(f"{BASE_URL}/index.htm", text=outlet_table("ON"))
        return "OK"

    command = requests_mock.get(f"{BASE_URL}/outlet?5=ON", text=turn_on)
    assert switch.cycle("5") is not turns_on
    assert command.called_once


def test_cycle_unknown_state_refuses_to_act(switch, requests_mock):
    requests_mock.get(f"{BASE_URL}/index.htm", text=outlet_table("UNKNOWN"))
    assert switch.cycle(5) is True
    assert not any("/outlet?" in request.url for request in requests_mock.request_history)


@pytest.mark.parametrize("failure", [False, True])
def test_cli_cycle_exit_code(switch, requests_mock, monkeypatch, failure):
    requests_mock.get(f"{BASE_URL}/outlet?5=CCL", status_code=503 if failure else 200)
    monkeypatch.setattr(sys, "argv", [
        "dlipower", "--hostname", "switch.example", "--user", "operator",
        "--password", "test", "cycle", "5",
    ])
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(SCRIPTS / "dlipower"), run_name="__main__")
    assert exc.value.code == int(failure)


@pytest.mark.parametrize("failure", [False, True])
def test_fencing_cycle_exit_code(switch, requests_mock, monkeypatch, failure):
    requests_mock.get(f"{BASE_URL}/outlet?5=CCL", status_code=503 if failure else 200)
    monkeypatch.setattr(sys, "stdin", io.StringIO(
        "ipaddr=switch.example\nlogin=operator\npasswd=test\naction=reboot\nport=5\n"
    ))
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(SCRIPTS / "fence_dli"), run_name="__main__")
    assert exc.value.code == int(failure)


@pytest.mark.parametrize("start_method", ["spawn", "forkserver"])
def test_parallel_outlet_commands_and_child_errors(switch, monkeypatch, start_method):
    if start_method not in multiprocessing.get_all_start_methods():
        pytest.skip(f"{start_method} is unavailable on this platform")
    monkeypatch.setattr(multiprocessing, "Pool", multiprocessing.get_context(start_method).Pool)
    parallel = ParallelSwitch.__new__(ParallelSwitch)
    parallel.__dict__.update(switch.__dict__)
    with requests.Session() as session:
        parallel.secure_login = True
        parallel.session = session
        assert parallel.command_on_outlets("status", [2, 5]) == ["2", "5"]
        with pytest.raises(DLIPowerException, match="Unavailable outlet"):
            parallel.command_on_outlets("status", [2, 0])
