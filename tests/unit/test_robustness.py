"""jtop output differs between modules, JetPack lines and jetson-stats versions, and
single readings can fail. Whatever is missing or malformed, a scrape must not fail:
every field of every fixture is removed or replaced, one at a time."""

import copy

import pytest
from helpers import FIXTURE_FILES, all_finite, fresh, key_paths, load, render, value

from jetson_stats_node_exporter.collector import JetsonCollector
from jetson_stats_node_exporter.legacy import LegacyCollector

MUTATIONS = {
    "removed": None,  # special: delete the key
    "none": None,
    "string": "n/a",
    "empty_dict": {},
    "empty_list": [],
    "negative": -1,
    "bool": True,
}


def mutated(snapshot, path, kind):
    s = copy.deepcopy(snapshot)
    parent = s
    for k in path[:-1]:
        parent = parent[k]
    if kind == "removed":
        if isinstance(parent, list):
            parent.pop(path[-1])
        else:
            del parent[path[-1]]
    else:
        parent[path[-1]] = MUTATIONS[kind]
    return s


def cases():
    for name in sorted(FIXTURE_FILES):
        snap = load(name)
        paths = [p for p in key_paths(snap) if p[0] not in ("time", "_comment")]
        for kind in MUTATIONS:
            yield pytest.param(name, paths, kind, id=f"{name}-{kind}")


@pytest.mark.parametrize(("fixture", "paths", "kind"), list(cases()))
@pytest.mark.parametrize("collector", [JetsonCollector, LegacyCollector], ids=["jetson", "legacy"])
def test_every_field_mutated(fixture, paths, kind, collector):
    base = fresh(load(fixture))
    failures = []
    for path in paths:
        try:
            text = render(collector, mutated(base, path, kind))
            assert all_finite(text)
            if collector is JetsonCollector:
                assert value(text, "jetson_up") == 1.0
        except Exception as exc:  # collect all failures for one readable report
            failures.append(f"{'/'.join(map(str, path))}: {type(exc).__name__}: {exc}")
    assert not failures, f"{len(failures)} of {len(paths)} paths fail:\n" + "\n".join(failures[:20])


@pytest.mark.parametrize("collector", [JetsonCollector, LegacyCollector])
@pytest.mark.parametrize("section", ["board", "cpu", "gpu", "memory", "power", "temperature", "fan", "engine", "disk"])
def test_section_of_wrong_type(collector, section, jp7):
    jp7[section] = "garbage"
    render(collector, jp7)


def test_empty_snapshot():
    text = render(JetsonCollector, fresh({}))
    assert value(text, "jetson_up") == 1.0
