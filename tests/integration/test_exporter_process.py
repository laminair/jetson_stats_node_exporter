"""The installed command end to end: process start, HTTP, jtop outages, shutdown."""

import signal
import subprocess
import sys

import pytest
from helpers import ROOT, samples, value

pytestmark = pytest.mark.integration


def up(text):
    return "jetson_up 1.0" in text


def test_serves_metrics_that_change(exporter):
    exp = exporter()
    first = value(exp.wait_for(up), "jetson_uptime_seconds")
    later = exp.wait_for(lambda t: up(t) and value(t, "jetson_uptime_seconds") > first)
    assert value(later, "jetson_cpu_online", cpu="0") == 1.0
    assert "cpu_Hz" not in later  # no legacy names without the flag
    assert "python_info" in later  # default process/platform collectors stay


@pytest.mark.parametrize("fixture", ["jp7_jtop7", "jp6_jtop4"])
def test_legacy_flag(exporter, fixture):
    text = exporter("--legacy-metrics", fixture=fixture).wait_for(up)
    assert value(text, "cpu_Hz", core="0", statistic="freq") > 0
    assert value(text, "jetson_cpu_online", cpu="0") == 1.0  # both formats side by side
    assert len(samples(text)) > 100


def test_jtop_outage_and_recovery(exporter, tmp_path):
    down = tmp_path / "jtop-down"
    exp = exporter("--max-age", "1", "--reconnect-interval", "0.2")
    exp.wait_for(up)
    down.touch()  # jtop service stops
    text = exp.wait_for(lambda t: "jetson_up 0.0" in t)
    assert "jetson_cpu" not in text  # stale values are not served
    down.unlink()  # and comes back
    exp.wait_for(up)


def test_starts_while_jtop_is_down(exporter, tmp_path):
    (tmp_path / "jtop-down").touch()
    exp = exporter("--reconnect-interval", "0.2")
    assert "jetson_up 0.0" in exp.wait_for(lambda t: "jetson_up" in t)
    (tmp_path / "jtop-down").unlink()
    exp.wait_for(up)


def real_jtop_installed() -> bool:
    # "import jtop" in this process finds the fake (tests/fakes is on sys.path)
    probe = "import jtop, sys; sys.exit(0 if jtop.__version__ != '0.0.0-fake' else 1)"
    return subprocess.run([sys.executable, "-c", probe], cwd="/", capture_output=True).returncode == 0


@pytest.mark.skipif(not real_jtop_installed(), reason="jetson-stats not installed")
def test_without_any_jtop_service(exporter):
    """Real jetson-stats client, no jtop service (as on a machine without jtop.service):
    the exporter keeps running and reports jetson_up 0."""
    exp = exporter("--reconnect-interval", "0.5", fake=False)
    text = exp.wait_for(lambda t: "jetson_up" in t)
    assert "jetson_up 0.0" in text
    exp.wait_for_log("jtop connection failed")  # the jtop 7 import can take a moment
    assert exp.proc.poll() is None
    assert exp.stop() == 0


def test_without_jetson_stats_installed(exporter, tmp_path):
    """jetson-stats missing: the exporter runs, says why, reports jetson_up 0."""
    hide = tmp_path / "hide" / "jtop"
    hide.mkdir(parents=True)
    (hide / "__init__.py").write_text("raise ImportError(\"No module named 'jtop'\")\n")
    exp = exporter("--reconnect-interval", "0.5", fake=False, extra_path=str(hide.parent))
    assert "jetson_up 0.0" in exp.wait_for(lambda t: "jetson_up" in t)
    exp.wait_for_log("jetson-stats is not installed")
    assert exp.stop() == 0


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_clean_shutdown(exporter, sig):
    exp = exporter()
    exp.wait_for(up)
    assert exp.stop(sig) == 0


def test_port_in_use(exporter):
    first = exporter()
    first.wait_for(up)
    second = exporter(port=first.port)
    second.proc.wait(10)
    assert second.stop() == 1
    assert "cannot listen" in second.output()


def test_listen_address_is_respected(exporter):
    import socket

    exp = exporter()
    exp.wait_for(up)
    with socket.socket() as s:
        s.settimeout(1)
        # bound to 127.0.0.1 only: another local address of this host must refuse
        other = socket.gethostbyname(socket.gethostname())
        if other.startswith("127."):
            pytest.skip("no non-loopback address on this machine")
        assert s.connect_ex((other, exp.port)) != 0


@pytest.mark.parametrize(
    "args",
    [["--interval", "0.1"], ["--port", "70000"], ["--max-age", "0"], ["--log-level", "LOUD"], ["--no-such-option"]],
)
def test_invalid_arguments(args):
    r = subprocess.run(
        [sys.executable, "-m", "jetson_stats_node_exporter", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert r.returncode == 2, r.stderr
    assert "usage:" in r.stderr


def test_version_and_help():
    for flag in ("--version", "--help"):
        r = subprocess.run(
            [sys.executable, "-m", "jetson_stats_node_exporter", flag],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert r.returncode == 0
        assert "jetson-stats-node-exporter" in r.stdout


def test_old_service_file_arguments_still_start(exporter):
    """ExecStart lines written for 0.1.x."""
    exp = exporter("--update_period", "1", "--logfile_cleanup_interval_hours", "24")
    exp.wait_for(up)


@pytest.mark.skipif(not __import__("os").path.exists("/proc/self/cmdline"), reason="needs /proc (Linux)")
def test_healthcheck_against_running_exporter(exporter, tmp_path):
    from jetson_stats_node_exporter import healthcheck

    exp = exporter("--max-age", "1", "--reconnect-interval", "0.2")
    exp.wait_for(up)
    assert healthcheck.main(pid=exp.proc.pid) == 0
    (tmp_path / "jtop-down").touch()
    exp.wait_for(lambda t: "jetson_up 0.0" in t)
    assert healthcheck.main(pid=exp.proc.pid) == 1
