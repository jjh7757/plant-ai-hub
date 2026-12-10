"""조직(og) 시험 공통 픽스처 (필요한 것은 이 파일에만 둔다. 상위 `tests/conftest.py`는 고치지 않는다).

- `row_emp(...)`·`row_dept(...)`·`row_bu(...)`: ERP `hr/org_sync.py`가 보내는 IF-GW-01 본문 행 모양 그대로 만든다(코드 항목은 `{code, name}`).
- `apply(bundle, row, rid="REQ-1")`: 새 세션에서 `apply_row`를 부르고 커밋한다. `ApplyResult`를 돌려준다.
- `notices`: `_notify`가 불린 자리(`rule_cd`)를 모은다.
- 시험 안에서 등록한 `@og_listener`는 끝나면 지운다.
"""

from __future__ import annotations

import pytest

from plant_common.codes import code

from gw.modules.og import services as og


@pytest.fixture(autouse=True)
def _isolate_listeners():
    saved = list(og._LISTENERS)
    yield
    og._LISTENERS[:] = saved
    og.set_notifier(None)


@pytest.fixture()
def notices():
    calls: list[dict] = []

    def rec(rule_cd, **kw):
        calls.append({"rule_cd": rule_cd, **kw})

    og.set_notifier(rec)
    return calls


def _cv(s, major, name):
    return {"code": code(major, name, session=s), "name": name} if name else None


@pytest.fixture()
def row_emp(db):
    def make(emp_no, name="시험사원", *, dept="D310", work_dept="same", grade="대리", duty="팀원", job="PM", status="재직",
             employ="정규직", kind="내부사원", changed_at="2027-01-04T10:00:00", email="same", **kw):
        with db() as s:
            row = {"emp_no": emp_no, "emp_name": name, "emp_name_en": None,
                   "email": f"{emp_no.lower()}@example.local" if email == "same" else email, "office_tel": None,
                   "dept_cd": dept, "work_dept_cd": dept if work_dept == "same" else work_dept,
                   "grade": _cv(s, "2004", grade), "duty": _cv(s, "2005", duty), "job": _cv(s, "2006", job),
                   "work_status": _cv(s, "2003", status), "employ_type": _cv(s, "2002", employ),
                   "emp_kind": _cv(s, "2001", kind), "join_date": "2027-01-04", "retire_date": None, "cust_name": None,
                   "changed_at": changed_at}
        row.update(kw)
        return row

    return make


@pytest.fixture()
def row_dept():
    def make(dept_cd, name="시험부서", *, up=None, bu="P1", order=1, head=None, begin="2020-01-01", end=None, use=True,
             changed_at="2027-01-04T10:00:00", **kw):
        row = {"dept_cd": dept_cd, "dept_name": name, "up_dept_cd": up, "biz_unit_cd": bu, "sort_order": order,
               "head_emp_no": head, "begin_date": begin, "end_date": end, "use_yn": use, "changed_at": changed_at}
        row.update(kw)
        return row

    return make


@pytest.fixture()
def row_bu():
    def make(cd, name="시험사업단위", *, use=True, changed_at="2027-01-04T10:00:00", **kw):
        row = {"biz_unit_cd": cd, "biz_unit_name": name, "use_yn": use, "changed_at": changed_at}
        row.update(kw)
        return row

    return make


@pytest.fixture()
def apply(db):
    def run(bundle, row, rid="REQ-1"):
        with db() as s:
            res = og.apply_row(bundle, row, rid, session=s)
        return res

    return run
