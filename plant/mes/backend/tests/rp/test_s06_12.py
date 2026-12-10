"""06-12 작업반공정진행 (06 5.12절, 7.17절, 8.1·8.3절). 시험 공장 TP1, 오늘 = 2027-01-19, 어제 = 2027-01-18."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code

from mes.modules.md.models import MdCrew
from mes.modules.rp import calc_services as calc
from mes.modules.rp.calc_services import rp_build

from ..md.helpers import grant_plants, make_crew, make_wc
from .helpers import PAST, TODAY, joints, plan, setup, wo

P = "/api/v1/mes/rp/06-12"


def _q(c, plant, key=None, **cond):
    body = {"cond": {"plant_seq": plant, "base_date": str(TODAY), **cond}}
    if key:
        body["key"], body["from"] = key, "crews"
    r = c.post(f"{P}/query", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _data(db, make_plant):
    """작업반 WCRP1-A: 배분(시작늦음) 1, 진행(종료늦음·중단) 1, 공정완료 1, 재작업지시(배분) 1. 작업반 WCRP1-B는 비어 있다."""
    ids = setup(db, make_plant)
    ids.crew_b = make_crew(db, ids.plant, ids.wc, "WCRP1-B")
    with db() as s:
        p = plan(s, ids.plant)
        a = wo(s, p, "TRPA00001", "배분", start=date(2027, 1, 17))
        b = wo(s, p, "TRPA00002", "진행", step=20, end=date(2027, 1, 17), is_stopped=True)
        wo(s, p, "TRPA00003", "공정완료", step=30, proc_done_at=datetime(2027, 1, 19, 8, 0))
        wo(s, p, "TRPA00004", "배분", rework_of=a)  # 재작업지시
        js = joints(s, b, ["용접", "취부"])
        ids.wo = {n: w.wo_seq for n, w in (("a", a), ("b", b))}
        ids.js = js
    return ids


def test_def(admin):  # 06 5.12: 조회조건·머리·시트 항목명, Jump 다섯
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "작업반공정진행" and d["kind"] == "조회"
    assert [f["label"] for f in d["cond"]] == ["공장", "기준일", "워크센터", "작업반", "늦음만", "재작업지시 포함"]
    assert next(f for f in d["cond"] if f["name"] == "include_rework")["default"] is True
    assert [f["label"] for f in d["head"]["fields"]] == ["기준일", "계산 방식", "작업반 수", "배분", "진행", "시작늦음", "종료늦음", "중단", "H 대기",
                                                          "배정 자격 차단"]
    sh = {s["id"]: s for s in d["sheets"]}
    vis = lambda sid: [f["label"] for f in sh[sid]["columns"] if not f.get("hidden")]  # noqa: E731
    assert vis("crews")[:9] == ["작업반", "워크센터", "반장", "그날 조업", "배분", "진행", "공정완료(그날)", "완료(그날)", "시작늦음"]
    assert "정지(분)" in vis("crews") and "배정 자격 차단" in vis("crews") and "호출 열림" in vis("crews")
    assert vis("wos")[:8] == ["작업반", "작업 순서", "작업지시번호", "작업구분", "품명", "공정·순서", "상태", "중단"]
    assert sh["crews"]["select_query"] is True
    assert [j["label"] for j in d["jumps"]] == ["작업지시관리", "공정실적조회", "관리자호출현황", "이음현황조회", "검사요청현황"]


def test_live_counts_equal_source(admin, db, make_plant):  # 06 7.17 오늘은 열 때 계산(규칙 ②), 늦음은 02 wo_late_of(규칙 ①)
    ids = _data(db, make_plant)
    res = _q(admin, ids.plant)
    h = res["head"]
    assert h["base_date"] == str(TODAY) and h["calc_mode"] == "10:00 조회 때 계산"
    rows = {r["crew_seq"]: r for r in res["sheets"]["crews"]["rows"]}
    a = rows[ids.crew]
    assert (a["wo_dispatched"], a["wo_in_progress"], a["late_start"], a["late_end"], a["stopped"]) == (2, 1, 1, 1, 1)  # 재작업지시 포함(기본 켬)
    assert a["wo_proc_done_day"] == 1 and a["shift_text"]
    b = rows[ids.crew_b]
    assert (b["wo_dispatched"], b["late_start"]) == (0, 0)
    assert (h["crew_cnt"], h["wo_dispatched"], h["wo_in_progress"], h["late_start"], h["late_end"], h["stopped"]) == (2, 2, 1, 1, 1, 1)
    assert res["sheets"]["crews"]["total"]["wo_dispatched"] == 2
    wos = {r["erp_wo_no"]: r for r in res["sheets"]["wos"]["rows"]}
    assert set(wos) == {"TRPA00001", "TRPA00002", "TRPA00003", "TRPA00004"}
    assert wos["TRPA00001"]["late_kind_nm"] == "시작늦음" and wos["TRPA00001"]["late_days"] == 2
    assert wos["TRPA00002"]["late_kind_nm"] == "종료늦음" and wos["TRPA00002"]["stopped"] is True
    assert wos["TRPA00004"]["kind_text"] == "R NCR-T-RP-1"  # 작업구분: 재작업이면 R과 원부적합번호
    assert (wos["TRPA00002"]["joint_text"], wos["TRPA00002"]["progress_pct"]) == ("용접 1/2", "50")
    assert wos["TRPA00003"]["progress_pct"] == "100" and wos["TRPA00003"]["joint_text"] == "용접 0/0"  # 용접 공정은 이음이 없어도 용접/전체를 보인다


def test_select_crew_returns_only_wos(admin, db, make_plant):  # 위 시트에서 작업반을 고르면(select_query) 아래 시트만
    ids = _data(db, make_plant)
    res = _q(admin, ids.plant, key={"crew_seq": ids.crew_b})
    assert res["head"] is None and list(res["sheets"]) == ["wos"] and res["sheets"]["wos"]["rows"] == []
    res = _q(admin, ids.plant, key={"crew_seq": ids.crew})
    assert len(res["sheets"]["wos"]["rows"]) == 4


def test_include_rework_and_late_only(admin, db, make_plant):  # 5.12 ☐재작업지시 포함, ☐늦음만
    ids = _data(db, make_plant)
    res = _q(admin, ids.plant, include_rework=False)
    a = next(r for r in res["sheets"]["crews"]["rows"] if r["crew_seq"] == ids.crew)
    assert (a["wo_dispatched"], a["late_start"]) == (1, 1) and "TRPA00004" not in {r["erp_wo_no"] for r in res["sheets"]["wos"]["rows"]}
    res = _q(admin, ids.plant, late_only=True)
    assert [r["crew_seq"] for r in res["sheets"]["crews"]["rows"]] == [ids.crew]
    assert {r["erp_wo_no"] for r in res["sheets"]["wos"]["rows"]} == {"TRPA00001", "TRPA00002"}
    res = _q(admin, ids.plant, crew_seq=ids.crew_b)  # 작업반 조건
    assert [r["crew_seq"] for r in res["sheets"]["crews"]["rows"]] == [ids.crew_b]


def test_past_day_reads_stored_aggregate(admin, db, make_plant):  # 06 7.17 지난 날은 rp_crew_day·rp_wo_day를 읽는다(규칙 ②)
    ids = _data(db, make_plant)
    res = _q(admin, ids.plant, base_date=str(PAST))
    assert res["head"]["calc_mode"] == "집계 없음(RP.DAILY가 아직 만들지 않았습니다)" and res["sheets"]["crews"]["rows"] == []
    with db() as s:
        rp_build(PAST, plant_seq=ids.plant, session=s)
    res = _q(admin, ids.plant, base_date=str(PAST))
    assert res["head"]["calc_mode"] == "RP.DAILY 집계 2027-01-19 10:00"
    a = next(r for r in res["sheets"]["crews"]["rows"] if r["crew_seq"] == ids.crew)
    assert (a["wo_dispatched"], a["wo_in_progress"], a["late_start"], a["late_end"]) == (2, 1, 1, 1)  # 그날(01-18) 기준: 시작 01-17 → 1일
    wos = {r["erp_wo_no"]: r for r in res["sheets"]["wos"]["rows"]}
    assert wos["TRPA00001"]["late_days"] == 1 and wos["TRPA00002"]["progress_pct"] == "50"
    # 집계 뒤에 원본이 바뀌어도 지난 날 화면은 그날 아침 값 그대로다
    with db() as s:
        w = s.scalars(select(calc.WoWorkorder).where(calc.WoWorkorder.erp_wo_no == "TRPA00001")).one()
        w.status = code("2501", "완료", session=s)
    res2 = _q(admin, ids.plant, base_date=str(PAST))
    assert next(r for r in res2["sheets"]["crews"]["rows"] if r["crew_seq"] == ids.crew)["wo_dispatched"] == 2


def test_hold_wait_counted(admin, db, make_plant, hold_for):  # 06 7.17 H 대기: 05 hold_check
    ids = _data(db, make_plant)
    hold_for({"TRPA00001"})
    res = _q(admin, ids.plant)
    assert res["head"]["hold_wait"] == 1
    assert next(r for r in res["sheets"]["wos"]["rows"] if r["erp_wo_no"] == "TRPA00001")["hold_wait"] is True


def test_leader_default_crew(db, make_plant, make_user, login_as):  # 5.12 조회조건: 반장은 자기 작업반이 기본
    ids = _data(db, make_plant)
    u = make_user("tlead", ["FOREMAN"])
    grant_plants(db, u.worker_seq, r=[ids.plant])
    with db() as s:
        s.get(MdCrew, ids.crew_b).leader_worker_seq = u.worker_seq
    res = _q(login_as("tlead"), ids.plant)
    assert [r["crew_seq"] for r in res["sheets"]["crews"]["rows"]] == [ids.crew_b]


def test_permissions(db, make_plant, make_user, login_as, admin):  # 8.1: FOREMAN·VIEWER R(읽기만). 8.3: 공장 데이터 권한 → 읽기 공장이 아니면 403
    ids = _data(db, make_plant)
    tp2 = make_plant("TP2")
    f = make_user("tfore", ["FOREMAN"])
    grant_plants(db, f.worker_seq, r=[ids.plant])
    c = login_as("tfore")
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": ids.plant, "base_date": str(TODAY)}}).status_code == 200
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": tp2, "base_date": str(TODAY)}}).status_code == 403  # 공장 범위
    make_user("tworker", ["WORKER"])  # WORKER는 06-12 권한이 없다
    assert login_as("tworker").post(f"{P}/query", json={"cond": {"plant_seq": ids.plant}}).status_code == 403
    v = make_user("tview", ["VIEWER"])
    grant_plants(db, v.worker_seq, r=[ids.plant])
    assert login_as("tview").post(f"{P}/query", json={"cond": {"plant_seq": ids.plant, "base_date": str(TODAY)}}).status_code == 200


def test_jumps(admin, db, make_plant):  # 5.12 Jump: 대상 화면의 조회조건 이름
    ids = _data(db, make_plant)
    res = _q(admin, ids.plant)
    crew = next(r for r in res["sheets"]["crews"]["rows"] if r["crew_seq"] == ids.crew)
    j = admin.post(f"{P}/jump/to_board", json={"rows": [crew]}).json()
    assert j["program_id"] == "02-03" and j["cond"] == {"plant_seq": ids.plant, "wc_seq": ids.wc, "crew_seq": ids.crew}
    j = admin.post(f"{P}/jump/to_results", json={"rows": [crew]}).json()
    assert j["program_id"] == "03-01" and j["cond"]["crew_seq"] == ids.crew and j["cond"]["work_date_from"] == str(TODAY)
    j = admin.post(f"{P}/jump/to_calls", json={"rows": [crew]}).json()
    assert j["program_id"] == "03-04" and j["cond"]["call_from"] == str(TODAY)
    wo_row = next(r for r in res["sheets"]["wos"]["rows"] if r["erp_wo_no"] == "TRPA00002")
    for jid, pid in (("to_joints", "04-11"), ("to_req", "05-04")):
        j = admin.post(f"{P}/jump/{jid}", json={"rows": [wo_row]}).json()
        assert j["program_id"] == pid and j["cond"]["erp_wo_no"] == "TRPA00002"
    assert admin.post(f"{P}/jump/to_board", json={"rows": []}).status_code == 422
