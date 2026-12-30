"""Data source: a background thread that keeps a jtop client open and stores the
latest readings as a plain dict (so the collectors can be tested without a Jetson).

The jtop client must stay connected: a jtop object that has left its ``with`` block keeps
returning its last reading forever (the cause of frozen metrics before 1.0).

The jtop service (jtop.service, socket /run/jtop.sock) does the actual reading of
sysfs/debugfs; jtop hides the differences between JetPack 6 and 7.
"""

from __future__ import annotations

import copy
import logging
import os
import re
import threading
import time
from typing import Any

log = logging.getLogger(__name__)


def disk_usage(rootfs: str = "/") -> dict[str, Any]:
    """Usage of the filesystem mounted at `rootfs`, in bytes.

    Measured here and not taken from jtop: jtop's ``disk`` is also measured in the client
    process (os.statvfs), so inside a container it would describe the container. Mount
    the host's / into the container (e.g. at /host) and pass --rootfs /host instead.
    """
    st = os.statvfs(rootfs)
    return {
        "total": st.f_frsize * st.f_blocks,
        "used": st.f_frsize * (st.f_blocks - st.f_bfree),
        "available": st.f_frsize * st.f_bfree,
        "available_no_root": st.f_frsize * st.f_bavail,  # what df shows as "Avail"
        "unit": "B",
    }


_jetpack_cache: dict[str, tuple[float, str]] = {}


def jetpack_version(rootfs: str = "/") -> str:
    """JetPack release from the installed ``nvidia-jetpack`` package (e.g. "6.2.1"), or "".

    Fallback for the ``jetpack`` label: jtop maps the L4T release to a JetPack release
    with a built-in table, so an older jetson-stats leaves it empty for newer L4T
    releases (jetson-stats 4.3.2 on L4T 36.4.7). Read from the dpkg database under
    `rootfs` (in a container: the host's), and parsed again only when that file changes.
    """
    path = os.path.join(rootfs, "var/lib/dpkg/status")
    try:
        mtime = os.stat(path).st_mtime
    except OSError:
        return ""
    cached = _jetpack_cache.get(path)
    if cached and cached[0] == mtime:
        return cached[1]
    version = ""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            fields: dict[str, str] = {}
            for line in [*f, "\n"]:  # the extra blank line ends the last paragraph
                if line.strip():
                    key, sep, value = line.partition(":")
                    if sep and not line[0].isspace():
                        fields[key] = value.strip()
                    continue
                if fields.get("Package") == "nvidia-jetpack" and fields.get("Status", "").endswith(" installed"):
                    m = re.match(r"\d+(?:\.\d+)*", fields.get("Version", ""))
                    version = m.group(0) if m else ""
                    break
                fields = {}
    except OSError as exc:
        log.debug("cannot read %s: %s", path, exc)
    _jetpack_cache[path] = (mtime, version)
    return version


def take_snapshot(jetson: Any, rootfs: str = "/") -> dict[str, Any]:
    """Copy everything the collector needs out of a connected jtop object."""
    snap: dict[str, Any] = {"time": time.time()}

    def plain(obj: Any) -> Any:
        # gpu, memory and fan are jtop interface objects (GenericInterface) that proxy the
        # service and cannot be deep-copied; they expose items() like a dict.
        if not isinstance(obj, dict) and hasattr(obj, "items"):
            obj = dict(obj.items())
        return copy.deepcopy(obj)

    def grab(name: str, fn) -> None:
        try:
            snap[name] = plain(fn())
        except Exception as exc:  # one broken reading must not hide the others
            log.debug("jtop: %s not available: %s", name, exc)

    grab("board", lambda: jetson.board)
    grab("cpu", lambda: jetson.cpu)
    grab("gpu", lambda: jetson.gpu)
    grab("memory", lambda: jetson.memory)
    grab("power", lambda: jetson.power)
    grab("temperature", lambda: jetson.temperature)
    grab("fan", lambda: jetson.fan)
    grab("engine", lambda: jetson.engine)
    grab("disk", lambda: disk_usage(rootfs))
    grab("nvpmodel", lambda: {"name": jetson.nvpmodel.name, "id": jetson.nvpmodel.id} if jetson.nvpmodel else None)
    grab("jetson_clocks", lambda: bool(jetson.jetson_clocks))
    grab("uptime", lambda: jetson.uptime.total_seconds())
    hw = snap.get("board", {}).get("hardware") if isinstance(snap.get("board"), dict) else None
    if isinstance(hw, dict) and not hw.get("Jetpack"):
        hw["Jetpack"] = jetpack_version(rootfs)
    return snap


PERMISSION_HINT = (
    "no access to the jtop socket (/run/jtop.sock, group jtop): run the exporter in the jtop group; "
    'in Docker add --group-add "$(getent group jtop | cut -d: -f3)"'
)


class JtopSource:
    """Runs jtop in a thread and reconnects when the jtop service restarts."""

    def __init__(self, interval: float = 1.0, retry: float = 10.0, rootfs: str = "/") -> None:
        self.rootfs = rootfs
        self.interval = interval
        self.retry = retry
        self._lock = threading.Lock()
        self._snapshot: dict[str, Any] | None = None
        self._thread = threading.Thread(target=self._run, name="jtop", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def snapshot(self) -> dict[str, Any] | None:
        with self._lock:
            return self._snapshot

    def _run(self) -> None:
        while True:
            try:
                from jtop import jtop  # imported here: jetson-stats is only usable on a Jetson
            except ImportError as exc:
                log.error("jetson-stats is not installed (%s); install it next to the exporter", exc)
                time.sleep(self.retry)
                continue
            try:
                with jtop(interval=self.interval) as jetson:
                    log.info("connected to jtop service")
                    while jetson.ok():
                        snap = take_snapshot(jetson, self.rootfs)
                        with self._lock:
                            self._snapshot = snap
            except Exception as exc:
                log.warning("jtop connection failed: %s (retry in %.0fs)", exc, self.retry)
                if "can't access" in str(exc) or isinstance(exc, PermissionError):
                    log.warning(PERMISSION_HINT)
            time.sleep(self.retry)
