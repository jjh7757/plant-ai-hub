"""fm 시험 도우미(상위 `tests/conftest.py`는 고치지 않는다). 등록형 자리(`register_form_usage_check`)는 시험마다 비운다."""

from __future__ import annotations

import pytest

from gw.modules.fm import services as fm
from gw.modules.og.services import user_of_emp

SYSTEM_DRAFTER = "150012"  # 김도윤(D310 PM팀)
PURCHASER = "200031"  # 이하늘(D500 구매팀)


@pytest.fixture(autouse=True)
def _clean_usage_checks():
    saved = dict(fm._USAGE)
    fm._USAGE.clear()
    yield
    fm._USAGE.clear()
    fm._USAGE.update(saved)


def new_form(**over) -> dict:
    """시험용 일반 양식 저장 데이터. 번호 머리·코드는 over로 바꾼다."""
    d = dict(form_cd="TST_ONE", form_name="시험 양식", form_kind="일반", tpl_cd="TPL_DRAFT", no_head="TS1", default_grade="사내",
             title_tpl="{form_name}_{dept_name}", edit_scope="자유")
    d.update(over)
    return d


@pytest.fixture()
def uid(db):
    def _u(emp_no: str) -> int:
        with db() as s:
            return user_of_emp(emp_no, session=s)
    return _u
