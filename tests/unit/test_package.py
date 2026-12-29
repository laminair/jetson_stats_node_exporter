import importlib
import importlib.metadata

import jetson_stats_node_exporter


def test_version_from_metadata():
    assert jetson_stats_node_exporter.__version__ == importlib.metadata.version("jetson-stats-node-exporter")


def test_version_without_installation(monkeypatch):
    def not_installed(name):
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "version", not_installed)
    try:
        assert importlib.reload(jetson_stats_node_exporter).__version__ == "0+unknown"
    finally:
        monkeypatch.undo()
        importlib.reload(jetson_stats_node_exporter)
