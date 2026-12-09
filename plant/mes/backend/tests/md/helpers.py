"""01 기준정보 화면 테스트(`test_s01_02.py` …)가 함께 쓰는 도우미. 시연 seed와 겹치지 않게 시험용 공장 `TP1`·`TP2`를 쓴다."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from mes.modules.md.models import MdCrew, MdWorkcenter
from mes.modules.sy.models import SyPopSession, SyPopTerminal
from mes.modules.sy.seed.s120_groups import add_data_auth


def grant_plants(db, worker_seq: int, *, rw=(), r=()) -> None:
    """작업자 단위 공장 데이터 권한(7.2절 1번: 작업자 행이 있으면 그 행만 쓴다)."""
    with db() as s:
        for p in rw:
            add_data_auth(s, "공장", worker_seq=worker_seq, plant_seq=p, read=True, write=True)
        for p in r:
            add_data_auth(s, "공장", worker_seq=worker_seq, plant_seq=p, read=True, write=False)


def prodctl(make_user, login_as, db, make_plant, uid="tprod", *, rw=("TP1",), r=(), groups=("PRODCTL",), plant="TP1"):
    """생산관리(01-02~01-05 읽고쓰기) 사용자. 공장 권한은 시험용 공장에만 준다. 돌려주는 것: (클라이언트, 사용자)."""
    u = make_user(uid, list(groups), plant=plant)
    grant_plants(db, u.worker_seq, rw=[make_plant(p) for p in rw], r=[make_plant(p) for p in r])
    return login_as(uid), u


def make_wc(db, plant_seq: int, cd: str, name: str | None = None, *, use_yn: bool = True) -> int:
    with db() as s:
        w = MdWorkcenter(wc_cd=cd, wc_name=name or f"시험워크센터 {cd}", wc_kind=code("6010", "사내생산", session=s),
                         plant_seq=plant_seq, prod_dept_cd="D630", day_capa_min=0, use_yn=use_yn, erp_deleted=False)
        s.add(w)
        s.flush()
        return w.wc_seq


def make_crew(db, plant_seq: int, wc_seq: int, cd: str, name: str | None = None, *, use_yn: bool = True) -> int:
    with db() as s:
        c = MdCrew(plant_seq=plant_seq, wc_seq=wc_seq, crew_cd=cd, crew_name=name or f"시험작업반 {cd}",
                   input_kind=code("1533", "작업지시", session=s), output_kind=code("1534", "단품", session=s),
                   sort_order=0, use_yn=use_yn)
        s.add(c)
        s.flush()
        return c.crew_seq


def make_term(db, plant_seq: int, crew_seq: int, no: str, status: str = "사용") -> int:
    with db() as s:
        t = SyPopTerminal(term_no=no, term_name=f"시험단말 {no}", plant_seq=plant_seq, crew_seq=crew_seq,
                          status=code("1505", status, session=s))
        s.add(t)
        s.flush()
        return t.term_seq


def open_session(db, term_seq: int, worker_seq: int, token: str = "a" * 64) -> str:
    with db() as s:
        now = clock.now()
        s.add(SyPopSession(pop_session_hash=token, term_seq=term_seq, worker_seq=worker_seq, login_at=now,
                           last_input_at=now, other_crew=False))
    return token


def session_row(db, token: str) -> SyPopSession:
    with db() as s:
        row = s.get(SyPopSession, token)
        s.expunge(row)
        return row


def only(rows: list[dict], key: str, values) -> list[dict]:
    """목록에서 자기가 만든 행만 거른다."""
    values = set(values)
    return [r for r in rows if r.get(key) in values]


def err_fields(resp) -> set[tuple]:
    """422 응답의 (block, row, field) 집합."""
    return {(e["block"], e["row"], e["field"]) for e in resp.json()["errors"]}
