"""dashboards/jetson.json: a Grafana template that must keep working with the exporter.

Every jetson_* metric it queries must exist in the exporter's output (golden files of
both jetson-stats lines), every query must be scoped to the selected job and host, and
nothing may point at a particular Grafana, Prometheus or device.
"""

import json
import re

import pytest
from helpers import ROOT, TESTS

DASHBOARD = ROOT / "dashboards" / "jetson.json"
SCOPE = 'instance=~"$host(:[0-9]+)?"'


def load():
    return json.loads(DASHBOARD.read_text())


def exprs():
    return [t["expr"] for p in load()["panels"] for t in p.get("targets", [])]


def exported_names() -> set[str]:
    names = set()
    for path in (TESTS / "golden").glob("*.prom"):
        if ".legacy" in path.name:
            continue
        names |= {m for m in re.findall(r"^(jetson_\w+)", path.read_text(), re.MULTILINE)}
    return names


def test_valid_dashboard():
    d = load()
    assert d["uid"] == "jetson-stats-node-exporter"
    ids = [p["id"] for p in d["panels"]]
    assert len(ids) == len(set(ids))
    names = [v["name"] for v in d["templating"]["list"]]
    assert names == ["datasource", "jetson_job", "host", "node_job"]
    variables = {v["name"]: v for v in d["templating"]["list"]}
    # only node_exporter jobs of the selected host (otherwise the first job of any host is preselected)
    assert "$host" in variables["node_job"]["definition"]


def test_jetson_metrics_exist():
    used = {m for e in exprs() for m in re.findall(r"(?<![$\w])(jetson_\w+)", e)}
    assert used, "dashboard queries no jetson_* metric"
    assert used <= exported_names(), f"not exported: {sorted(used - exported_names())}"


@pytest.mark.parametrize("expr", exprs())
def test_queries_are_scoped(expr):
    for metric, selector in re.findall(r"(?<![$\w])((?:jetson|node)_\w+|up)\{([^}]*)\}", expr):
        job = "$node_job" if metric.startswith("node_") or metric == "up" else "$jetson_job"
        assert f'job="{job}"' in selector and SCOPE in selector, f"{metric}{{{selector}}}"
    assert not re.search(r"(?<![$\w])(?:jetson|node)_\w+(?![\w{(])", expr), f"unscoped metric in {expr}"


def test_no_fixed_datasource_or_environment():
    text = DASHBOARD.read_text()
    uids = set(re.findall(r'"uid": "([^"]+)"', text)) - {"jetson-stats-node-exporter"}
    assert uids == {"${datasource}"}
    assert not re.search(r"https?://|\.ts\.net|\.local\b|\b\d{1,3}(\.\d{1,3}){3}\b", text)
