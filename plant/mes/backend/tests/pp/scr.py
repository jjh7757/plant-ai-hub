"""03 관리 화면(03-01~03-04·03-12, 03-09·03-10) 시험이 같이 쓰는 도우미. 실적은 `helpers.py`의 처리 호출로 만든다(시각은 2027-01-19).
시험 번호는 `TS…`(시연과 겹치지 않게)."""

from __future__ import annotations

from sqlalchemy import select

from mes.modules.pp.models import PpResult

from ..mt.util import p1_seq, user_as  # noqa: F401
from .helpers import at, freeze, pctx, save, setup_wo, start


def closed(db, w: int, wo_no: str, *, proc: str = "P50", last: bool = False, done: bool = False, h0: int = 8, h1: int = 10,
           plan_seq: int | None = None, foreman: int | None = None, plan_no: str | None = None, **kw) -> tuple[int, int, int]:
    """작업지시를 만들고 `h0`시에 시작, `h1`시에 종료한 실적. `(wo_seq, plan_seq, result_seq)`."""
    freeze(at(h0))
    wo, plan = setup_wo(db, wo_no, proc=proc, last=last, plan_seq=plan_seq, plan_no=plan_no, **kw)
    r = start(db, wo, w)["result_seq"]
    freeze(at(h1))
    save(db, "종료", pctx(foreman or w), {"result_seq": r, "is_proc_done": done})
    return wo, plan, r


def opened(db, w: int, wo_no: str, *, proc: str = "P50", h0: int = 8, **kw) -> tuple[int, int, int]:
    freeze(at(h0))
    wo, plan = setup_wo(db, wo_no, proc=proc, **kw)
    r = start(db, wo, w)["result_seq"]
    return wo, plan, r


def row_of(res: dict, sheet: str, **match) -> dict:
    for r in res["sheets"][sheet]["rows"]:
        if all(r.get(k) == v for k, v in match.items()):
            return r
    raise AssertionError(f"{sheet}에 {match} 행이 없습니다: {[x for x in res['sheets'][sheet]['rows']][:3]}")


def result_no(db, seq: int) -> str:
    with db() as s:
        return s.get(PpResult, seq).result_no


import pytest  # noqa: E402


@pytest.fixture()
def quiet_panels(app, monkeypatch):
    """⑥·⑦ 패널(04·05가 만드는 중)이 공정완료를 막아 시험이 흔들리지 않게, 03 자기 패널(`PP_CUT`)만 남기고 등록부에서 뺀다
    (등록 안 된 패널은 "패널 준비 중" 경고만이다, 03 12절)."""
    from mes.modules.pp import services as pp

    for cd in list(pp.PANELS):
        if cd != "PP_CUT":
            monkeypatch.delitem(pp.PANELS, cd)
