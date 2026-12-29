import pytest

from jetson_stats_node_exporter import healthcheck


@pytest.mark.parametrize(
    ("argv", "url"),
    [
        ([], "http://127.0.0.1:9101/metrics"),
        (["--port", "9200"], "http://127.0.0.1:9200/metrics"),
        (["--listen-address", "10.1.2.3", "--port", "9300"], "http://10.1.2.3:9300/metrics"),
        (["--listen-address", "::"], "http://127.0.0.1:9101/metrics"),
        (["--listen-address", "fd00::1"], "http://[fd00::1]:9101/metrics"),
        (["--legacy-metrics", "--rootfs", "/host"], "http://127.0.0.1:9101/metrics"),
    ],
)
def test_target(argv, url):
    assert healthcheck.target(argv) == url


@pytest.mark.parametrize(
    ("cmdline", "argv"),
    [
        (b"/opt/venv/bin/python3\0/opt/venv/bin/jetson-stats-node-exporter\0--port\x009200\0", ["--port", "9200"]),
        (b"python3\0-m\0jetson_stats_node_exporter\0--legacy-metrics\0", ["--legacy-metrics"]),
        (b"/opt/venv/bin/jetson-stats-node-exporter\0", []),
        (b"sleep\0infinity\0", []),
    ],
)
def test_exporter_argv(cmdline, argv):
    assert healthcheck.exporter_argv(cmdline) == argv


def test_main_unhealthy_without_exporter(tmp_path, monkeypatch, capsys):
    assert healthcheck.main(pid=999999999) == 1
    assert "unhealthy" in capsys.readouterr().err
