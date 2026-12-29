"""JtopSource and take_snapshot, with the fake jtop client (tests/fakes/jtop).

0.1.x closed the jtop client after the first sample and served that reading forever
(frozen values, and issue #29's permanent -256): the source must keep reading."""

import os
import time

import jtop as fake  # tests/fakes/jtop, see pyproject [tool.pytest.ini_options]
import pytest
from helpers import FIXTURE_FILES, load

from jetson_stats_node_exporter.source import JtopSource, disk_usage, take_snapshot


def wait_for(cond, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_fake_is_used():
    assert fake.__version__ == "0.0.0-fake"


@pytest.mark.parametrize("fixture", sorted(FIXTURE_FILES))
def test_take_snapshot_copies_proxy_objects(fake_jtop, fixture):
    fake_jtop(fixture)
    snapshot = load(fixture)
    with fake.jtop() as client:
        snap = take_snapshot(client)
    assert snap["gpu"] == snapshot["gpu"]
    assert snap["memory"]["RAM"]["tot"] == snapshot["memory"]["RAM"]["tot"]
    assert snap["nvpmodel"] == {"name": "MAXN", "id": 0}
    assert snap["jetson_clocks"] is False
    assert isinstance(snap["uptime"], float)
    assert snap["disk"]["unit"] == "B"  # measured by the exporter, not taken from jtop


def test_take_snapshot_survives_broken_attributes(fake_jtop, monkeypatch):
    fake_jtop()

    def broken(self):
        raise RuntimeError("sensor read failed")

    monkeypatch.setattr(fake.jtop, "gpu", property(broken))
    with fake.jtop() as client:
        snap = take_snapshot(client)
    assert "gpu" not in snap
    assert "cpu" in snap and "time" in snap


def test_disk_usage_follows_rootfs(tmp_path):
    # Issue #7: in a container, --rootfs points at the host's / mounted into it.
    d = disk_usage(str(tmp_path))
    st = os.statvfs(str(tmp_path))
    assert d["total"] == st.f_frsize * st.f_blocks
    assert 0 <= d["available_no_root"] <= d["available"] <= d["total"]
    assert d["used"] + d["available"] == d["total"]


def test_take_snapshot_uses_rootfs(fake_jtop, tmp_path):
    fake_jtop()
    with fake.jtop() as client:
        assert take_snapshot(client, rootfs=str(tmp_path))["disk"] == disk_usage(str(tmp_path))


def test_source_keeps_updating(fake_jtop):
    fake_jtop(tick=0.01)
    src = JtopSource(interval=0.5)
    src.start()
    assert wait_for(lambda: src.snapshot() is not None)
    first = src.snapshot()["uptime"]
    assert wait_for(lambda: src.snapshot()["uptime"] > first)


def test_source_reconnects_after_service_restart(fake_jtop):
    down = fake_jtop(tick=0.01)
    src = JtopSource(interval=0.5, retry=0.05)
    src.start()
    assert wait_for(lambda: src.snapshot() is not None)
    down.touch()  # service stops
    time.sleep(0.2)
    stopped_at = src.snapshot()["time"]
    time.sleep(0.2)
    assert src.snapshot()["time"] == stopped_at  # no new readings while down
    down.unlink()  # service back
    assert wait_for(lambda: src.snapshot()["time"] > stopped_at)


def test_source_starts_while_service_down(fake_jtop):
    down = fake_jtop(tick=0.01)
    down.touch()
    src = JtopSource(interval=0.5, retry=0.05)
    src.start()
    time.sleep(0.2)
    assert src.snapshot() is None
    down.unlink()
    assert wait_for(lambda: src.snapshot() is not None)


def test_thread_is_daemon():
    assert JtopSource()._thread.daemon


@pytest.mark.parametrize("retry", [0.05])
def test_retry_is_configurable(retry):
    assert JtopSource(retry=retry).retry == retry


@pytest.mark.parametrize(
    "error",
    [fake.JtopException("I can't access jtop.service.\nPlease logout or reboot this board."), PermissionError(13, "x")],
)
def test_no_socket_access_logs_a_hint(fake_jtop, monkeypatch, caplog, error):
    """jtop's own message ("logout or reboot") does not help in a container."""
    fake_jtop(tick=0.01)

    def denied(self):
        raise error

    monkeypatch.setattr(fake.jtop, "start", denied)
    with caplog.at_level("WARNING", logger="jetson_stats_node_exporter"):
        JtopSource(interval=0.5, retry=0.05).start()
        assert wait_for(lambda: "--group-add" in caplog.text)
    assert "jtop connection failed" in caplog.text


def test_other_errors_log_no_permission_hint(fake_jtop, caplog):
    fake_jtop(tick=0.01).touch()  # service down
    with caplog.at_level("WARNING", logger="jetson_stats_node_exporter"):
        JtopSource(interval=0.5, retry=0.05).start()
        assert wait_for(lambda: "jtop connection failed" in caplog.text)
    assert "--group-add" not in caplog.text
