"""The Docker health check must only read.

Background: the health check runs every 30 s next to the service. The old
version published "stopped" and 0 % on each run and made every subscriber
flip between the real state and that default.

Run with: python -m pytest tests/test_health_check.py
"""
import ast
import importlib
import socket
import sys
import threading
import types
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"


class FakeFhem:
    """Stands in for fhem.Fhem and records every call."""

    reading = {"state": "opened"}
    error = None
    calls = []

    def __init__(self, host, protocol="http", port=8083):
        FakeFhem.calls.append(("connect", host, protocol, port))

    def get_device_reading(self, device):
        FakeFhem.calls.append(("get_device_reading", device))
        if FakeFhem.error:
            raise FakeFhem.error
        return FakeFhem.reading

    def send_cmd(self, command):
        FakeFhem.calls.append(("send_cmd", command))


class Broker:
    """A TCP listener that records every byte a client sends."""

    def __init__(self):
        self.received = b""
        self.connections = 0
        self._server = socket.socket()
        self._server.bind(("127.0.0.1", 0))
        self._server.listen(5)
        self.port = self._server.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        while True:
            try:
                connection, _ = self._server.accept()
            except OSError:
                return
            self.connections += 1
            connection.settimeout(2)
            try:
                while True:
                    data = connection.recv(4096)
                    if not data:
                        break
                    self.received += data
            except OSError:
                pass
            connection.close()

    def close(self):
        self._server.close()
        self._thread.join(timeout=3)


def closed_port():
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


@pytest.fixture
def health(monkeypatch):
    FakeFhem.reading = {"state": "opened"}
    FakeFhem.error = None
    FakeFhem.calls = []
    monkeypatch.setitem(sys.modules, "fhem", types.SimpleNamespace(Fhem=FakeFhem))
    monkeypatch.syspath_prepend(str(SRC))
    sys.modules.pop("health_check", None)
    module = importlib.import_module("health_check")
    yield module
    sys.modules.pop("health_check", None)


@pytest.fixture
def broker(monkeypatch):
    listener = Broker()
    monkeypatch.setenv("MQTT_HOST", "127.0.0.1")
    monkeypatch.setenv("MQTT_PORT", str(listener.port))
    monkeypatch.setenv("FHEM_HOST", "fhem.test")
    monkeypatch.setenv("FHEM_PORT", "8083")
    yield listener
    listener.close()


def test_healthy_when_fhem_knows_sigduino_and_broker_answers(health, broker):
    assert health.check() is True


def test_never_sends_a_byte_to_the_broker(health, broker):
    for _ in range(3):
        assert health.check() is True
    broker.close()
    assert broker.connections == 3
    assert broker.received == b""


def test_only_reads_from_fhem(health, broker):
    health.check()
    assert FakeFhem.calls == [
        ("connect", "fhem.test", "http", 8083),
        ("get_device_reading", "sigduino"),
    ]


def test_unhealthy_when_fhem_has_no_sigduino(health, broker):
    FakeFhem.reading = {}
    assert health.check() is False


def test_unhealthy_when_fhem_fails(health, broker):
    FakeFhem.error = ConnectionError("fhem down")
    assert health.check() is False


def test_unhealthy_when_broker_is_down(health, broker, monkeypatch):
    monkeypatch.setenv("MQTT_PORT", str(closed_port()))
    assert health.check() is False


def test_does_not_load_mqtt_client_or_service_code():
    tree = ast.parse((SRC / "health_check.py").read_text())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    assert imported == {"os", "socket", "sys", "fhem"}


@pytest.mark.parametrize("healthy, code", [(True, 0), (False, 1)])
def test_exit_code_as_docker_expects(health, broker, healthy, code):
    import runpy

    if not healthy:
        FakeFhem.reading = {}
    with pytest.raises(SystemExit) as stop:
        runpy.run_path(str(SRC / "health_check.py"), run_name="__main__")
    assert stop.value.code == code
