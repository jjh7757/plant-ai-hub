"""세션 훅 설치: 세션 공장마다 한 번씩, 빠짐없이 단다."""

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from plant_common.db import hooks


def _factory():
    return sessionmaker(bind=create_engine("sqlite://"))


def _listeners(factory) -> int:
    """그 공장이 만든 세션에 실제로 걸린 before_flush 훅 수(id 장부가 아니라 실제 상태)."""
    return len(list(factory().dispatch.before_flush))


def test_install_is_idempotent_per_factory():
    f = _factory()
    hooks.install_hooks(f)
    hooks.install_hooks(f)
    assert _listeners(f) == 1


def test_every_new_factory_gets_hooks_even_when_ids_are_reused():
    """버려진 공장의 `id()`가 새 공장에 다시 쓰여도 훅이 달린다.

    예전에는 설치 여부를 `id()` 집합으로 기억해, 테스트마다 DB를 새로 만드는
    환경에서 가끔 훅이 달리지 않았다(`created_at`·변경 이력이 비는 간헐 실패).
    """
    seen = set()
    for _ in range(200):
        f = _factory()
        seen.add(id(f))
        hooks.install_hooks(f)
        assert _listeners(f) == 1
        del f
    assert len(seen) < 200  # id가 실제로 다시 쓰였다(이 테스트가 그 경우를 지난다)
