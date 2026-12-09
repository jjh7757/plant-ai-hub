"""03-01 공정실적조회 (03 5.13절): 정의·조회조건·합계·아래 탭·Jump·데이터 권한."""

from __future__ import annotations

import pytest

from plant_common import clock

from mes.modules.pp import result_services as rs
from mes.modules.pp import services as pp

from .helpers import FOREMAN, at, freeze, pctx, save, worker_seq
from .scr import quiet_panels, closed, opened, p1_seq, result_no, row_of, user_as

pytestmark = pytest.mark.usefixtures("no_hold", "weld_done", "quiet_panels")

P = "/api/v1/mes/pp/03-01"


def _q(c, db, **cond):
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db), "work_date_from": "2027-01-19", "work_date_to": "2027-01-19", **cond}})
    assert r.status_code == 200, r.text
    return r.json()


def _nos(j):
    return [r["erp_wo_no"] for r in j["sheets"]["results"]["rows"]]


@pytest.fixture()
def world(db, pop_worker):
    a, b = pop_worker("TS01001"), pop_worker("TS01002")
    out = {"a": a, "b": b}
    out["wo1"], _, out["r1"] = closed(db, a, "TS010001", done=True, h0=8, h1=10, foreman=worker_seq(db, FOREMAN))  # 양품 1, 공정완료
    out["wo2"], _, out["r2"] = opened(db, b, "TS010002", h0=10)  # 작업중
    wo3, _, r3 = opened(db, a, "TS010003", h0=11, proc="P20")
    freeze(at(13))
    with db() as s:
        pp.pp_force_close(wo3, at(13), "시험 중단", session=s)
    out["wo3"], out["r3"] = wo3, r3
    out["wo4"], _, out["r4"] = closed(db, a, "TS010004", proc="P20", h0=14, h1=15, work_kind="재작업", step_no=None, rework_step=10)
    freeze(at(16))
    return out


def test_def(admin):  # 5.13 버튼·조회조건·시트·탭·Jump(글자 그대로)
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "공정실적조회" and d["kind"] == "조회" and d["buttons"] == ["query"]
    assert [f["label"] for f in d["cond"]] == [
        "공장", "작업일(부터)", "작업일(까지)", "워크센터", "작업반", "공정", "작업지시번호", "생산계획번호", "프로젝트", "호기", "작업자", "실적상태",
        "송신 상태", "공정완료만", "수량 있는 것만", "자동·강제 종료만", "미확인만", "재작업만"]
    assert d["cond"][0]["name"] == "plant_seq" and d["cond"][0]["required"] is True
    labels = [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")]
    assert labels[:12] == ["작업일", "실적번호", "작업지시번호", "상태", "종료구분", "공정", "순서", "워크센터", "작업반", "조업", "품번", "품명"]
    assert "송신 상태(IF-MES-03)" in labels and "반장 확인" in labels and labels[-1] == "단말" and "LotNo" in labels
    assert [t["label"] for t in d["tabs"]] == ["작업자", "작업정지", "자재투입", "묶인 기록", "정정 이력", "송신"]
    assert [j["label"] for j in d["jumps"]] == ["작업이력조회", "실적확인", "작업지시조회", "자재투입조회", "연동내역조회", "묶인 기록 보기"]
    assert d["sheets"][0]["total_row"] is True and d["sheets"][0]["select_query"] is True


def test_query_default_status_total_and_filters(db, world, make_user, login_as):  # 5.13 조회조건: 상태 기본 작업중·종료, 합계, 체크 조건
    c = user_as(make_user, login_as, "t_pc_s01a", ["PRODCTL"])
    j = _q(c, db)
    assert sorted(_nos(j)) == ["TS010001", "TS010002", "TS010003", "TS010004"]
    row = row_of(j, "results", erp_wo_no="TS010001")
    assert row["status_nm"] == "종료" and row["close_kind_nm"] == "정상" and row["proc_name"] and row["is_proc_done"] is True
    assert row["work_min"] == 60 + 60 and row["worker_cnt"] == 1 and row["rep_name"] and row["item_no"] and row["send_state_name"] == "대기"
    assert row["good_qty"] == "1" and row["seq_no"] == 1 and row["pjt_no"] and row["unit_name"] and row["step_no"] == 10
    tot = j["sheets"]["results"]["total"]
    assert tot["result_no"] == "합계 4건" and tot["good_qty"] == "1" and tot["row_count"] == 4
    live = row_of(j, "results", erp_wo_no="TS010002")
    assert live["status_nm"] == "작업중" and live["work_min"] >= 0 and live["end_at"] is None
    assert _nos(_q(c, db, proc_done_only=True)) == ["TS010001"]
    assert _nos(_q(c, db, qty_only=True)) == ["TS010001"]
    assert _nos(_q(c, db, auto_force_only=True)) == ["TS010003"]
    assert sorted(_nos(_q(c, db, unconfirmed_only=True))) == ["TS010001", "TS010003", "TS010004"]  # 종료 실적만, 작업중은 아님
    assert _nos(_q(c, db, rework_only=True)) == ["TS010004"]
    assert _nos(_q(c, db, erp_wo_no="TS010002")) == ["TS010002"]
    assert _nos(_q(c, db, status="3501001")) == ["TS010002"]
    assert _nos(_q(c, db, worker_seq=world["b"])) == ["TS010002"]
    assert _nos(_q(c, db, proc_seq=row["proc_seq"] if "proc_seq" in row else None)) != []
    assert _nos(_q(c, db, work_date_from="2027-01-20", work_date_to="2027-01-20")) == []


def test_filters_by_confirm_send_and_codes(db, world, make_user, login_as):  # 5.13 미확인만, 송신 상태, 워크센터·작업반·생산계획·프로젝트
    with db() as s:
        rs.confirm_results([world["r4"]], pctx(worker_seq(db, FOREMAN)), session=s)
    c = user_as(make_user, login_as, "t_pc_s01b", ["PRODCTL"])
    assert sorted(_nos(_q(c, db, unconfirmed_only=True))) == ["TS010001", "TS010003"]  # 확인한 실적은 빠진다
    r4 = row_of(_q(c, db), "results", erp_wo_no="TS010004")
    assert r4["confirmed_by_name"] and r4["confirmed_at"]
    crew = r4["crew_seq"]
    assert len(_nos(_q(c, db, crew_seq=crew))) == 4
    j = _q(c, db, send_state="1516003")  # 성공
    assert _nos(j) == []
    from sqlalchemy import select

    from mes.modules.ifm.models import IfOutbox
    from plant_common.codes import code

    with db() as s:
        no = result_no(db, world["r1"])
        for o in s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-03", IfOutbox.if_key == no)):
            o.state = code("1516", "실패", session=s)
    j = _q(c, db, send_state="1516004")
    assert _nos(j) == ["TS010001"] and j["sheets"]["results"]["rows"][0]["send_failed"] is True  # 5.13 규칙 ③ 실패는 빨강


def test_default_date_today_and_wo_no_anchor(db, world, make_user, login_as):  # 5.13 작업일 기본 오늘, 02-04 Jump 조건(작업지시번호)은 날짜로 가리지 않는다
    freeze(at(9, day=25))
    c = user_as(make_user, login_as, "t_pc_s01c", ["PRODCTL"])
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}}).json()
    assert r["sheets"]["results"]["rows"] == []  # 오늘(1/25)의 실적은 없다
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db), "erp_wo_no": "TS010001"}}).json()  # 02-04 [작업실적]이 여는 조건 이름
    assert _nos(r) == ["TS010001"]
    freeze(at(9, 30, day=25))
    from mes.modules.pp.models import PpResult

    with db() as s:
        s.get(PpResult, world["r1"]).work_date = clock.today()
    assert _nos(c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}}).json()) == ["TS010001"]  # 기본은 오늘


def test_detail_tabs_by_select(db, world, make_user, login_as):  # 5.13 아래 탭: 작업자·작업정지·자재투입·묶인 기록·정정 이력·송신
    save(db, "정정", pctx(world["a"]), {"result_seq": world["r1"], "end_at": at(9, 30).isoformat(), "reason": "시험 정정"})
    with db() as s:
        rs.stop_start(world["r2"], "자재대기", pctx(world["b"]), session=s)
    c = user_as(make_user, login_as, "t_pc_s01d", ["PRODCTL"])
    k = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}, "key": {"result_seq": world["r1"]}, "from": "results"}).json()
    assert "results" not in k["sheets"]
    w = k["sheets"]["workers"]["rows"][0]
    assert w["worker_name"] and w["role_nm"] and w["is_rep"] is True and w["work_min"] == 90 and w["emp_no"] == "TS01001"
    assert w["welder_stamp"] is None  # 용접사가 아니면 빈칸
    h = k["sheets"]["hist"]["rows"][-1]
    assert h["seq_no"] == 2 and h["act_name"] == "정정" and "end_at" in h["changes"] and h["reason"] == "시험 정정"
    ob = {o["if_no"]: o for o in k["sheets"]["outbox"]["rows"]}
    assert {"IF-MES-03", "IF-MES-04"} <= set(ob) and ob["IF-MES-03"]["seq_no"] in (1, 2)
    assert k["sheets"]["inputs"]["rows"] == [] and k["sheets"]["stops"]["rows"] == []
    k2 = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}, "key": {"result_seq": world["r2"]}, "from": "results"}).json()
    st = k2["sheets"]["stops"]["rows"][0]
    assert st["stop_reason_nm"] == "자재대기" and st["to_at"] is None and st["started_by_name"]
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}, "key": {"result_seq": 999999}, "from": "results"}).status_code == 404


def test_linked_tab_and_jump(db, world, make_user, login_as, monkeypatch):  # 5.13 [묶인 기록]: 패널별 linked_count와 그 패널 화면 링크
    monkeypatch.setitem(pp.PANELS, "ZZ_TEST", pp.PanelSpec("ZZ_TEST", "작업조건", "04", lambda c: {}, lambda c: None, lambda seq: 3, object()))
    monkeypatch.setitem(pp.PANELS, "WD_WELD", pp.PanelSpec("WD_WELD", "작업조건", "04", lambda c: {}, lambda c: None, lambda seq: 2, object()))
    c = user_as(make_user, login_as, "t_pc_s01e", ["PRODCTL"])
    k = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}, "key": {"result_seq": world["r1"]}, "from": "results"}).json()
    rows = {r["panel_cd"]: r for r in k["sheets"]["linked"]["rows"]}
    assert rows["WD_WELD"]["count"] == 2 and rows["WD_WELD"]["link_program"] == "04-12" and rows["ZZ_TEST"]["count"] == 3
    j = c.post(f"{P}/jump/to_linked", json={"rows": [rows["WD_WELD"]]}).json()
    assert j["program_id"] == "04-12" and j["cond"]["result_no"] == result_no(db, world["r1"])
    assert c.post(f"{P}/jump/to_linked", json={"rows": [rows["ZZ_TEST"]]}).status_code == 422  # 가는 화면이 없는 줄


def test_jumps(db, world, make_user, login_as):  # 5.13 Jump: 이력·실적확인·작업지시·자재투입·연동내역
    c = user_as(make_user, login_as, "t_pc_s01f", ["PRODCTL"])
    row = row_of(_q(c, db), "results", erp_wo_no="TS010001")
    j = c.post(f"{P}/jump/to_events", json={"rows": [row]}).json()
    assert j["program_id"] == "03-02" and j["cond"]["result_no"] == row["result_no"] and j["cond"]["plant_seq"] == p1_seq(db)
    j = c.post(f"{P}/jump/to_confirm", json={"rows": [row]}).json()
    assert j["program_id"] == "03-03" and j["cond"]["crew_seq"] == row["crew_seq"] and j["cond"]["work_date_from"] == "2027-01-19"
    assert c.post(f"{P}/jump/to_wo", json={"rows": [row]}).json()["cond"]["erp_wo_no"] == "TS010001"
    assert c.post(f"{P}/jump/to_inputs", json={"rows": [row]}).json()["program_id"] == "03-09"
    j = c.post(f"{P}/jump/to_if_log", json={"rows": [row]}).json()
    assert j["program_id"] == "01-33" and j["cond"]["if_key"] == row["result_no"]
    assert c.post(f"{P}/jump/to_events", json={"rows": []}).status_code == 422


def test_plant_scope_and_permissions(db, world, make_user, login_as, make_plant):  # 8.3 공장 범위 밖은 403·안 보임, 화면 권한
    tp1 = make_plant("TP1")
    c = user_as(make_user, login_as, "t_pc_s01g", ["PRODCTL"])
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": tp1}}).status_code == 403
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 422
    from mes.modules.pp.models import PpResult

    with db() as s:
        s.get(PpResult, world["r1"]).plant_seq = tp1  # 다른 공장의 실적
    j = _q(c, db)
    assert "TS010001" not in _nos(j) and j["sheets"]["results"]["total"]["row_count"] == 3
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}, "key": {"result_seq": world["r1"]}, "from": "results"}).status_code == 403
    w = user_as(make_user, login_as, "t_wk_s01g", ["WORKER"])  # 작업자는 관리 화면이 없다
    assert w.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}}).status_code == 403
    assert user_as(make_user, login_as, "t_vw_s01g", ["VIEWER"]).post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}}).status_code == 200


def test_excel(db, world, make_user, login_as):  # 5.13 엑셀
    c = user_as(make_user, login_as, "t_pc_s01h", ["PRODCTL"])
    r = c.get(f"{P}/excel", params={"plant_seq": p1_seq(db), "work_date_from": "2027-01-19", "work_date_to": "2027-01-19"})
    assert r.status_code == 200 and r.content[:2] == b"PK"


def test_opened_from_02_04_jump(db, world, make_user, login_as):  # 5.13 규칙 ①: 02-04 [작업실적]이 넘기는 조건 이름으로 03-01이 조회된다
    c = user_as(make_user, login_as, "t_pc_s01i", ["PRODCTL"])
    row = {"plant_seq": p1_seq(db), "erp_wo_no": "TS010001"}
    j = c.post("/api/v1/mes/wo/02-04/jump/to_work_result", json={"rows": [row]}).json()
    assert j["program_id"] == "03-01"
    r = c.post(f"{P}/query", json={"cond": j["cond"]})  # 02-04가 넘긴 조건 그대로(작업일은 비어 있다)
    assert r.status_code == 200 and _nos(r.json()) == ["TS010001"]


def test_screens_are_implemented_in_menu(admin):  # 03-01~03-04·03-09·03-10·03-12가 메뉴에서 만들어진 화면으로 보인다
    menu = admin.get("/api/v1/mes/sy/menu").json()
    leaves = {sc["program_id"]: sc for main in menu["menu"] for fo in main["children"] for sc in fo.get("children", []) if "program_id" in sc}
    for pid in ("03-01", "03-02", "03-03", "03-04", "03-09", "03-10", "03-12"):
        assert leaves[pid]["implemented"] is True, pid
