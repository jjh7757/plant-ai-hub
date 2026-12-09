"""03-02 작업이력조회 (03 5.14절): 정의·조회조건·네 탭·Jump·데이터 권한."""

from __future__ import annotations

import pytest

from mes.modules.pp import call_services as cs
from mes.modules.pp import result_services as rs
from mes.modules.pp import services as pp
from mes.modules.pp.models import PpEvent, PpResult

from .helpers import FOREMAN, at, freeze, pctx, worker_seq
from .scr import quiet_panels, closed, opened, p1_seq, row_of, user_as

pytestmark = pytest.mark.usefixtures("no_hold", "weld_done", "quiet_panels")

P = "/api/v1/mes/pp/03-02"


def _q(c, db, **cond):
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db), "event_from": "2027-01-19", "event_to": "2027-01-19", **cond}})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture()
def world(db, pop_worker, pop_terminal):
    a, b = pop_worker("TS02001"), pop_worker("TS02002")
    wo1, _, r1 = closed(db, a, "TS020001", h0=8, h1=10)
    wo2, _, r2 = opened(db, b, "TS020002", h0=9, proc="P20")
    with db() as s:  # 작업자 b가 정지 60분
        rs.stop_start(r2, "자재대기", pctx(b), session=s)
    freeze(at(10, 30))
    with db() as s:
        from mes.modules.pp.models import PpStop

        st = s.query(PpStop).filter_by(result_seq=r2).one()
        rs.stop_end(st.stop_seq, pctx(b), session=s)
    term = pop_terminal("WC150-A")
    with db() as s:  # 관리자호출 둘(작업·품질), 하나는 접수·완료
        c1 = cs.call_create(_cctx(db, term.term_seq, a), {"call_kind": "작업", "call_reason": "인원 지원"}, session=s)
        c2 = cs.call_create(_cctx(db, term.term_seq, b), {"call_kind": "품질", "call_reason": "검사 요청"}, session=s)
    return {"a": a, "b": b, "wo1": wo1, "wo2": wo2, "r1": r1, "r2": r2, "call1": c1, "call2": c2}


def _cctx(db, term, worker):
    from .helpers import crew_seq

    return {**pctx(worker, term=term, crew=crew_seq(db)), "plant_seq": p1_seq(db)}


def test_def(admin):  # 5.14 버튼·조회조건·탭
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "작업이력조회" and d["kind"] == "조회" and d["buttons"] == ["query"]
    assert [f["label"] for f in d["cond"]] == ["공장", "기간(부터)", "기간(까지)", "작업반", "단말", "작업자", "작업지시번호", "실적번호", "구분", "경로"]
    assert [t["label"] for t in d["tabs"]] == ["작업 이력", "작업자별 공수", "작업정지", "관리자호출"]
    assert [j["label"] for j in d["jumps"]] == ["공정실적조회"]
    cols = [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")]
    assert cols == ["일시", "작업반", "단말", "작업자", "관리 화면 사용자", "구분", "작업지시번호", "실적번호", "수량", "내용", "경로"]


def test_events_tab_and_filters(db, world, make_user, login_as):  # 5.14 [작업 이력] + 조회조건
    c = user_as(make_user, login_as, "t_pc_s02a", ["PRODCTL"])
    j = _q(c, db)
    ev = j["sheets"]["events"]["rows"]
    kinds = [e["event_kind_name"] for e in ev]
    assert {"시작", "종료", "정지시작", "정지해제", "호출"} <= set(kinds)
    e = row_of(j, "events", erp_wo_no="TS020001", event_kind_name="종료")
    assert e["worker_text"].startswith("TS02001 ") and e["src_kind"] == "POP" and e["crew_cd"] == "WC150-A" and e["result_no"]
    assert {x["erp_wo_no"] for x in _q(c, db, erp_wo_no="TS020002")["sheets"]["events"]["rows"] if x["erp_wo_no"]} == {"TS020002"}
    assert all(x["src_kind"] == "관리화면" for x in _q(c, db, src_kind="관리화면")["sheets"]["events"]["rows"])
    assert _q(c, db, src_kind="배치")["sheets"]["events"]["rows"] == []
    only = _q(c, db, event_kind="3503002")["sheets"]["events"]["rows"]  # 시작
    assert only and {x["event_kind_name"] for x in only} == {"시작"}
    assert all(x["result_no"] == e["result_no"] for x in _q(c, db, result_no=e["result_no"])["sheets"]["events"]["rows"])
    assert _q(c, db, worker_seq=world["a"])["sheets"]["events"]["rows"]
    assert _q(c, db, term_no="NOPE")["sheets"]["events"]["rows"] == []
    assert _q(c, db, event_from="2027-01-20", event_to="2027-01-20")["sheets"]["events"]["rows"] == []
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db), "event_from": "2027-01-21", "event_to": "2027-01-20"}}).status_code == 422


def test_labor_tab(db, world, make_user, login_as):  # 5.14 [작업자별 공수]: 사람×작업일, 그날 조업시간·비율·이상(7.10)
    c = user_as(make_user, login_as, "t_pc_s02b", ["PRODCTL"])
    rows = _q(c, db)["sheets"]["labor"]["rows"]
    a = next(r for r in rows if r["emp_no"] == "TS02001")
    assert a["work_date"] == "2027-01-19" and a["results"] == 1 and a["work_min"] == 120 and a["labor_hr"] == "2" and a["day_hours"] == "8"
    assert a["ratio"] == "0.25" and "공수 비율 미달" in a["flag_text"] and a["overlap"] is False  # 8시간 중 2시간
    b = next(r for r in rows if r["emp_no"] == "TS02002")
    assert b["stop_min"] == 90 and b["results"] == 1  # 정지 포함
    assert [r["emp_no"] for r in _q(c, db, worker_seq=world["a"])["sheets"]["labor"]["rows"]] == ["TS02001"]


def test_labor_overlap_flag(db, pop_worker, make_user, login_as):  # 7.10 같은 사람의 시각 겹침이 이상으로 보인다
    a = pop_worker("TS02011")
    wo1, _, r1 = closed(db, a, "TS021101", h0=8, h1=10)
    wo2, _, r2 = closed(db, a, "TS021102", h0=11, h1=12, proc="P20")
    freeze(at(13))
    from mes.modules.pp.models import PpResultWorker

    with db() as s:  # 관리 화면 정정으로 생긴 겹침을 DB로 만든다
        w = s.query(PpResultWorker).filter_by(result_seq=r2).one()
        w.from_at = at(9)
        s.get(PpResult, r2).start_at = at(9)
    c = user_as(make_user, login_as, "t_pc_s02c", ["PRODCTL"])
    r = next(x for x in _q(c, db)["sheets"]["labor"]["rows"] if x["emp_no"] == "TS02011")
    assert r["overlap"] is True and "시각 겹침" in r["flag_text"]


def test_stop_tab(db, world, make_user, login_as):  # 5.14 [작업정지]: 사유별 합계와 명세
    c = user_as(make_user, login_as, "t_pc_s02d", ["PRODCTL"])
    j = _q(c, db)
    s = j["sheets"]["stop_sum"]["rows"][0]
    assert s["stop_reason_nm"] == "자재대기" and s["count"] == 1 and s["minutes"] == 90
    assert j["sheets"]["stop_sum"]["total"]["minutes"] == 90
    d = j["sheets"]["stops"]["rows"][0]
    assert d["erp_wo_no"] == "TS020002" and d["stop_min"] == 90 and d["crew_cd"] == "WC150-A" and d["to_at"]
    assert _q(c, db, erp_wo_no="TS020001")["sheets"]["stops"]["rows"] == []


def test_call_tab(db, world, make_user, login_as):  # 5.14 [관리자호출]: 구분·사유별 합계(평균 접수·완료 분)와 명세
    freeze(at(10, 40))
    c = user_as(make_user, login_as, "t_pc_s02e", ["PRODCTL"])
    with db() as s:
        cs.call_done(world["call1"]["call_seq"], worker_seq(db, FOREMAN), "조치 끝", session=s)
    j = _q(c, db)
    kinds = {r["call_kind_nm"] for r in j["sheets"]["call_sum"]["rows"]}
    assert kinds == {"작업", "품질"} and len(j["sheets"]["calls"]["rows"]) == 2
    w = next(r for r in j["sheets"]["call_sum"]["rows"] if r["call_kind_nm"] == "작업")
    assert w["count"] == 1 and w["avg_done_min"] is not None
    q = next(r for r in j["sheets"]["calls"]["rows"] if r["call_kind_nm"] == "품질")
    assert q["status_nm"] == "호출" and q["done_min"] is None and q["called_by_name"]


def test_jump_and_scope(db, world, make_user, login_as, make_plant):  # 5.14 Jump [공정실적조회], 8.3 공장 범위
    c = user_as(make_user, login_as, "t_pc_s02f", ["PRODCTL"])
    row = row_of(_q(c, db), "events", erp_wo_no="TS020001", event_kind_name="종료")
    j = c.post(f"{P}/jump/to_results", json={"rows": [row]}).json()
    assert j["program_id"] == "03-01" and j["cond"] == {"plant_seq": p1_seq(db), "erp_wo_no": "TS020001"}
    assert c.post(f"{P}/jump/to_results", json={"rows": []}).status_code == 422
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": make_plant("TP1"), "event_from": "2027-01-19", "event_to": "2027-01-19"}}).status_code == 403
    assert c.post(f"{P}/query", json={"cond": {"event_from": "2027-01-19", "event_to": "2027-01-19"}}).status_code == 422
    with db() as s:  # 다른 공장의 이력은 안 보인다
        for e in s.query(PpEvent).all():
            e.plant_seq = make_plant("TP1")
    assert _q(c, db)["sheets"]["events"]["rows"] == []


def test_audit_read_only_permission(db, world, make_user, login_as):  # 8.1 03-02는 AUDIT r. 작업자는 403
    p = p1_seq(db)
    assert user_as(make_user, login_as, "t_au_s02g", ["AUDIT"]).post(f"{P}/query", json={"cond": {"plant_seq": p, "event_from": "2027-01-19", "event_to": "2027-01-19"}}).status_code == 200
    assert user_as(make_user, login_as, "t_wk_s02g", ["WORKER"]).post(f"{P}/query", json={"cond": {"plant_seq": p, "event_from": "2027-01-19", "event_to": "2027-01-19"}}).status_code == 403
