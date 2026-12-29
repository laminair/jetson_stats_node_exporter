"""--legacy-metrics (LegacyCollector): 0.1.x names and labels, fixed values."""

import time

import pytest
from helpers import has, load, render, value

from jetson_stats_node_exporter.legacy import LegacyCollector

JP7 = load("jp7_jtop7")


def test_names_labels_and_raw_units(snapshot):
    text = render(LegacyCollector, snapshot)
    core0 = snapshot["cpu"]["cpu"][0]
    ((gpu_name, gpu),) = snapshot["gpu"].items()
    ram = snapshot["memory"]["RAM"]
    assert value(text, "cpu_Hz", core="0", statistic="freq") == core0["freq"]["cur"]  # kHz, as 0.1.x
    assert value(text, "cpu_Hz", core="0", statistic="val") == core0["idle"]
    # 0.1.x swapped these labels; kept for dashboard compatibility
    assert value(text, "gpu_utilization_percentage_Hz", statistic=gpu_name, nvidia_gpu="max_freq") == gpu["freq"]["max"]
    assert value(text, "gpuram_kB", statistic=gpu_name, nvidia_gpu="mem") == ram["shared"]
    assert value(text, "ram_kB", statistic="total") == ram["tot"]
    assert value(text, "ram_kB", statistic="lfb") == ram["lfb"]
    assert value(text, "swap_kB", statistic="total") == snapshot["memory"]["SWAP"]["tot"]
    emc = snapshot["memory"]["EMC"]
    assert value(text, "emc_Hz", statistic="total") == emc["cur"]
    assert value(text, "emc_Hz", statistic="used") == emc["max"]
    assert value(text, "emc_Hz", statistic="cached") == emc["min"]
    assert value(text, "integrated_power_mW", statistic="power") == snapshot["power"]["tot"]["power"]
    rail, r = next(iter(snapshot["power"]["rail"].items()))
    assert value(text, "integrated_power", statistic="critical", machine_part=rail) == r["warn"]
    assert value(text, "uptime_s", statistic="alive") == snapshot["uptime"]


def test_offline_temperatures_are_left_out(snapshot):
    text = render(LegacyCollector, snapshot)
    for sensor, s in snapshot["temperature"].items():
        assert has(text, "temperature_C", statistic=sensor) == bool(s["online"])


def test_disk_percent_is_a_percentage(snapshot):
    text = render(LegacyCollector, snapshot)
    d = snapshot["disk"]
    expected = d["used"] / (d["used"] + d["available_no_root"]) * 100
    assert value(text, "disk_GB", mountpoint="percent") == pytest.approx(expected, abs=0.05)
    assert value(text, "disk_GB", mountpoint="total") == pytest.approx(d["total"] * 1024**3 / 1e9)
    assert value(text, "disk_GB", mountpoint="free") == pytest.approx(d["available_no_root"] * 1024**3 / 1e9)


def test_disk_falls_back_to_available(jp7):
    del jp7["disk"]["available_no_root"]
    assert value(render(LegacyCollector, jp7), "disk_GB", mountpoint="free") == pytest.approx(
        JP7["disk"]["available"] * 1024**3 / 1e9
    )


def test_offline_core_is_left_out(jp7):
    jp7["cpu"]["cpu"][2] = {"online": False}
    assert 'core="2"' not in render(LegacyCollector, jp7)


def test_stale_or_missing_is_empty(jp7):
    jp7["time"] = time.time() - 60
    assert "cpu_Hz" not in render(LegacyCollector, jp7)
    assert "cpu_Hz" not in render(LegacyCollector, None)
