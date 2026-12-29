"""The Docker image, built and run for real (CI builds it once per jetson-stats line).

    docker build --build-arg JTOP_VERSION=7.3.0 -t jsne:test .
    JSNE_IMAGE=jsne:test JSNE_JTOP_VERSION=7.3.0 uv run pytest -m docker

Containers get the fake jtop client and a fixture mounted (no Jetson needed); one test
runs the image's real jetson-stats without a jtop service.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import urllib.request
import uuid

import pytest
from helpers import FAKES, FIXTURE_FILES, samples, value

IMAGE = os.environ.get("JSNE_IMAGE", "")
JTOP_VERSION = os.environ.get("JSNE_JTOP_VERSION", "")

pytestmark = [
    pytest.mark.docker,
    pytest.mark.skipif(not IMAGE, reason="set JSNE_IMAGE to the image to test"),
    pytest.mark.skipif(shutil.which("docker") is None, reason="docker not installed"),
]


def docker(*args, check=True, timeout=120) -> subprocess.CompletedProcess:
    r = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise AssertionError(f"docker {' '.join(args)} failed ({r.returncode}):\n{r.stdout}\n{r.stderr}")
    return r


class Container:
    def __init__(self, name: str) -> None:
        self.name = name

    def inspect(self) -> dict:
        return json.loads(docker("inspect", self.name).stdout)[0]

    def url(self) -> str:
        ports = self.inspect()["NetworkSettings"]["Ports"]
        (binding,) = next(v for v in ports.values() if v)
        return f"http://127.0.0.1:{binding['HostPort']}/metrics"

    def metrics(self) -> str:
        with urllib.request.urlopen(self.url(), timeout=3) as r:
            return r.read().decode()

    def wait_for(self, predicate, timeout=30.0) -> str:
        deadline, last = time.time() + timeout, ""
        while time.time() < deadline:
            if not self.inspect()["State"]["Running"]:
                raise AssertionError(f"container stopped:\n{self.logs()}")
            try:
                last = self.metrics()
                if predicate(last):
                    return last
            except (OSError, StopIteration, ValueError):
                pass
            time.sleep(0.25)
        raise AssertionError(f"condition not met in {timeout}s. Last scrape:\n{last[:1500]}\nLogs:\n{self.logs()}")

    def health(self) -> str:
        return self.inspect()["State"].get("Health", {}).get("Status", "none")

    def wait_health(self, status: str, timeout=60.0) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.health() == status:
                return
            time.sleep(0.5)
        health = self.inspect()["State"].get("Health", {})
        raise AssertionError(f"health is {self.health()!r}, wanted {status!r}: {health.get('Log', [])[-3:]}")

    def logs(self) -> str:
        r = docker("logs", self.name, check=False)
        return r.stdout + r.stderr


@pytest.fixture
def run(tmp_path):
    """run(*exporter_args, fixture=..., fake=True, docker_args=[...]) -> Container."""
    names = []
    state = tmp_path / "state"
    state.mkdir()
    state.chmod(0o777)

    def start(*args, fixture="jp7_jtop7", fake=True, docker_args=(), health_interval="1s"):
        name = f"jsne-test-{uuid.uuid4().hex[:8]}"
        cmd = [
            "run",
            "-d",
            "--name",
            name,
            "-p",
            "127.0.0.1::9101",
            "-p",
            "127.0.0.1::9200",
            "--health-interval",
            health_interval,
            "--health-start-period",
            "0s",
            "--health-retries",
            "2",
        ]
        if fake:
            cmd += [
                "-v",
                f"{FAKES}:/fakes:ro",
                "-v",
                f"{FIXTURE_FILES[fixture]}:/fixture.json:ro",
                "-v",
                f"{state}:/state",
                "-e",
                "PYTHONPATH=/fakes",
                "-e",
                "FAKE_JTOP_FIXTURE=/fixture.json",
                "-e",
                "FAKE_JTOP_TICK=0.1",
                "-e",
                "FAKE_JTOP_DOWN=/state/jtop-down",
            ]
        cmd += [*docker_args, IMAGE, *args]
        docker(*cmd)
        names.append(name)
        return Container(name)

    start.state = state
    yield start
    for name in names:
        docker("rm", "-f", name, check=False)


def up(text):
    return "jetson_up 1.0" in text


# --- image contents -------------------------------------------------------------------


def test_metadata():
    info = json.loads(docker("image", "inspect", IMAGE).stdout)[0]
    cfg = info["Config"]
    assert cfg["Entrypoint"] == ["python3", "-m", "jetson_stats_node_exporter"]
    assert cfg["User"] not in ("", "0", "root", "0:0"), "image must not run as root by default"
    assert "9101/tcp" in cfg["ExposedPorts"]
    assert cfg["Healthcheck"]["Test"] == ["CMD", "python3", "-m", "jetson_stats_node_exporter.healthcheck"]
    assert cfg["Labels"]["org.opencontainers.image.licenses"] == "AGPL-3.0-only"
    assert info["Architecture"] in ("arm64", "amd64")


def test_jtop_version_matches_build_arg():
    r = docker("run", "--rm", "--entrypoint", "python3", IMAGE, "-c", "import jtop; print(jtop.__version__)")
    assert r.stdout.strip() == (JTOP_VERSION or r.stdout.strip())
    label = json.loads(docker("image", "inspect", IMAGE).stdout)[0]["Config"]["Labels"][
        "io.github.laminair.jtop-version"
    ]
    assert label == r.stdout.strip()


def test_version_matches_package():
    import tomllib  # Python 3.11+ (the docker CI job)
    from helpers import ROOT

    expected = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    assert docker("run", "--rm", IMAGE, "--version").stdout.strip() == f"jetson-stats-node-exporter {expected}"


def test_help():
    assert "--rootfs" in docker("run", "--rm", IMAGE, "--help").stdout


def test_no_build_leftovers():
    script = "import os, shutil; print(os.path.exists('/src'), shutil.which('gcc'), os.getcwd())"
    r = docker("run", "--rm", "--entrypoint", "python3", IMAGE, "-c", script)
    assert r.stdout.split() == ["False", "None", "/"]


def test_no_shell_or_package_manager():
    """Distroless: Python only, nothing to run commands with."""
    tools = ("sh", "bash", "busybox", "apt", "apt-get", "pip", "pip3")
    script = f"import shutil; print([t for t in {tools!r} if shutil.which(t)])"
    r = docker("run", "--rm", "--entrypoint", "python3", IMAGE, "-c", script)
    assert r.stdout.strip() == "[]"
    assert docker("run", "--rm", "--entrypoint", "sh", IMAGE, "-c", "true", check=False).returncode != 0


def test_which_for_jetson_stats():
    """jetson-stats runs `which nvcc` and crashes its library loader if `which` is missing."""
    assert docker("run", "--rm", "--entrypoint", "which", IMAGE, "nvcc", check=False).returncode == 1
    r = docker("run", "--rm", "--entrypoint", "which", IMAGE, "python3")
    assert r.stdout.strip().endswith("/python3")
    script = "import jtop.core.jetson_libraries as m; print(repr(m.get_cuda()))"
    r = docker("run", "--rm", "--entrypoint", "python3", IMAGE, "-c", script)
    assert "Traceback" not in r.stderr


def test_runs_as_non_root_by_default():
    r = docker("run", "--rm", "--entrypoint", "python3", IMAGE, "-c", "import os; print(os.getuid())")
    assert r.stdout.strip() != "0"


def test_image_size():
    size = json.loads(docker("image", "inspect", IMAGE).stdout)[0]["Size"]
    assert size < 120 * 1024 * 1024, f"{size / 1e6:.0f} MB"


# --- running --------------------------------------------------------------------------


@pytest.mark.parametrize("fixture", sorted(FIXTURE_FILES))
def test_serves_changing_metrics(run, fixture):
    c = run(fixture=fixture)
    first = value(c.wait_for(up), "jetson_uptime_seconds")
    text = c.wait_for(lambda t: up(t) and value(t, "jetson_uptime_seconds") > first)
    assert value(text, "jetson_cpu_online", cpu="0") == 1.0
    assert "listening on 0.0.0.0:9101" in c.logs()


def test_legacy_metrics(run):
    text = run("--legacy-metrics").wait_for(up)
    assert value(text, "cpu_Hz", core="0", statistic="freq") > 0


def test_healthcheck_follows_jtop_state(run):
    c = run("--max-age", "2", "--reconnect-interval", "1")
    c.wait_health("healthy")
    (run.state / "jtop-down").touch()  # jtop service stops
    c.wait_health("unhealthy")
    assert c.inspect()["State"]["Running"]  # stays up and recovers by itself
    (run.state / "jtop-down").unlink()
    c.wait_health("healthy")


def test_healthcheck_with_other_port(run):
    c = run("--port", "9200")
    c.wait_health("healthy")


def test_without_jtop_service(run):
    """The image's real jetson-stats, no socket mounted: keeps running, jetson_up 0, unhealthy."""
    c = run("--reconnect-interval", "1", fake=False)
    assert "jetson_up 0.0" in c.wait_for(lambda t: "jetson_up" in t)
    c.wait_health("unhealthy")
    assert "jtop connection failed" in c.logs()


def test_rootfs_reports_mounted_filesystem(run, tmp_path):
    host_dir = tmp_path / "hostfs"
    host_dir.mkdir()
    c = run("--rootfs", "/host", docker_args=["-v", f"{host_dir}:/host:ro"])
    text = c.wait_for(up)
    st = os.statvfs(host_dir)
    assert value(text, "jetson_disk_root_total_bytes") == st.f_frsize * st.f_blocks


def test_hardened_runtime(run):
    """Read-only root filesystem, no capabilities, no new privileges, non-root user."""
    c = run(
        docker_args=["--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", "65534:65534"]
    )
    c.wait_for(up)
    c.wait_health("healthy")


def test_graceful_stop(run):
    c = run()
    c.wait_for(up)
    started = time.time()
    docker("stop", "-t", "10", c.name)
    assert time.time() - started < 5, "SIGTERM not handled (docker had to kill)"
    assert c.inspect()["State"]["ExitCode"] == 0


def test_metrics_are_complete(run):
    text = run().wait_for(up)
    names = {name for name, _ in samples(text)}
    for expected in (
        "jetson_info",
        "jetson_gpu_frequency_hertz",
        "jetson_rail_power_watts",
        "jetson_temperature_celsius",
        "jetson_disk_root_total_bytes",
        "jetson_power_mode",
    ):
        assert expected in names
