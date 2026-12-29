"""Full exposition output per fixture, compared with tests/golden/*.prom.

Any change of a metric name, label, help text or value shows up here. After an
intended change, regenerate and review the diff:

    UPDATE_GOLDEN=1 uv run pytest tests/unit/test_golden.py
"""

import os
import re

import pytest
from helpers import FIXTURE_FILES, TESTS, fresh, load, render

from jetson_stats_node_exporter.collector import JetsonCollector
from jetson_stats_node_exporter.legacy import LegacyCollector

GOLDEN = TESTS / "golden"
_VALUE = re.compile(r"^([^#].*) (\S+)$", re.MULTILINE)


def normalise(text: str) -> str:
    """Sample values as Python floats: prometheus-client versions format them
    differently (0.21: 4.29e+011, later: 4.29e+11)."""
    return _VALUE.sub(lambda m: f"{m[1]} {float(m[2])!r}", text)


@pytest.mark.parametrize("fixture", sorted(FIXTURE_FILES))
@pytest.mark.parametrize(("collector", "suffix"), [(JetsonCollector, ""), (LegacyCollector, ".legacy")])
def test_golden(fixture, collector, suffix):
    text = render(collector, fresh(load(fixture)))
    path = GOLDEN / f"{fixture}{suffix}.prom"
    if os.environ.get("UPDATE_GOLDEN"):
        path.write_text(text)
    assert path.exists(), f"{path.name} missing: run with UPDATE_GOLDEN=1"
    expected = path.read_text()
    assert normalise(text) == normalise(expected), f"output differs from {path.name} (UPDATE_GOLDEN=1 after review)"
