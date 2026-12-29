"""Prometheus collector for NVIDIA Jetson metrics (jetson_* names).

Everything jtop knows: CPU, GPU, RAM/swap, memory controller (EMC), accelerator
engines, power rails, temperatures, fan, root disk, power mode and release info.
It works standalone; next to the official node_exporter it adds what node_exporter
cannot see (GPU, EMC, engines, rails as computed by jtop, nvpmodel).

Units follow Prometheus conventions (hertz, watts, volts, amperes, bytes, ratios 0-1).
jtop reports frequencies in kHz, power in mW, voltage in mV, current in mA, memory
in kB and loads in percent.

jtop's output differs between modules, JetPack lines and jetson-stats versions, and
single readings fail now and then. Every access therefore tolerates missing keys and
values of the wrong type (_dict, _list, _num): a malformed field drops only the
metric it feeds, never the scrape.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable, Iterator
from typing import Any

from prometheus_client.core import GaugeMetricFamily, InfoMetricFamily
from prometheus_client.registry import Collector

log = logging.getLogger(__name__)

KHZ = 1000.0
KIB = 1024.0
DISK_UNITS = {"B": 1.0, "k": 1024.0, "M": 1024.0**2, "G": 1024.0**3, "T": 1024.0**4}  # jtop disk units
LFB_BLOCK_BYTES = 4 * 1024 * 1024  # jtop's "lfb" counts free 4 MiB blocks


def _num(value: Any) -> float | None:
    """A finite number (bools count as 0/1), else None."""
    if isinstance(value, (bool, int, float)) and math.isfinite(value):
        return float(value)
    return None


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _str(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _gauge(name: str, help_text: str, value: Any, scale: float = 1.0) -> Iterator[GaugeMetricFamily]:
    """A single unlabelled gauge, only if `value` is a number."""
    if (v := _num(value)) is not None:
        g = GaugeMetricFamily(name, help_text)
        g.add_metric([], v * scale)
        yield g


class JetsonCollector(Collector):
    def __init__(self, snapshot: Callable[[], dict[str, Any] | None], max_age: float = 15.0) -> None:
        self._snapshot = snapshot
        self._max_age = max_age

    def describe(self):  # no fixed description: metrics depend on the device
        return []

    def collect(self) -> Iterator:
        snap = self._snapshot()
        snap = snap if isinstance(snap, dict) else None
        fresh = snap is not None and _num(snap.get("time")) is not None and time.time() - snap["time"] <= self._max_age
        up = GaugeMetricFamily("jetson_up", "1 if fresh data from the jtop service is available")
        up.add_metric([], 1.0 if fresh else 0.0)
        yield up
        if not fresh or snap is None:
            return
        data: dict[str, Any] = snap

        sections: list[tuple[str, Callable[[], Iterator]]] = [
            ("board", lambda: self._board(_dict(data.get("board")))),
            ("cpu", lambda: self._cpu(_dict(data.get("cpu")))),
            ("gpu", lambda: self._gpu(_dict(data.get("gpu")))),
            ("memory", lambda: self._memory(_dict(data.get("memory")))),
            ("engine", lambda: self._engines(_dict(data.get("engine")))),
            ("power", lambda: self._power(_dict(data.get("power")))),
            ("temperature", lambda: self._temperature(_dict(data.get("temperature")))),
            ("fan", lambda: self._fan(_dict(data.get("fan")))),
            ("disk", lambda: self._disk(_dict(data.get("disk")))),
            ("modes", lambda: self._modes(data)),
        ]
        for name, section in sections:
            try:
                # materialise first: a failing section must not leave half its families behind
                families = list(section())
            except Exception:  # safety net, the accessors above should make this unreachable
                log.exception("skipping section %s of this reading", name)
                continue
            yield from families

    # --- sections -------------------------------------------------------------------

    @staticmethod
    def _board(board: dict) -> Iterator:
        hw = _dict(board.get("hardware"))
        info = InfoMetricFamily("jetson", "Jetson board and software release")
        info.add_metric(
            [],
            {
                "model": _str(hw.get("Model")),
                "module": _str(hw.get("Module")),
                "soc": _str(hw.get("SoC")),
                "cuda_arch": _str(hw.get("CUDA Arch BIN")),
                "l4t": _str(hw.get("L4T")),
                "jetpack": _str(hw.get("Jetpack")),
            },
        )
        yield info
        libs = InfoMetricFamily("jetson_library", "Installed NVIDIA library versions", labels=["library"])
        for name, version in _dict(board.get("libraries")).items():
            if isinstance(version, str) and version:
                libs.add_metric([str(name)], {"version": version})
        yield libs

    @staticmethod
    def _cpu(cpu: dict) -> Iterator:
        # Per-core load and clocks. (node_exporter's cpufreq collector fails on L4T kernels:
        # cpufreq/stats/trans_table is larger than a page.)
        online = GaugeMetricFamily("jetson_cpu_online", "1 if the CPU core is online", labels=["cpu"])
        load = GaugeMetricFamily("jetson_cpu_load_ratio", "CPU core load (0-1, 1 - idle)", labels=["cpu"])
        freq = GaugeMetricFamily("jetson_cpu_frequency_hertz", "Current CPU core clock", labels=["cpu"])
        fmin = GaugeMetricFamily(
            "jetson_cpu_frequency_min_hertz", "Minimum CPU core clock (governor limit)", labels=["cpu"]
        )
        fmax = GaugeMetricFamily(
            "jetson_cpu_frequency_max_hertz", "Maximum CPU core clock (governor limit)", labels=["cpu"]
        )
        for i, core in enumerate(_list(cpu.get("cpu"))):
            core = _dict(core)
            label = [str(i)]
            is_online = core.get("online") is True
            online.add_metric(label, 1.0 if is_online else 0.0)
            if not is_online:
                continue
            if (v := _num(core.get("idle"))) is not None:
                load.add_metric(label, min(1.0, max(0.0, (100.0 - v) / 100.0)))
            f = _dict(core.get("freq"))
            for fam, key in ((freq, "cur"), (fmin, "min"), (fmax, "max")):
                if (v := _num(f.get(key))) is not None:
                    fam.add_metric(label, v * KHZ)
        yield from (online, load, freq, fmin, fmax)

    @staticmethod
    def _gpu(gpus: dict) -> Iterator:
        load = GaugeMetricFamily("jetson_gpu_load_ratio", "GPU load (0-1)", labels=["gpu"])
        freq = GaugeMetricFamily("jetson_gpu_frequency_hertz", "Current GPU clock", labels=["gpu"])
        fmin = GaugeMetricFamily("jetson_gpu_frequency_min_hertz", "Minimum GPU clock", labels=["gpu"])
        fmax = GaugeMetricFamily("jetson_gpu_frequency_max_hertz", "Maximum GPU clock", labels=["gpu"])
        gated = GaugeMetricFamily(
            "jetson_gpu_railgated", "1 if the GPU is power-gated (idle, switched off)", labels=["gpu"]
        )
        for name, gpu in gpus.items():
            gpu = _dict(gpu)
            status, f = _dict(gpu.get("status")), _dict(gpu.get("freq"))
            label = [str(name)]
            if (v := _num(status.get("load"))) is not None:
                load.add_metric(label, min(1.0, max(0.0, v / 100.0)))
            if isinstance(status.get("railgate"), bool):
                gated.add_metric(label, float(status["railgate"]))
            for fam, key in ((freq, "cur"), (fmin, "min"), (fmax, "max")):
                if (v := _num(f.get(key))) is not None:
                    fam.add_metric(label, v * KHZ)
        yield from (load, freq, fmin, fmax, gated)

    @staticmethod
    def _memory(mem: dict) -> Iterator:
        ram, swap, emc = _dict(mem.get("RAM")), _dict(mem.get("SWAP")), _dict(mem.get("EMC"))
        for section, prefix, label, fields in (
            (ram, "jetson_memory_ram", "RAM", ("total", "used", "free", "available", "buffers", "cached")),
            (swap, "jetson_memory_swap", "Swap", ("total", "used", "cached")),
        ):
            for field in fields:
                key = "tot" if field == "total" else field
                yield from _gauge(f"{prefix}_{field}_bytes", f"{label} {field} (jtop)", section.get(key), KIB)
        yield from _gauge(
            "jetson_memory_gpu_bytes",
            "Memory allocated by the GPU / NvMap (jtop 'shared'), part of RAM used",
            ram.get("shared"),
            KIB,
        )
        yield from _gauge(
            "jetson_memory_largest_free_block_bytes",
            "Largest free contiguous memory block (jtop 'lfb')",
            ram.get("lfb"),
            LFB_BLOCK_BYTES,
        )
        if emc.get("online", True) is not False:
            yield from _gauge(
                "jetson_emc_frequency_hertz", "Current memory controller (EMC) clock", emc.get("cur"), KHZ
            )
            yield from _gauge(
                "jetson_emc_frequency_max_hertz", "Maximum memory controller (EMC) clock", emc.get("max"), KHZ
            )
            if (v := _num(emc.get("val"))) is not None:
                yield from _gauge(
                    "jetson_emc_load_ratio", "Memory controller (EMC) load (0-1)", min(1.0, max(0.0, v / 100.0))
                )

    @staticmethod
    def _engines(engines: dict) -> Iterator:
        online = GaugeMetricFamily(
            "jetson_engine_online", "1 if the accelerator engine is powered", labels=["group", "engine"]
        )
        freq = GaugeMetricFamily(
            "jetson_engine_frequency_hertz", "Current clock of the accelerator engine", labels=["group", "engine"]
        )
        for group, members in engines.items():
            for name, eng in _dict(members).items():
                eng = _dict(eng)
                label = [str(group), str(name)]
                if isinstance(eng.get("online"), bool):
                    online.add_metric(label, float(eng["online"]))
                if (v := _num(eng.get("cur"))) is not None:
                    freq.add_metric(label, v * KHZ)
        yield from (online, freq)

    @staticmethod
    def _power(power: dict) -> Iterator:
        watts = GaugeMetricFamily("jetson_rail_power_watts", "Power of the rail", labels=["rail"])
        avg = GaugeMetricFamily("jetson_rail_power_average_watts", "Average power of the rail (jtop)", labels=["rail"])
        volts = GaugeMetricFamily("jetson_rail_voltage_volts", "Voltage of the rail", labels=["rail"])
        amps = GaugeMetricFamily("jetson_rail_current_amperes", "Current of the rail", labels=["rail"])
        for rail, r in _dict(power.get("rail")).items():
            r = _dict(r)
            if r.get("online", True) is False:
                continue
            for fam, key in ((watts, "power"), (avg, "avg"), (volts, "volt"), (amps, "curr")):
                if (v := _num(r.get(key))) is not None:
                    fam.add_metric([str(rail)], v * 0.001)
        yield from (watts, avg, volts, amps)
        tot = _dict(power.get("tot"))
        yield from _gauge("jetson_power_total_watts", "Total board power (jtop)", tot.get("power"), 0.001)
        yield from _gauge("jetson_power_total_average_watts", "Average total board power (jtop)", tot.get("avg"), 0.001)

    @staticmethod
    def _temperature(temps: dict) -> Iterator:
        # Sensors marked offline report -256 in jtop: left out. The GPU and CV sensors are
        # offline while their rail is power-gated (idle), so they come and go; use "tj"
        # (junction, hottest point) for alerts.
        t = GaugeMetricFamily("jetson_temperature_celsius", "Temperature reported by jtop", labels=["sensor"])
        for sensor, s in temps.items():
            s = _dict(s)
            if s.get("online") is True and (v := _num(s.get("temp"))) is not None and v > -100:
                t.add_metric([str(sensor)], v)
        yield t

    @staticmethod
    def _fan(fans: dict) -> Iterator:
        speed = GaugeMetricFamily("jetson_fan_speed_ratio", "Fan speed (PWM, 0-1)", labels=["fan", "index"])
        rpm = GaugeMetricFamily("jetson_fan_rpm", "Fan speed in rotations per minute", labels=["fan", "index"])
        for name, f in fans.items():
            f = _dict(f)
            for i, v in enumerate(_list(f.get("speed"))):
                if (n := _num(v)) is not None:
                    speed.add_metric([str(name), str(i)], min(1.0, max(0.0, n / 100.0)))
            for i, v in enumerate(_list(f.get("rpm"))):
                if (n := _num(v)) is not None and n >= 0:
                    rpm.add_metric([str(name), str(i)], n)
        yield from (speed, rpm)

    @staticmethod
    def _disk(disk: dict) -> Iterator:
        # Root filesystem (--rootfs; in a container: the host's / mounted there).
        # "available" = free space for unprivileged users (like df and node_exporter's
        # node_filesystem_avail_bytes); jtop's own "available" includes root-reserved blocks.
        scale = DISK_UNITS.get(_str(disk.get("unit")))
        if scale is None:
            return
        available = disk.get("available_no_root", disk.get("available"))
        yield from _gauge("jetson_disk_root_total_bytes", "Size of the root filesystem", disk.get("total"), scale)
        yield from _gauge("jetson_disk_root_used_bytes", "Used space on the root filesystem", disk.get("used"), scale)
        yield from _gauge(
            "jetson_disk_root_available_bytes",
            "Free space on the root filesystem for unprivileged users",
            available,
            scale,
        )

    @staticmethod
    def _modes(snap: dict) -> Iterator:
        nvp = _dict(snap.get("nvpmodel"))
        if (mode_id := _num(nvp.get("id"))) is not None:
            m = GaugeMetricFamily("jetson_power_mode", "Active nvpmodel power mode (value = mode id)", labels=["mode"])
            m.add_metric([_str(nvp.get("name"))], mode_id)
            yield m
        if isinstance(snap.get("jetson_clocks"), bool):
            yield from _gauge(
                "jetson_clocks_enabled", "1 if jetson_clocks pins the clocks at maximum", snap["jetson_clocks"]
            )
        yield from _gauge("jetson_uptime_seconds", "Uptime reported by jtop", snap.get("uptime"))
