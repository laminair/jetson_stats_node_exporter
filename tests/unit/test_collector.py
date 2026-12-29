"""jetson_* metrics (JetsonCollector) for each recorded reading."""

import copy
import time

import pytest
from helpers import has, load, render, value

from jetson_stats_node_exporter.collector import LFB_BLOCK_BYTES, JetsonCollector

JP7 = load("jp7_jtop7")
JP6 = load("jp6_jtop4")


# --- freshness ---------------------------------------------------------------------


def test_no_data_only_up():
    text = render(JetsonCollector, None)
    assert value(text, "jetson_up") == 0.0
    assert text.count("\njetson_") == 0 or "jetson_gpu" not in text


def test_stale_data_is_not_exported(jp7):
    jp7["time"] = time.time() - 60
    text = render(JetsonCollector, jp7, max_age=15)
    assert value(text, "jetson_up") == 0.0
    assert "jetson_temperature_celsius" not in text


def test_fresh_data_is_exported(snapshot):
    text = render(JetsonCollector, snapshot)
    assert value(text, "jetson_up") == 1.0


# --- release and board -------------------------------------------------------------


@pytest.mark.parametrize(
    ("fixture", "jetpack", "l4t"), [("jp7_jtop7", "7.2.2", "39.2.2"), ("jp6_jtop4", "6.2", "36.4.3")]
)
def test_info(fixture, jetpack, l4t):
    from helpers import fresh

    text = render(JetsonCollector, fresh(load(fixture)))
    assert (
        value(
            text,
            "jetson_info",
            jetpack=jetpack,
            l4t=l4t,
            model="NVIDIA Jetson (test fixture)",
            module="NVIDIA Jetson module (test fixture)",
            soc="tegra234",
            cuda_arch="8.7",
        )
        == 1.0
    )


def test_libraries_skip_non_strings(jp6):
    text = render(JetsonCollector, jp6)
    assert has(text, "jetson_library_info", library="CUDA", version="12.6.68")
    assert 'library="OpenCV-Cuda"' not in text  # False in jtop, not a version


# --- CPU ---------------------------------------------------------------------------


def test_cpu(snapshot):
    text = render(JetsonCollector, snapshot)
    for i, core in enumerate(snapshot["cpu"]["cpu"]):
        assert value(text, "jetson_cpu_online", cpu=str(i)) == 1.0
        assert value(text, "jetson_cpu_frequency_hertz", cpu=str(i)) == core["freq"]["cur"] * 1000
        assert value(text, "jetson_cpu_frequency_max_hertz", cpu=str(i)) == core["freq"]["max"] * 1000
        assert value(text, "jetson_cpu_load_ratio", cpu=str(i)) == pytest.approx((100 - core["idle"]) / 100)


def test_offline_core(jp7):
    jp7["cpu"]["cpu"][3] = {"online": False}
    text = render(JetsonCollector, jp7)
    assert value(text, "jetson_cpu_online", cpu="3") == 0.0
    assert not has(text, "jetson_cpu_frequency_hertz", cpu="3")
    assert not has(text, "jetson_cpu_load_ratio", cpu="3")


# --- GPU and memory ----------------------------------------------------------------


def test_gpu(snapshot):
    text = render(JetsonCollector, snapshot)
    ((name, gpu),) = snapshot["gpu"].items()
    assert value(text, "jetson_gpu_frequency_hertz", gpu=name) == gpu["freq"]["cur"] * 1000
    assert value(text, "jetson_gpu_frequency_min_hertz", gpu=name) == gpu["freq"]["min"] * 1000
    assert value(text, "jetson_gpu_load_ratio", gpu=name) == gpu["status"]["load"] / 100
    assert value(text, "jetson_gpu_railgated", gpu=name) == float(gpu["status"]["railgate"])


def test_gpu_name_from_jtop4():
    from helpers import fresh

    assert has(render(JetsonCollector, fresh(JP6)), "jetson_gpu_frequency_hertz", gpu="ga10b")


def test_memory(snapshot):
    text = render(JetsonCollector, snapshot)
    ram, swap = snapshot["memory"]["RAM"], snapshot["memory"]["SWAP"]
    assert value(text, "jetson_memory_ram_total_bytes") == ram["tot"] * 1024
    assert value(text, "jetson_memory_ram_used_bytes") == ram["used"] * 1024
    assert value(text, "jetson_memory_swap_total_bytes") == swap["tot"] * 1024
    assert value(text, "jetson_memory_gpu_bytes") == ram["shared"] * 1024
    assert value(text, "jetson_memory_largest_free_block_bytes") == ram["lfb"] * LFB_BLOCK_BYTES


def test_ram_available_only_with_jtop7(jp7, jp6):
    assert has(render(JetsonCollector, jp7), "jetson_memory_ram_available_bytes")
    assert not has(render(JetsonCollector, jp6), "jetson_memory_ram_available_bytes")


def test_emc(snapshot):
    text = render(JetsonCollector, snapshot)
    emc = snapshot["memory"]["EMC"]
    assert value(text, "jetson_emc_frequency_hertz") == emc["cur"] * 1000
    assert value(text, "jetson_emc_frequency_max_hertz") == emc["max"] * 1000
    assert value(text, "jetson_emc_load_ratio") == pytest.approx(emc["val"] / 100)


def test_emc_offline(jp7):
    jp7["memory"]["EMC"]["online"] = False
    assert "jetson_emc" not in render(JetsonCollector, jp7)


# --- engines, power, temperatures, fan ----------------------------------------------


def test_engines(snapshot):
    text = render(JetsonCollector, snapshot)
    for group, members in snapshot["engine"].items():
        for name, eng in members.items():
            assert value(text, "jetson_engine_online", group=group, engine=name) == float(eng["online"])
            assert value(text, "jetson_engine_frequency_hertz", group=group, engine=name) == eng["cur"] * 1000


def test_power(snapshot):
    text = render(JetsonCollector, snapshot)
    for rail, r in snapshot["power"]["rail"].items():
        assert value(text, "jetson_rail_power_watts", rail=rail) == pytest.approx(r["power"] / 1000)
        assert value(text, "jetson_rail_voltage_volts", rail=rail) == pytest.approx(r["volt"] / 1000)
        assert value(text, "jetson_rail_current_amperes", rail=rail) == pytest.approx(r["curr"] / 1000)
    assert value(text, "jetson_power_total_watts") == pytest.approx(snapshot["power"]["tot"]["power"] / 1000)


def test_offline_rail_is_left_out(jp7):
    rail = next(iter(jp7["power"]["rail"]))
    jp7["power"]["rail"][rail]["online"] = False
    assert f'rail="{rail}"' not in render(JetsonCollector, jp7)


def test_temperatures(snapshot):
    text = render(JetsonCollector, snapshot)
    for sensor, s in snapshot["temperature"].items():
        if s["online"]:
            assert value(text, "jetson_temperature_celsius", sensor=sensor) == s["temp"]
        else:  # issue #29: offline sensors report -256 in jtop
            assert not has(text, "jetson_temperature_celsius", sensor=sensor)
    assert "-256" not in text


def test_gpu_sensor_offline_jtop4(jp6):
    text = render(JetsonCollector, jp6)
    assert not has(text, "jetson_temperature_celsius", sensor="GPU")
    assert value(text, "jetson_temperature_celsius", sensor="Tboard") == 25.0


def test_fan(snapshot):
    text = render(JetsonCollector, snapshot)
    for name, fan in snapshot["fan"].items():
        for i, speed in enumerate(fan["speed"]):
            assert value(text, "jetson_fan_speed_ratio", fan=name, index=str(i)) == pytest.approx(speed / 100)
        for i, rpm in enumerate(fan["rpm"]):
            assert value(text, "jetson_fan_rpm", fan=name, index=str(i)) == rpm


# --- disk, modes, uptime ------------------------------------------------------------


def test_disk_jtop_format(snapshot):
    text = render(JetsonCollector, snapshot)
    d = snapshot["disk"]
    assert value(text, "jetson_disk_root_total_bytes") == pytest.approx(d["total"] * 1024**3)
    assert value(text, "jetson_disk_root_available_bytes") == pytest.approx(d["available_no_root"] * 1024**3)


def test_disk_bytes(jp7):
    jp7["disk"] = {"total": 1000, "used": 400, "available": 600, "available_no_root": 550, "unit": "B"}
    text = render(JetsonCollector, jp7)
    assert value(text, "jetson_disk_root_total_bytes") == 1000
    assert value(text, "jetson_disk_root_used_bytes") == 400
    assert value(text, "jetson_disk_root_available_bytes") == 550


def test_disk_unknown_unit_is_skipped(jp7):
    jp7["disk"]["unit"] = "parsec"
    assert "jetson_disk" not in render(JetsonCollector, jp7)


def test_modes_and_uptime(snapshot):
    text = render(JetsonCollector, snapshot)
    assert value(text, "jetson_power_mode", mode="MAXN") == 0.0
    assert value(text, "jetson_clocks_enabled") == float(snapshot["jetson_clocks"])
    assert value(text, "jetson_uptime_seconds") == snapshot["uptime"]


def test_no_nvpmodel(jp7):
    jp7["nvpmodel"] = None
    assert "jetson_power_mode" not in render(JetsonCollector, jp7)


def test_snapshot_is_not_modified(jp7):
    before = copy.deepcopy(jp7)
    render(JetsonCollector, jp7)
    assert jp7 == before


def test_failing_section_does_not_break_the_scrape(jp7, monkeypatch, caplog):
    def boom(board):
        raise RuntimeError("unexpected jtop format")
        yield  # pragma: no cover

    monkeypatch.setattr(JetsonCollector, "_board", staticmethod(boom))
    text = render(JetsonCollector, jp7)
    assert "jetson_info" not in text
    assert value(text, "jetson_up") == 1.0
    assert has(text, "jetson_cpu_online", cpu="0")
    assert "skipping section board" in caplog.text
