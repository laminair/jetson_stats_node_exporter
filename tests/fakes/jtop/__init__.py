"""Stand-in for the jtop client of jetson-stats, for tests without a Jetson.

It serves a recorded reading (a JSON fixture in the format of
``jetson_stats_node_exporter.source.take_snapshot``) through the same attributes and
object types as the real client: ``gpu``, ``memory`` and ``fan`` are proxy objects that
cannot be deep-copied, ``nvpmodel`` and ``jetson_clocks`` are objects, ``uptime`` is a
timedelta. Values move with every sample (uptime, total power) so tests can see updates.

Controlled through environment variables, so it works in a subprocess as well:

  FAKE_JTOP_FIXTURE  path of the JSON reading (required)
  FAKE_JTOP_TICK     seconds ok() waits per sample (default: the client's interval)
  FAKE_JTOP_DOWN     path of a file; while it exists the "service" is down: connecting
                     raises JtopException and a running client's ok() returns False
"""

from __future__ import annotations

import copy
import json
import os
import time
from datetime import timedelta
from typing import Any

__version__ = "0.0.0-fake"


class JtopException(Exception):  # noqa: N818 (same name as in jetson-stats)
    pass


class _Proxy:
    """Like jtop's GenericInterface: items() and [] work, deepcopy fails."""

    def __init__(self, data: dict) -> None:
        self._data = data

    def items(self):
        return self._data.items()

    def keys(self):
        return self._data.keys()

    def __getitem__(self, key):
        return self._data[key]

    def __iter__(self):
        return iter(self._data)

    def __len__(self):
        return len(self._data)

    def __deepcopy__(self, memo):
        raise RuntimeError("jtop proxy objects cannot be copied")


class _NVPModel:
    def __init__(self, data: dict) -> None:
        self.name = data["name"]
        self.id = data["id"]


class _JetsonClocks:
    def __init__(self, on: bool) -> None:
        self._on = on

    def __bool__(self) -> bool:
        return self._on


def _down() -> bool:
    path = os.environ.get("FAKE_JTOP_DOWN")
    return bool(path) and os.path.exists(path)


class jtop:  # noqa: N801 (same name as the real class)
    def __init__(self, interval: float = 1.0) -> None:
        self.interval = interval
        self._tick = float(os.environ.get("FAKE_JTOP_TICK", interval))
        with open(os.environ["FAKE_JTOP_FIXTURE"]) as f:
            self._data: dict[str, Any] = json.load(f)
        self._n = 0
        self._open = False

    # --- connection ---------------------------------------------------------------
    def __enter__(self) -> jtop:
        self.start()
        return self

    def __exit__(self, *exc) -> bool:
        self.close()
        return False

    def start(self) -> None:
        if _down():
            raise JtopException("The jtop.service is not active. Please run: sudo systemctl restart jtop.service")
        self._open = True

    def close(self) -> None:
        self._open = False

    def ok(self) -> bool:
        if not self._open:
            return False
        time.sleep(self._tick)
        if _down():
            self._open = False
            return False
        self._n += 1
        return True

    # --- readings -----------------------------------------------------------------
    def _get(self, key: str, default: Any = None) -> Any:
        return copy.deepcopy(self._data.get(key, default))

    @property
    def board(self):
        return self._get("board", {})

    @property
    def cpu(self):
        return self._get("cpu", {})

    @property
    def gpu(self):
        return _Proxy(self._get("gpu", {}))

    @property
    def memory(self):
        return _Proxy(self._get("memory", {}))

    @property
    def fan(self):
        return _Proxy(self._get("fan", {}))

    @property
    def power(self):
        power = self._get("power", {})
        if "tot" in power:  # moves with every sample
            power["tot"]["power"] = power["tot"].get("power", 0) + self._n % 7
        return power

    @property
    def temperature(self):
        return self._get("temperature", {})

    @property
    def engine(self):
        return self._get("engine", {})

    @property
    def disk(self):
        return self._get("disk", {})

    @property
    def nvpmodel(self):
        data = self._data.get("nvpmodel")
        return _NVPModel(data) if data else None

    @property
    def jetson_clocks(self):
        return _JetsonClocks(bool(self._data.get("jetson_clocks")))

    @property
    def uptime(self):
        return timedelta(seconds=float(self._data.get("uptime", 0)) + self._n * self.interval)

    @property
    def stats(self):  # used by the 0.1.x reference exporter
        return {"time": time.time(), "uptime": self.uptime}
