import pytest

from redteam import runner


@pytest.fixture(autouse=True)
def _no_graph(monkeypatch):
    """시험은 실제 작업 폴더·수집기를 건드리지 않는다: 시스템 구성 판 싣기(설계서 18)는 끄고, 켜서 보는 시험이 직접 켠다."""
    monkeypatch.setattr(runner, "USE_GRAPH", False)
