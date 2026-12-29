"""Start the real exporter as a process, with the fake jtop client, and scrape it."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request

import pytest
from helpers import FAKES, FIXTURE_FILES, ROOT


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Exporter:
    def __init__(self, args, env, port):
        self.port = port
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "jetson_stats_node_exporter", *args],
            env=env,
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        # read the output while the process runs, so tests can wait for a log line
        self._lines: list[str] = []
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self) -> None:
        assert self.proc.stdout is not None
        with self.proc.stdout:
            for line in self.proc.stdout:
                self._lines.append(line)

    def metrics(self) -> str:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/metrics", timeout=2) as r:
            return r.read().decode()

    def wait_for(self, predicate, timeout=10.0) -> str:
        """Scrape until predicate(text) holds; returns that text."""
        deadline, last = time.time() + timeout, ""
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise AssertionError(f"exporter exited with {self.proc.returncode}:\n{self.output()}")
            try:
                last = self.metrics()
                if predicate(last):
                    return last
            except OSError:
                pass
            time.sleep(0.1)
        raise AssertionError(f"condition not met within {timeout}s; last scrape:\n{last[:2000]}")

    def stop(self, sig=None) -> int:
        if self.proc.poll() is None:
            self.proc.send_signal(sig) if sig else self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.output()
        return self.proc.returncode

    def output(self) -> str:
        """What the process printed so far (everything, once it has exited)."""
        if self.proc.poll() is not None:
            self._reader.join(5)
        return "".join(self._lines)

    def wait_for_log(self, text: str, timeout: float = 15.0) -> str:
        """Wait until the process has printed text; returns the output so far."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if text in self.output():
                return self.output()
            time.sleep(0.1)
        raise AssertionError(f"{text!r} not printed within {timeout}s:\n{self.output()}")


@pytest.fixture
def exporter(tmp_path):
    """exporter(*args, fixture=..., fake=True) -> running Exporter; stopped after the test.
    The "service down" switch is tmp_path / "jtop-down"."""
    started = []

    def start(*args, fixture="jp7_jtop7", fake=True, port=None, extra_path=None):
        port = port or free_port()
        env = dict(os.environ)
        paths = ([extra_path] if extra_path else []) + ([str(FAKES)] if fake else []) + [str(ROOT)]
        env.update(
            PYTHONPATH=os.pathsep.join(paths),
            FAKE_JTOP_FIXTURE=str(FIXTURE_FILES[fixture]),
            FAKE_JTOP_TICK="0.05",
            FAKE_JTOP_DOWN=str(tmp_path / "jtop-down"),
            PYTHONUNBUFFERED="1",
        )
        exp = Exporter(["--listen-address", "127.0.0.1", "--port", str(port), "--interval", "0.5", *args], env, port)
        started.append(exp)
        return exp

    yield start
    for exp in started:
        exp.stop()
