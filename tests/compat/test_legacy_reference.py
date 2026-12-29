"""--legacy-metrics must emit what 0.1.3 emitted, so existing dashboards keep working.

The 0.1.3 exporter (tests/reference/jsne_0_1_3, unchanged) runs against the fake jtop
with the same reading. Allowed differences are the documented fixes only:
- offline temperature sensors (-256 in 0.1.3) are left out,
- disk_GB comes from the reading instead of psutil on the test machine (series must
  match, values are checked in tests/unit/test_legacy.py).
"""

import pytest
from helpers import FIXTURE_FILES, fresh, load, render, samples, scrape

from jetson_stats_node_exporter.legacy import LegacyCollector


@pytest.fixture
def reference_output(fake_jtop):
    def run(fixture):
        fake_jtop(fixture)
        from reference.jsne_0_1_3.exporter import JetsonExporter

        return scrape(JetsonExporter(1))

    return run


@pytest.mark.parametrize("fixture", sorted(FIXTURE_FILES))
def test_same_series_and_values_as_0_1_3(fixture, reference_output):
    old = samples(reference_output(fixture))
    new = samples(render(LegacyCollector, fresh(load(fixture))))

    offline_temps = {k for k, v in old.items() if k[0] == "temperature_C" and v == -256}
    assert offline_temps, "fixture should contain offline sensors"
    old_series = set(old) - offline_temps

    assert set(new) == old_series, {
        "only in 0.1.3": sorted(map(str, old_series - set(new))),
        "only in 1.x": sorted(map(str, set(new) - old_series)),
    }
    for key in old_series:
        if key[0] == "disk_GB":
            continue
        assert new[key] == pytest.approx(old[key]), key


@pytest.mark.parametrize("fixture", sorted(FIXTURE_FILES))
def test_same_help_and_types_as_0_1_3(fixture, reference_output):
    from prometheus_client.parser import text_string_to_metric_families

    def meta(text):
        return {(f.name, f.type) for f in text_string_to_metric_families(text)}

    assert meta(render(LegacyCollector, fresh(load(fixture)))) == meta(reference_output(fixture))
