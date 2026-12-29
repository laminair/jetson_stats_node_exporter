"""Metrics in the format of releases before 1.0 (--legacy-metrics), for existing dashboards.

Names, labels and units are kept exactly as 0.1.x emitted them, including their quirks
(kHz values in ``*_Hz`` metrics, the swapped ``statistic``/``nvidia_gpu`` labels of the
GPU metrics, ``disk_GB{mountpoint="total"}``). Only the values are fixed:

- they are current (0.1.x served the first jtop reading forever),
- offline temperature sensors are left out instead of reporting -256,
- ``disk_GB{mountpoint="percent"}`` is a percentage (0.1.x divided it by 1e9),
- disk values describe the host also in a container (with --rootfs, see README).

This module will be removed in a later major release. Use the jetson_* metrics.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from typing import Any

from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector

from .collector import DISK_UNITS, _dict, _list, _num, _str


class LegacyCollector(Collector):
    def __init__(self, snapshot: Callable[[], dict[str, Any] | None], max_age: float = 15.0) -> None:
        self._snapshot = snapshot
        self._max_age = max_age

    def describe(self):
        return []

    def collect(self) -> Iterator:
        snap = self._snapshot()
        if not isinstance(snap, dict) or _num(snap.get("time")) is None or time.time() - snap["time"] > self._max_age:
            return  # stale: nothing (jetson_up from the main collector says why)
        mem, gpus = _dict(snap.get("memory")), _dict(snap.get("gpu"))
        ram = _dict(mem.get("RAM"))
        yield self._cpu(_dict(snap.get("cpu")))
        yield self._gpu(gpus)
        yield self._ram(ram)
        yield self._gpuram(gpus, ram)
        yield self._swap(_dict(mem.get("SWAP")))
        yield self._emc(_dict(mem.get("EMC")))
        yield self._temperature(_dict(snap.get("temperature")))
        yield from self._power(_dict(snap.get("power")))
        yield self._disk(_dict(snap.get("disk")))
        yield self._uptime(snap.get("uptime"))

    @staticmethod
    def _add(fam: GaugeMetricFamily, labels: list[str], value: Any) -> None:
        if (v := _num(value)) is not None:
            fam.add_metric(labels, v)

    def _cpu(self, cpu: dict) -> GaugeMetricFamily:
        g = GaugeMetricFamily(
            "cpu",
            "CPU Statistics from Jetson Stats (ARMv8 Processor rev 1 (v8l))",
            labels=["core", "statistic"],
            unit="Hz",
        )
        for i, core in enumerate(_list(cpu.get("cpu"))):
            core = _dict(core)
            if core.get("online") is not True:
                continue
            f = _dict(core.get("freq"))
            self._add(g, [str(i), "freq"], f.get("cur"))
            self._add(g, [str(i), "min_freq"], f.get("min"))
            self._add(g, [str(i), "max_freq"], f.get("max"))
            self._add(g, [str(i), "val"], core.get("idle"))
        return g

    def _gpu(self, gpus: dict) -> GaugeMetricFamily:
        g = GaugeMetricFamily(
            "gpu_utilization_percentage",
            "GPU Statistics from Jetson Stats",
            labels=["statistic", "nvidia_gpu"],
            unit="Hz",
        )
        for name, gpu in gpus.items():
            name = str(name)
            f = _dict(_dict(gpu).get("freq"))
            self._add(g, [name, "freq"], f.get("cur"))
            self._add(g, [name, "min_freq"], f.get("min"))
            self._add(g, [name, "max_freq"], f.get("max"))
        return g

    def _ram(self, ram: dict) -> GaugeMetricFamily:
        g = GaugeMetricFamily("ram", "Memory Statistics from Jetson Stats (unit: kB)", labels=["statistic"], unit="kB")
        for label, key in (
            ("total", "tot"),
            ("used", "used"),
            ("buffers", "buffers"),
            ("cached", "cached"),
            ("lfb", "lfb"),
            ("free", "free"),
        ):
            self._add(g, [label], ram.get(key))
        return g

    def _gpuram(self, gpus: dict, ram: dict) -> GaugeMetricFamily:
        g = GaugeMetricFamily(
            "gpuram", "Video Memory Statistics from Jetson Stats", labels=["statistic", "nvidia_gpu"], unit="kB"
        )
        for name in gpus:
            self._add(g, [str(name), "mem"], ram.get("shared"))
        return g

    def _swap(self, swap: dict) -> GaugeMetricFamily:
        g = GaugeMetricFamily("swap", "Swap Statistics from Jetson Stats", labels=["statistic"], unit="kB")
        for label, key in (("total", "tot"), ("used", "used"), ("cached", "cached")):
            self._add(g, [label], swap.get(key))
        return g

    def _emc(self, emc: dict) -> GaugeMetricFamily:
        # 0.1.x labels: total = current clock, used = maximum, cached = minimum (kHz).
        g = GaugeMetricFamily("emc", "EMC Statistics from Jetson Stats", labels=["statistic"], unit="Hz")
        for label, key in (("total", "cur"), ("used", "max"), ("cached", "min")):
            self._add(g, [label], emc.get(key))
        return g

    def _temperature(self, temps: dict) -> GaugeMetricFamily:
        g = GaugeMetricFamily(
            "temperature", "Temperature Statistics from Jetson Stats (unit: °C)", labels=["statistic"], unit="C"
        )
        for sensor, s in temps.items():
            s = _dict(s)
            if s.get("online") is True and (v := _num(s.get("temp"))) is not None and v > -100:
                g.add_metric([str(sensor)], v)
        return g

    def _power(self, power: dict) -> Iterator[GaugeMetricFamily]:
        rails = GaugeMetricFamily(
            "integrated_power",
            "Power Statistics from internal power sensors (unit: mW/mV/mA)",
            labels=["statistic", "machine_part"],
        )
        for part, r in _dict(power.get("rail")).items():
            part, r = str(part), _dict(r)
            for label, key in (
                ("voltage", "volt"),
                ("current", "curr"),
                ("critical", "warn"),
                ("power", "power"),
                ("avg_power", "avg"),
            ):
                self._add(rails, [label, part], r.get(key))
        yield rails
        tot = GaugeMetricFamily(
            "integrated_power",
            "Power Statistics from internal power sensors (unit: mW)",
            labels=["statistic"],
            unit="mW",
        )
        t = _dict(power.get("tot"))
        self._add(tot, ["power"], t.get("power"))
        self._add(tot, ["avg_power"], t.get("avg"))
        yield tot

    def _disk(self, disk: dict) -> GaugeMetricFamily:
        g = GaugeMetricFamily(
            "disk", "Local Storage Statistics from Jetson Stats (unit: GB)", labels=["mountpoint"], unit="GB"
        )
        scale = DISK_UNITS.get(_str(disk.get("unit")))
        # psutil semantics as in 0.1.x: free = space for unprivileged users
        total, used, avail = (_num(disk.get(k)) for k in ("total", "used", "available_no_root"))
        if avail is None:
            avail = _num(disk.get("available"))
        if scale and total is not None and used is not None and avail is not None:
            g.add_metric(["total"], total * scale / 1e9)
            g.add_metric(["used"], used * scale / 1e9)
            g.add_metric(["free"], avail * scale / 1e9)
            # psutil semantics (as 0.1.x): used / (used + free) * 100
            if used + avail > 0:
                g.add_metric(["percent"], round(used / (used + avail) * 100, 1))
        return g

    def _uptime(self, uptime: Any) -> GaugeMetricFamily:
        g = GaugeMetricFamily("uptime", "Machine Uptime Statistics from Jetson Stats", labels=["statistic"], unit="s")
        self._add(g, ["alive"], uptime)
        return g
