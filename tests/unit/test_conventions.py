"""Prometheus naming and value conventions for the jetson_* metrics, and the README."""

import math
import re
import shutil
import subprocess

import pytest
from helpers import ROOT, render, samples
from prometheus_client.parser import text_string_to_metric_families

from jetson_stats_node_exporter.collector import JetsonCollector

UNITS = ("hertz", "bytes", "watts", "volts", "amperes", "seconds", "celsius", "ratio", "rpm")
UNITLESS = {
    "jetson_up",
    "jetson_info",
    "jetson_library_info",
    "jetson_cpu_online",
    "jetson_gpu_railgated",
    "jetson_engine_online",
    "jetson_power_mode",
    "jetson_clocks_enabled",
}


def families(text):
    return [f for f in text_string_to_metric_families(text)]


def test_names_and_types(snapshot):
    for fam in families(render(JetsonCollector, snapshot)):
        assert re.fullmatch(r"jetson(_[a-z0-9]+)*", fam.name), fam.name
        assert fam.type in ("gauge", "info"), (fam.name, fam.type)
        assert fam.documentation.strip(), f"{fam.name} has no HELP"
        for s in fam.samples:
            for label in s.labels:
                assert re.fullmatch(r"[a-z][a-z0-9_]*", label), (s.name, label)
                assert s.labels[label] != "" or label == "version", (s.name, label)


def test_unit_suffixes(snapshot):
    for name, _labels in samples(render(JetsonCollector, snapshot)):
        assert name in UNITLESS or name.endswith(tuple("_" + u for u in UNITS)), f"{name}: no unit suffix"


def test_value_ranges(snapshot):
    for (name, labels), v in samples(render(JetsonCollector, snapshot)).items():
        assert math.isfinite(v), name
        if name.endswith("_ratio"):
            assert 0.0 <= v <= 1.0, (name, dict(labels), v)
        if name.endswith(("_bytes", "_hertz", "_watts", "_volts", "_amperes", "_seconds", "_rpm")):
            assert v >= 0, (name, dict(labels), v)
        if name.endswith("_celsius"):
            assert -40 <= v <= 125, (name, dict(labels), v)
        if name in UNITLESS - {"jetson_power_mode"}:
            assert v in (0.0, 1.0), (name, v)


def test_frequencies_are_plausible(snapshot):
    # catches a missing kHz -> Hz conversion
    for (name, labels), v in samples(render(JetsonCollector, snapshot)).items():
        if name.endswith("_hertz"):
            assert v == 0 or 1e6 <= v <= 1e10, (name, dict(labels), v)


def _documented_names():
    """Metric names in the README's Metrics table, with its shorthands expanded:
    `jetson_x_{a,b}_bytes` and `jetson_gpu_frequency_hertz` / `_min_hertz`."""
    readme = (ROOT / "README.md").read_text()
    table = readme.split("## Metrics", 1)[1].split("\n## ", 1)[0]
    names = set()
    for line in table.splitlines():
        if not line.startswith("| `"):
            continue
        cell = line.split("|")[1]
        tokens = re.findall(r"`([^`]+)`", cell)
        base = None  # first full name of the cell; "_suffix" shorthands are relative to it
        for tok in tokens:
            if tok.startswith("_"):
                if base is None:
                    continue
                tok = re.sub(r"_(" + "|".join(UNITS) + r")$", "", base) + tok
            m = re.fullmatch(r"(.*)\{([^}]+)\}(.*)", tok)
            expanded = [m[1] + part + m[3] for part in m[2].split(",")] if m else [tok]
            names.update(expanded)
            if base is None:
                base = expanded[0]
    return names


def test_every_metric_is_documented(snapshot):
    documented = _documented_names()
    exported = {name for name, _ in samples(render(JetsonCollector, snapshot))}
    assert exported - documented == set(), "add to the README Metrics table"


def test_documented_metrics_exist(jp7):
    exported = {name for name, _ in samples(render(JetsonCollector, jp7))}
    assert _documented_names() - exported == set(), "README lists metrics that are not exported"


@pytest.mark.skipif(shutil.which("promtool") is None, reason="promtool not installed")
def test_promtool_lint(snapshot):
    """Prometheus' own linter (naming, units, HELP)."""
    text = render(JetsonCollector, snapshot)
    result = subprocess.run(["promtool", "check", "metrics"], input=text, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
