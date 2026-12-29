"""Shared helpers for the test suite."""

from __future__ import annotations

import copy
import json
import math
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from prometheus_client import CollectorRegistry, generate_latest
from prometheus_client.parser import text_string_to_metric_families

TESTS = Path(__file__).parent
ROOT = TESTS.parent
FIXTURES = TESTS / "fixtures"
FAKES = TESTS / "fakes"

# name -> path. jp7_jtop7: JetPack 7 reading (jetson-stats 7.3.0 format);
# jp6_jtop4: JetPack 6 reading in jetson-stats 4.x format. See each file's _comment.
FIXTURE_FILES = {p.stem: p for p in sorted(FIXTURES.glob("*.json"))}


def load(name: str) -> dict[str, Any]:
    return json.loads(FIXTURE_FILES[name].read_text())


def fresh(snapshot: dict[str, Any]) -> dict[str, Any]:
    s = copy.deepcopy(snapshot)
    s["time"] = time.time()
    return s


def scrape(*collectors) -> str:
    reg = CollectorRegistry()
    for c in collectors:
        reg.register(c)
    return generate_latest(reg).decode()


def render(collector_cls, snapshot, max_age: float = 15.0) -> str:
    return scrape(collector_cls(lambda: snapshot, max_age=max_age))


def samples(text: str) -> dict[tuple[str, frozenset], float]:
    """{(sample name, frozenset(labels)): value} of an exposition text."""
    out: dict[tuple[str, frozenset], float] = {}
    for fam in text_string_to_metric_families(text):
        for s in fam.samples:
            key = (s.name, frozenset(s.labels.items()))
            assert key not in out, f"duplicate series {key}"
            out[key] = s.value
    return out


def value(text: str, name: str, **labels: str) -> float:
    key = (name, frozenset(labels.items()))
    found = samples(text)
    if key not in found:
        raise AssertionError(f"{name}{labels} not found")
    return found[key]


def has(text: str, name: str, **labels: str) -> bool:
    return (name, frozenset(labels.items())) in samples(text)


def key_paths(obj: Any, prefix: tuple = ()) -> Iterator[tuple]:
    """Every path into nested dicts/lists, e.g. ("gpu", "gpu", "freq", "cur")."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield (*prefix, k)
            yield from key_paths(v, (*prefix, k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield (*prefix, i)
            yield from key_paths(v, (*prefix, i))


def all_finite(text: str) -> bool:
    return all(math.isfinite(v) for v in samples(text).values())
