"""03-03 실적확인 (03 5.15절, 7.8·7.10절): 정의·조회·이상 표시·확인·정정(저장)·취소·추가·권한."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.pp import result_services as rs
from mes.modules.pp import services as pp
from mes.modules.pp.models import PpResult, PpResultWorker
from mes.modules.wo.models import WoWorkorder

from .helpers import FOREMAN, at, crew_seq, freeze, make_leader, outbox, pctx, result, save, setup_wo, worker_seq
from .scr import quiet_panels, closed, opened, p1_seq, row_of, user_as

pytestmark = pytest.mark.usefixtures("no_hold", "weld_done", "quiet_panels")

P = "/api/v1/mes/pp/03-03"
D = "2027-01-19"


def _q(c, db, **cond):
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db), "crew_seq": crew_seq(db), "work_date_from": D, "work_date_to": D,
                                           "unconfirmed_only": False, **cond}})
    assert r.status_code == 200, r.text
    return r.json()


def _nos(j):
    return [r["erp_wo_no"] for r in j["sheets"]["results"]["rows"]]


def _act(c, name, **body):
    return c.post(f"{P}/actions/{name}", json=body)


def _edit(c, seq, db):
    return c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db), "crew_seq": crew_seq(db)}, "key": {"result_seq": seq}, "from": "results"}).json()


@pytest.fixture()
def world(db, pop_worker):
    a, b = pop_worker("TS03001"), pop_worker("TS03002")
    w = {"a": a, "b": b}
    w["wo1"], _, w["r1"] = closed(db, a, "TS030001", h0=8, h1=10)  # 정상
    w["wo2"], _, w["r2"] = opened(db, b, "TS030002", h0=10, proc="P20")  # 작업중
    wo3, _, r3 = opened(db, a, "TS030003", h0=11, proc="P20")
    freeze(at(13))
    with db() as s:
        pp.pp_force_close(wo3, at(13), "시험 중단", session=s)
    w["wo3"], w["r3"] = wo3, r3
    freeze(at(16))
    return w


def test_def(admin):  # 5.15 버튼·조회조건·시트 열·편집 영역
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "실적확인" and d["kind"] == "처리" and d["layout"]["left"] == ["results", "persons"]
    assert [f["label"] for f in d["cond"]] == ["공장", "작업반", "작업일(부터)", "작업일(까지)", "미확인만", "이상만"]
    assert d["cond"][1]["required"] is True and d["cond"][4]["default"] is True
    assert [a["label"] for a in d["actions"]] == ["확인", "확인 취소", "실적 추가", "취소"] and "save" in d["buttons"]
    res = d["sheets"][0]
    assert [f["label"] for f in res["columns"] if not f.get("hidden")] == [
        "작업일", "조업", "실적번호", "작업지시번호", "공정", "품명", "시작", "종료", "작업시간", "정지", "인원", "작업공수", "양품", "불량", "공정완료", "종료구분",
        "상태", "송신 상태", "이상", "확인"]
    assert [f["label"] for f in d["sheets"][1]["columns"] if not f.get("hidden")] == [
        "작업일", "사번", "성명", "실적 수", "작업공수 합", "조업시간", "비율", "이상"]
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")][:11] == [
        "실적번호", "작업지시번호", "시작", "종료", "휴게 중 작업", "양품수량", "불량수량", "불량유형", "공정완료", "비고", "ERP 완료 안내"]
    assert d["head"]["fields"][-1]["required"] is True  # 사유★


def test_query_filters_and_anomalies(db, world, make_user, login_as):  # 5.15 조회조건, 이상 표시(자동·강제종료, 휴게 중 작업, 공수 비율)
    c = user_as(make_user, login_as, "t_pc_s03a", ["PRODCTL"])
    j = _q(c, db)
    assert sorted(_nos(j)) == ["TS030001", "TS030002", "TS030003"]
    r1, r3 = row_of(j, "results", erp_wo_no="TS030001"), row_of(j, "results", erp_wo_no="TS030003")
    assert r1["work_min"] == 120 and r1["good_qty"] == "0" and r1["confirm_text"] is None and "미달" in (r1["anomaly"] or "")  # 8시간 중 2시간
    assert "강제종료" in r3["anomaly"] and r3["close_kind_nm"] == "강제종료"
    assert [r["erp_wo_no"] for r in _q(c, db, anomaly_only=True)["sheets"]["results"]["rows"]]
    assert sorted(_nos(_q(c, db, unconfirmed_only=True))) == ["TS030001", "TS030003"]  # 종료 실적만 확인 대상
    ps = j["sheets"]["persons"]["rows"]
    assert {p["emp_no"] for p in ps} == {"TS03001", "TS03002"} and next(p for p in ps if p["emp_no"] == "TS03001")["results"] == 2
    assert _q(c, db, work_date_from="2027-01-20", work_date_to="2027-01-20")["sheets"]["results"]["rows"] == []
    d0 = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db), "crew_seq": crew_seq(db)}}).json()  # 작업일 기본 어제~오늘(오늘 = 1/19)
    assert sorted(_nos(d0)) == ["TS030001", "TS030003"]  # 미확인만 기본 켬 → 종료 실적만
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}}).status_code == 422  # 작업반★
    k = _edit(c, world["r1"], db)  # 행을 고르면 편집 영역과 그날의 작업자별
    assert k["head"]["result_no"] and k["head"]["start_at"] == "2027-01-19 08:00:00" and k["head"]["end_at"] == "2027-01-19 10:00:00"
    assert k["sheets"]["edit_workers"]["rows"][0]["emp_no"] == "TS03001" and k["sheets"]["persons"]["rows"]
    assert "results" not in k["sheets"]


def test_overlap_and_other_crew_anomaly(db, world, make_user, login_as):  # 5.15 이상: 시각 겹침, 다른 반 작업자
    with db() as s:
        w = s.scalars(select(PpResultWorker).where(PpResultWorker.result_seq == world["r3"])).first()
        w.from_at = at(9)  # r1(08~10)과 겹침
        w.other_crew = True
        s.get(PpResult, world["r3"]).start_at = at(9)
    c = user_as(make_user, login_as, "t_pc_s03b", ["PRODCTL"])
    r3 = row_of(_q(c, db), "results", erp_wo_no="TS030003")
    assert "시각 겹침" in r3["anomaly"] and "다른 반 작업자" in r3["anomaly"]


def test_confirm_and_unconfirm_rules(db, world, make_user, login_as):  # 7.10 [확인]: 반장 또는 생산관리, 종료 실적만, 확인 취소
    pc = user_as(make_user, login_as, "t_pc_s03c", ["PRODCTL"])
    row = row_of(_q(pc, db), "results", erp_wo_no="TS030001")
    fm = user_as(make_user, login_as, "t_fm_s03c", ["FOREMAN"])
    assert _act(fm, "confirm", rows=[row]).status_code == 403  # 반장이 아닌 작업반
    assert _act(pc, "confirm", rows=[]).status_code == 422
    assert _act(pc, "confirm", rows=[row_of(_q(pc, db), "results", erp_wo_no="TS030002")]).status_code == 409  # 작업중
    assert _act(pc, "confirm", rows=[row]).json()["message"] == "1건을 확인했습니다."
    r = row_of(_q(pc, db), "results", erp_wo_no="TS030001")
    assert r["confirm_text"] and sorted(_nos(_q(pc, db, unconfirmed_only=True))) == ["TS030003"]
    make_leader(db, fm.worker_seq)  # 이제 fm이 반장
    assert _act(fm, "unconfirm", rows=[row]).json()["message"] == "1건의 확인을 취소했습니다."
    assert _act(fm, "confirm", rows=[row]).status_code == 200
    with db() as s:
        assert s.get(PpResult, world["r1"]).confirmed_by == fm.worker_seq
    wk = user_as(make_user, login_as, "t_wk_s03c", ["WORKER"])
    assert _act(wk, "confirm", rows=[row]).status_code == 403
    vw = user_as(make_user, login_as, "t_vw_s03c", ["VIEWER"])  # 읽기만
    assert _act(vw, "confirm", rows=[row]).status_code == 403


def test_edit_save_correction(db, world, make_user, login_as):  # 7.8 정정(관리 화면): 통지 순번 +1, 확인이 풀림, 사유★
    pc = user_as(make_user, login_as, "t_pc_s03d", ["PRODCTL"])
    row = row_of(_q(pc, db), "results", erp_wo_no="TS030001")
    assert _act(pc, "confirm", rows=[row]).status_code == 200
    head = _edit(pc, world["r1"], db)["head"]
    body = {"head": {**head, "end_at": "2027-01-19 09:30:00", "reason": None}, "sheets": {}}
    assert pc.post(f"{P}/save", json=body).status_code == 422  # 사유★
    body["head"]["reason"] = "단말 지연"
    r = pc.post(f"{P}/save", json=body)
    assert r.status_code == 200 and "정정했습니다(통지 순번 2)" in r.json()["message"] and r.json()["key"] == {"result_seq": world["r1"]}
    x = result(db, world["r1"])
    assert x["end_at"] == at(9, 30) and x["work_min"] == 90 and x["confirmed_by"] is None and x["seq_no"] == 2
    assert [o["seq_no"] for o in outbox(db, "IF-MES-03", x["result_no"])] == [2]
    with db() as s:
        assert s.get(PpResult, world["r1"]).src_kind == "POP"  # 원 경로는 그대로, 이력은 관리화면
    from mes.modules.pp.models import PpResultHist

    with db() as s:
        h = s.scalars(select(PpResultHist).where(PpResultHist.result_seq == world["r1"]).order_by(PpResultHist.hist_seq.desc())).first()
        assert h.src_kind == "관리화면" and h.reason == "단말 지연" and h.user_seq == pc.user_seq


def test_edit_workers_and_stops_delta(db, world, make_user, login_as, pop_worker):  # 5.15 편집 영역: 작업자 행·정지 행(바뀐 행만 와도 전체를 만든다)
    nb = pop_worker("TS03009")
    pc = user_as(make_user, login_as, "t_pc_s03e", ["PRODCTL"])
    k = _edit(pc, world["r1"], db)
    head = k["head"]
    w0 = k["sheets"]["edit_workers"]["rows"][0]
    body = {"head": {**head, "reason": "사람 추가, 정지 추가"},
            "sheets": {"edit_workers": [{"_state": "A", "emp_no": "TS03009", "is_rep": False, "from_at": "2027-01-19 08:00:00", "to_at": "2027-01-19 10:00:00"}],
                       "edit_stops": [{"_state": "A", "stop_reason": code("3504", "자재대기"), "from_at": "2027-01-19 08:30:00",
                                       "to_at": "2027-01-19 08:50:00", "memo": "시험"}]}}
    assert pc.post(f"{P}/save", json=body).status_code == 200
    x = result(db, world["r1"])
    assert x["worker_cnt"] == 2 and x["stop_min"] == 20
    k2 = _edit(pc, world["r1"], db)
    assert {r["emp_no"] for r in k2["sheets"]["edit_workers"]["rows"]} == {"TS03001", "TS03009"} and k2["sheets"]["edit_stops"]["rows"][0]["memo"] == "시험"
    rows = {r["emp_no"]: r for r in k2["sheets"]["edit_workers"]["rows"]}
    body = {"head": {**k2["head"], "reason": "사람 빼기"}, "sheets": {"edit_workers": [{"_state": "D", **rows["TS03009"]}]}}
    assert pc.post(f"{P}/save", json=body).status_code == 200
    assert result(db, world["r1"])["worker_cnt"] == 1
    rows = _edit(pc, world["r1"], db)["sheets"]["edit_workers"]["rows"]
    body = {"head": {**head, "reason": "마지막 사람 빼기"}, "sheets": {"edit_workers": [{"_state": "D", **rows[0]}]}}
    r = pc.post(f"{P}/save", json=body)
    assert r.status_code == 422 and r.json()["code"] == "no_worker"
    assert pc.post(f"{P}/save", json={"head": None, "sheets": {}}).status_code == 422


def test_edit_permissions(db, world, make_user, login_as):  # 7.8 반장은 자기 작업반만, 읽기 권한자는 저장 못 함
    pc = user_as(make_user, login_as, "t_pc_s03f", ["PRODCTL"])
    head = _edit(pc, world["r1"], db)["head"]
    body = {"head": {**head, "remark": "x", "reason": "사유"}, "sheets": {}}
    fm = user_as(make_user, login_as, "t_fm_s03f", ["FOREMAN"])
    r = fm.post(f"{P}/save", json=body)
    assert r.status_code == 403 and r.json()["code"] == "forbidden"  # 자기가 반장인 작업반이 아님
    make_leader(db, fm.worker_seq)
    assert fm.post(f"{P}/save", json=body).status_code == 200
    assert user_as(make_user, login_as, "t_vw_s03f", ["VIEWER"]).post(f"{P}/save", json=body).status_code == 403
    assert user_as(make_user, login_as, "t_wk_s03f", ["WORKER"]).post(f"{P}/save", json=body).status_code == 403


def test_cancel_and_done_workorder_rules(db, world, make_user, login_as):  # 7.8 취소: 사유★, 작업지시가 완료면 생산관리만 + 확인 창(confirm_done)
    pc = user_as(make_user, login_as, "t_pc_s03g", ["PRODCTL"])
    row = row_of(_q(pc, db), "results", erp_wo_no="TS030001")
    assert _act(pc, "cancel", rows=[row], params={}).status_code == 422
    with db() as s:
        wo = s.get(WoWorkorder, world["wo1"])
        wo.status, wo.erp_status = code("2501", "완료", session=s), code("6012", "완료", session=s)
    r = _act(pc, "cancel", rows=[row], params={"reason": "오입력"})
    assert r.status_code == 409 and r.json()["code"] == "confirm_required" and "ERP 완료" in r.json()["message"]
    fm = user_as(make_user, login_as, "t_fm_s03g", ["FOREMAN"])
    make_leader(db, fm.worker_seq)
    assert _act(fm, "cancel", rows=[row], params={"reason": "오입력", "confirm_done": True}).status_code == 403  # 완료 작업지시는 생산관리만
    assert _act(pc, "cancel", rows=[row], params={"reason": "오입력", "confirm_done": True}).json()["message"].startswith("1건을 취소했습니다")
    assert result(db, world["r1"])["status_name"] == "취소"
    assert _nos(_q(pc, db)).count("TS030001") == 0  # 취소 실적은 목록에서 빠진다
    again = _act(pc, "cancel", rows=[row], params={"reason": "또"})
    assert again.status_code == 409


def test_cancel_blocked_by_linked_records(db, world, make_user, login_as, monkeypatch):  # 7.8 묶인 기록이 있으면 취소할 수 없다
    monkeypatch.setitem(pp.PANELS, "ZZ_LINK", pp.PanelSpec("ZZ_LINK", "작업조건", "04", lambda c: {}, lambda c: None, lambda seq: 2, object()))
    pc = user_as(make_user, login_as, "t_pc_s03h", ["PRODCTL"])
    row = row_of(_q(pc, db), "results", erp_wo_no="TS030001")
    r = _act(pc, "cancel", rows=[row], params={"reason": "x"})
    assert r.status_code == 409 and r.json()["code"] == "linked_records" and "ZZ_LINK" in r.json()["message"]


def test_add_result(db, world, make_user, login_as, pop_worker):  # 7.8 추가: 바로 종료 실적, 경로 관리화면, 배분 작업지시는 진행으로
    pop_worker("TS03021")
    wo, _ = setup_wo(db, "TS030021", proc="P20", status="배분")
    freeze(at(17))
    pc = user_as(make_user, login_as, "t_pc_s03i", ["PRODCTL"])
    p = {"erp_wo_no": "TS030021", "start_at": "2027-01-19 13:00:00", "end_at": "2027-01-19 15:00:00", "emp_nos": "TS03021", "reason": "POP 장애"}
    assert _act(pc, "add", params={**p, "reason": None}).status_code == 422
    assert _act(pc, "add", params={**p, "erp_wo_no": "NOPE"}).status_code == 404
    r = _act(pc, "add", params={**p, "stop_reason": code("3504", "자재대기"), "stop_from": "2027-01-19 13:10:00", "stop_to": "2027-01-19 13:30:00"})
    assert r.status_code == 200 and "을(를) 추가했습니다" in r.json()["message"]
    with db() as s:
        x = s.scalars(select(PpResult).where(PpResult.wo_seq == wo)).one()
        assert x.src_kind == "관리화면" and x.stop_min == 20 and x.work_min == 100
        assert x.status == code("3501", "종료", session=s) and x.start_at == at(13)
        assert s.get(WoWorkorder, wo).status == code("2501", "진행", session=s)
    assert _act(pc, "add", params={**p, "end_at": "2027-01-19 23:00:00"}).status_code == 422  # 종료가 지금(17시) 뒤
    fm = user_as(make_user, login_as, "t_fm_s03i", ["FOREMAN"])
    assert _act(fm, "add", params=p).status_code == 403  # 자기가 반장인 작업반이 아님


def test_plant_scope(db, world, make_user, login_as, make_plant):  # 8.3 공장 범위 밖
    tp1 = make_plant("TP1")
    pc = user_as(make_user, login_as, "t_pc_s03j", ["PRODCTL"])
    assert pc.post(f"{P}/query", json={"cond": {"plant_seq": tp1, "crew_seq": crew_seq(db)}}).status_code == 403
    with db() as s:
        s.get(PpResult, world["r1"]).plant_seq = tp1
    assert pc.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db), "crew_seq": crew_seq(db)}, "key": {"result_seq": world["r1"]}, "from": "results"}).status_code == 403
    assert _act(pc, "confirm", rows=[{"result_seq": world["r1"]}]).status_code == 403
    assert "TS030001" not in _nos(_q(pc, db))
