import pytest
from helpers import FIXTURE_FILES, fresh, load


@pytest.fixture(params=sorted(FIXTURE_FILES))
def snapshot(request):
    """Each recorded reading, fresh (time = now)."""
    return fresh(load(request.param))


@pytest.fixture
def jp7():
    return fresh(load("jp7_jtop7"))


@pytest.fixture
def jp6():
    return fresh(load("jp6_jtop4"))


@pytest.fixture
def fake_jtop(monkeypatch, tmp_path):
    """Configure the fake jtop (tests/fakes/jtop) for in-process use; returns the
    path of the "service down" switch file."""
    down = tmp_path / "jtop-down"

    def configure(fixture: str = "jp7_jtop7", tick: float = 0.01):
        monkeypatch.setenv("FAKE_JTOP_FIXTURE", str(FIXTURE_FILES[fixture]))
        monkeypatch.setenv("FAKE_JTOP_TICK", str(tick))
        monkeypatch.setenv("FAKE_JTOP_DOWN", str(down))
        return down

    return configure
