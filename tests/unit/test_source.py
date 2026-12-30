"""JtopSource and take_snapshot, with the fake jtop client (tests/fakes/jtop).

0.1.x closed the jtop client after the first sample and served that reading forever
(frozen values, and issue #29's permanent -256): the source must keep reading."""

import json
import os
import time

import jtop as fake  # tests/fakes/jtop, see pyproject [tool.pytest.ini_options]
import pytest
from helpers import FIXTURE_FILES, load

from jetson_stats_node_exporter.source import JtopSource, disk_usage, jetpack_version, take_snapshot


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


def write_dpkg_status(rootfs, *paragraphs):
    path = rootfs / "var/lib/dpkg/status"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(paragraphs))
    return path


NV_JETPACK_6 = (
    "Package: nvidia-jetpack\nStatus: install ok installed\nPriority: standard\n"
    "Architecture: arm64\nVersion: 6.2.1+b38\nDescription: NVIDIA Jetpack Meta Package\n"
    " continuation line\n"
)
OTHER = "Package: zlib1g\nStatus: install ok installed\nVersion: 1:1.2.11.dfsg-2ubuntu9.2\n"


@pytest.mark.parametrize(
    ("version", "expected"),
    [("6.2.1+b38", "6.2.1"), ("7.2.2-b56", "7.2.2"), ("6.0", "6.0"), ("garbage", "")],
)
def test_jetpack_version_from_dpkg(tmp_path, version, expected):
    write_dpkg_status(tmp_path, OTHER, NV_JETPACK_6.replace("6.2.1+b38", version))
    assert jetpack_version(str(tmp_path)) == expected


def test_jetpack_version_last_paragraph_without_trailing_newline(tmp_path):
    write_dpkg_status(tmp_path, OTHER, NV_JETPACK_6.rstrip("\n"))
    assert jetpack_version(str(tmp_path)) == "6.2.1"


def test_jetpack_version_ignores_removed_package(tmp_path):
    removed = NV_JETPACK_6.replace("install ok installed", "deinstall ok config-files")
    write_dpkg_status(tmp_path, removed, OTHER)
    assert jetpack_version(str(tmp_path)) == ""


def test_jetpack_version_without_dpkg(tmp_path):
    assert jetpack_version(str(tmp_path)) == ""  # not Debian-based, or the host / is not mounted


def test_jetpack_version_rereads_after_change(tmp_path):
    path = write_dpkg_status(tmp_path, NV_JETPACK_6)
    assert jetpack_version(str(tmp_path)) == "6.2.1"
    path.write_text(NV_JETPACK_6.replace("6.2.1+b38", "6.2.2+b10"))
    os.utime(path, (time.time() + 10, time.time() + 10))
    assert jetpack_version(str(tmp_path)) == "6.2.2"


@pytest.mark.parametrize("fixture", sorted(FIXTURE_FILES))
def test_take_snapshot_fills_empty_jetpack_from_dpkg(fake_jtop, fixture, tmp_path, monkeypatch):
    # jetson-stats 4.3.2 does not know L4T 36.4.x and reports Jetpack ""
    write_dpkg_status(tmp_path, NV_JETPACK_6)
    snapshot = load(fixture)
    snapshot["board"]["hardware"]["Jetpack"] = ""
    modified = tmp_path / "fixture.json"
    modified.write_text(json.dumps(snapshot))
    fake_jtop(fixture)
    monkeypatch.setenv("FAKE_JTOP_FIXTURE", str(modified))
    with fake.jtop() as client:
        assert take_snapshot(client, rootfs=str(tmp_path))["board"]["hardware"]["Jetpack"] == "6.2.1"


@pytest.mark.parametrize("fixture", sorted(FIXTURE_FILES))
def test_take_snapshot_keeps_jetpack_from_jtop(fake_jtop, fixture, tmp_path):
    write_dpkg_status(tmp_path, NV_JETPACK_6.replace("6.2.1+b38", "1.0"))
    fake_jtop(fixture)
    with fake.jtop() as client:
        jetpack = take_snapshot(client, rootfs=str(tmp_path))["board"]["hardware"]["Jetpack"]
    assert jetpack == load(fixture)["board"]["hardware"]["Jetpack"]
