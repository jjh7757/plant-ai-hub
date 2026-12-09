"""03-04 관리자호출현황 (03 5.16절, 7.11절): 정의·조회·접수·조치완료·권한·Jump."""

from __future__ import annotations

import pytest

from mes.modules.pp import call_services as cs
from mes.modules.pp.models import PpCall

from .helpers import FOREMAN, at, crew_seq, freeze, make_leader, pctx, worker_seq
from .scr import quiet_panels, p1_seq, row_of, user_as

pytestmark = pytest.mark.usefixtures("no_hold", "quiet_panels")

P = "/api/v1/mes/pp/03-04"


def _q(c, db, **cond):
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db), "call_from": "2027-01-19", "call_to": "2027-01-19", **cond}})
    assert r.status_code == 200, r.text
    return r.json()


def _kinds(j):
    return [(r["call_kind_nm"], r["call_reason_nm"]) for r in j["sheets"]["calls"]["rows"]]


@pytest.fixture()
def world(db, pop_worker, pop_terminal):
    a = pop_worker("TS04001")
    t = pop_terminal("WC150-A")
    freeze(at(9))
    ctx = {**pctx(a, term=t.term_seq, crew=crew_seq(db)), "plant_seq": p1_seq(db)}
    with db() as s:
        w = cs.call_create(ctx, {"call_kind": "작업", "call_reason": "인원 지원", "memo": "용접 보조"}, session=s)
        q = cs.call_create(ctx, {"call_kind": "품질", "call_reason": "검사 요청"}, session=s)
        e = cs.call_create(ctx, {"call_kind": "기타", "call_reason": "기타"}, session=s)
    freeze(at(9, 30))
    return {"a": a, "work": w["call_seq"], "quality": q["call_seq"], "etc": e["call_seq"]}


def test_def(admin):  # 5.16 버튼·조회조건·시트 열·Jump
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "관리자호출현황" and d["kind"] == "처리"
    assert [f["label"] for f in d["cond"]] == ["공장", "기간(부터)", "기간(까지)", "작업반", "호출구분", "상태", "상향된 것만"]
    assert [a["label"] for a in d["actions"]] == ["접수", "조치완료"] and [j["label"] for j in d["jumps"]] == ["검사요청현황"]
    assert [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")] == [
        "호출 시각", "작업반", "단말", "호출구분", "호출 사유", "메모", "호출한 사람", "작업지시번호", "실적번호", "상태", "접수한 사람", "접수 시각", "접수까지(분)",
        "조치완료 시각", "조치 내용", "상향 시각"]
    assert d["actions"][1]["params"][0]["required"] is True


def test_query_filters(db, world, make_user, login_as):  # 5.16 조회조건: 상태 기본 호출·접수, 호출구분, 상향, 작업반, 기간
    c = user_as(make_user, login_as, "t_pc_s04a", ["PRODCTL"])
    j = _q(c, db)
    assert sorted(_kinds(j)) == [("기타", "기타"), ("작업", "인원 지원"), ("품질", "검사 요청")]
    r = row_of(j, "calls", call_seq=world["work"])
    assert r["crew_cd"] == "WC150-A" and r["term_no"] and r["called_by_name"] and r["memo"] == "용접 보조" and r["status_nm"] == "호출" and r["recv_min"] is None
    assert _kinds(_q(c, db, call_kind="3505002")) == [("품질", "검사 요청")]
    assert _q(c, db, status="3507003")["sheets"]["calls"]["rows"] == []  # 완료
    assert _q(c, db, escalated_only=True)["sheets"]["calls"]["rows"] == []
    with db() as s:
        s.get(PpCall, world["work"]).escalated_at = at(9, 20)
    assert [r["call_seq"] for r in _q(c, db, escalated_only=True)["sheets"]["calls"]["rows"]] == [world["work"]]
    assert len(_q(c, db, crew_seq=crew_seq(db))["sheets"]["calls"]["rows"]) == 3
    assert _q(c, db, call_from="2027-01-20", call_to="2027-01-20")["sheets"]["calls"]["rows"] == []
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 422


def test_receive_and_done_by_leader(db, world, make_user, login_as):  # 7.11 반장은 자기 작업반의 작업·기타 호출과 모든 품질 호출을 접수한다
    fm = user_as(make_user, login_as, "t_fm_s04b", ["FOREMAN"])
    make_leader(db, fm.worker_seq)
    r = fm.post(f"{P}/actions/receive", json={"rows": [{"call_seq": world["work"]}, {"call_seq": world["quality"]}]})
    assert r.status_code == 200 and r.json()["message"] == "2건을 접수했습니다."
    j = _q(fm, db)
    w = row_of(j, "calls", call_seq=world["work"])
    assert w["status_nm"] == "접수" and w["recv_name"] and w["recv_at"] and w["recv_min"] == 30
    assert fm.post(f"{P}/actions/receive", json={"rows": [{"call_seq": world["work"]}]}).status_code == 409  # 이미 접수
    assert fm.post(f"{P}/actions/done", json={"rows": [{"call_seq": world["work"]}], "params": {}}).status_code == 422  # 조치 내용★
    r = fm.post(f"{P}/actions/done", json={"rows": [{"call_seq": world["work"]}], "params": {"action_note": "인원 보냄"}})
    assert r.status_code == 200
    d = row_of(_q(fm, db, status="3507003"), "calls", call_seq=world["work"])
    assert d["action_note"] == "인원 보냄" and d["done_at"] and d["status_nm"] == "완료"
    assert fm.post(f"{P}/actions/done", json={"rows": [{"call_seq": world["work"]}], "params": {"action_note": "또"}}).status_code == 409
    assert fm.post(f"{P}/actions/receive", json={"rows": []}).status_code == 422


def test_answer_permissions(db, world, make_user, login_as):  # 7.11 검사원은 품질 호출만, 반장이 아닌 FOREMAN·상향 전 생산관리는 못 접수
    ins = user_as(make_user, login_as, "t_in_s04c", ["INSPECTOR"])  # INSPECTOR RW(8.1 예외)
    assert ins.post(f"{P}/actions/receive", json={"rows": [{"call_seq": world["work"]}]}).status_code == 403
    assert ins.post(f"{P}/actions/receive", json={"rows": [{"call_seq": world["quality"]}]}).status_code == 200
    fm = user_as(make_user, login_as, "t_fm_s04c", ["FOREMAN"])  # 반장이 아님
    assert fm.post(f"{P}/actions/receive", json={"rows": [{"call_seq": world["etc"]}]}).status_code == 403
    pc = user_as(make_user, login_as, "t_pc_s04c", ["PRODCTL"])
    assert pc.post(f"{P}/actions/receive", json={"rows": [{"call_seq": world["etc"]}]}).status_code == 403  # 상향 전
    with db() as s:
        s.get(PpCall, world["etc"]).escalated_at = at(9, 20)
    assert pc.post(f"{P}/actions/receive", json={"rows": [{"call_seq": world["etc"]}]}).status_code == 200  # 상향된 호출은 생산관리도
    wk = user_as(make_user, login_as, "t_wk_s04c", ["WORKER"])
    assert wk.post(f"{P}/actions/receive", json={"rows": [{"call_seq": world["work"]}]}).status_code == 403
    vw = user_as(make_user, login_as, "t_vw_s04c", ["VIEWER"])
    assert vw.post(f"{P}/actions/receive", json={"rows": [{"call_seq": world["work"]}]}).status_code == 403
    assert vw.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}}).status_code == 200


def test_done_from_call_state(db, world, make_user, login_as):  # 7.11 조치완료는 호출 상태에서도 되고 접수도 함께 남긴다
    fm = user_as(make_user, login_as, "t_fm_s04d", ["FOREMAN"])
    make_leader(db, fm.worker_seq)
    assert fm.post(f"{P}/actions/done", json={"rows": [{"call_seq": world["etc"]}], "params": {"action_note": "바로 처리"}}).status_code == 200
    with db() as s:
        c = s.get(PpCall, world["etc"])
        assert c.recv_at is not None and c.recv_user_seq == fm.user_seq and c.done_by_user_seq == fm.user_seq


def test_jump_and_plant_scope(db, world, make_user, login_as, make_plant):  # 5.16 Jump [검사요청현황](05-04), 8.3 공장 범위
    c = user_as(make_user, login_as, "t_pc_s04e", ["PRODCTL"])
    row = row_of(_q(c, db), "calls", call_seq=world["quality"])
    j = c.post(f"{P}/jump/to_requests", json={"rows": [row]}).json()
    assert j == {"program_id": "05-04", "cond": {"plant_seq": p1_seq(db), "call_seq": world["quality"]}}
    assert c.post(f"{P}/jump/to_requests", json={"rows": []}).status_code == 422
    tp1 = make_plant("TP1")
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": tp1}}).status_code == 403
    with db() as s:
        s.get(PpCall, world["work"]).plant_seq = tp1
    assert c.post(f"{P}/actions/receive", json={"rows": [{"call_seq": world["work"]}]}).status_code == 403
    assert world["work"] not in [r["call_seq"] for r in _q(c, db)["sheets"]["calls"]["rows"]]
