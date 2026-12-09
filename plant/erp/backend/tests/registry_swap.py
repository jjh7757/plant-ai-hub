"""모듈 전역 등록 목록(IN_USE·PJT_NO_RESOLVERS 등)을 시험 동안만 바꾸고 끝나면 원래대로 되돌린다.

다른 모듈(02~06)이 import 때 등록해 둔 검사를 지우면 뒤에 도는 그 모듈의 시험이 깨지므로,
시험은 등록 목록을 비우지 않고 이 도구로 잠깐 바꿔 쓴다. 시험이 등록한 함수만 보이게 해서
다른 모듈의 검사가 결과에 끼어들지 않게도 한다.
"""

from contextlib import contextmanager


@contextmanager
def only_check(registry: dict, key: str, fn):
    """`registry[key]`(함수 목록 dict)를 시험 함수 하나로 바꿨다가 되돌린다."""
    had = key in registry
    saved = list(registry[key]) if had else None
    registry[key] = [fn]
    try:
        yield
    finally:
        if had:
            registry[key] = saved
        else:
            registry.pop(key, None)


@contextmanager
def only_list(lst: list, fn):
    """함수 목록(list)을 시험 함수 하나로 바꿨다가 되돌린다."""
    saved = list(lst)
    lst[:] = [fn]
    try:
        yield
    finally:
        lst[:] = saved
