import pytest

from jetson_stats_node_exporter.__main__ import parse_args


def test_defaults():
    a = parse_args([])
    assert (a.port, a.interval, a.legacy_metrics, a.listen_address, a.rootfs) == (9101, 1.0, False, "0.0.0.0", "/")
    assert parse_args(["--rootfs", "/host"]).rootfs == "/host"


def test_0_1_x_options_still_accepted():
    # Service files written for 0.1.x must keep starting.
    a = parse_args(["--port", "9100", "--update_period", "2", "--logfile_cleanup_interval_hours", "24"])
    assert (a.port, a.interval, a.logfile_cleanup_interval_hours) == (9100, 2.0, 24)


def test_interval_minimum():
    with pytest.raises(SystemExit):
        parse_args(["--interval", "0.2"])
