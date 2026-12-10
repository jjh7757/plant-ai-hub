"""06-14 호기별제작진행 (06 5.14절, 7.17절, 8.3절). 시험 공장 TP1, 오늘 = 2027-01-19, 어제 = 2027-01-18."""

from __future__ import annotations

from datetime import datetime

from mes.modules.rp.calc_services import rp_build

from ..md.helpers import grant_plants
from .helpers import PAST, TODAY, joints, nde, plan, setup, wo

P = "/api/v1/mes/rp/06-14"
WBS = "00000000-0000-0000-0000-00000000T453"


def _q(c, plant, key=None, **cond):
    body = {"cond": {"plant_seq": plant, "base_date": str(TODAY), "pjt_no": "T-RP-PJT", **cond}}
    if key:
        body["key"], body["from"] = key, "units"
    r = c.post(f"{P}/query", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _data(db, make_plant):
    """호기 U1: 생산계획 둘(같은 WBS 4.5.3) — 첫 계획에 5건(완료 2·진행·배분·접수)과 재작업 1건. 호기 U2: 계획 하나. 다른 프로젝트 하나."""
    ids = setup(db, make_plant)
    with db() as s:
        p1 = plan(s, ids.plant, "T-RP-PLAN-1", wbs_key=WBS, wbs_no="4.5.3", wbs_name="[2호기] 고압 모듈 용접")
        ws = [wo(s, p1, f"TRPF0000{i}", st, step=i * 10, proc=pr) for i, (st, pr) in enumerate(
            [("완료", "P50"), ("완료", "P70"), ("진행", "P50"), ("배분", "P70"), ("접수", "P50")], start=1)]
        wo(s, p1, "TRPF00009", "배분", rework_of=ws[0])
        p2 = plan(s, ids.plant, "T-RP-PLAN-2", wbs_key=WBS, wbs_no="4.5.3", wbs_name="[2호기] 고압 모듈 용접")
        wo(s, p2, "TRPF10001", "완료", step=10)
        wo(s, p2, "TRPF10002", "진행", step=20)
        js = joints(s, ws[0], ["합격", "합격", "불합격"], prefix="T-RP-F")
        nde(s, js[0], "합격")
        nde(s, js[1], "합격")
        nde(s, js[2], "불합격")
        p3 = plan(s, ids.plant, "T-RP-PLAN-3", unit="T-RP-U2")
        wo(s, p3, "TRPF20001", "완료", step=10)
        other = plan(s, ids.plant, "T-RP-PLAN-4", pjt="T-RP-PJT-X", unit="T-RP-UX")
        wo(s, other, "TRPF30001", "완료", step=10)
        ids.plans = (p1.plan_seq, p2.plan_seq, p3.plan_seq)
    return ids


def test_def(admin):  # 06 5.14: 조회조건·시트 셋·Jump 넷
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "호기별제작진행" and d["kind"] == "조회"
    assert [f["label"] for f in d["cond"]] == ["공장", "기준일", "프로젝트", "호기", "재작업 제외"]
    assert next(f for f in d["cond"] if f["name"] == "pjt_no")["required"] is True
    assert next(f for f in d["cond"] if f["name"] == "exclude_rework")["default"] is True
    sh = {s["id"]: s for s in d["sheets"]}
    assert [f["label"] for f in sh["units"]["columns"] if not f.get("hidden")][:6] == [
        "호기번호", "호기품명", "생산계획 수", "작업지시(완료/전체)", "진행률(%)", "진행"]
    assert [f["label"] for f in sh["wbs"]["columns"] if not f.get("hidden")] == ["호기", "WBS", "생산계획 수", "작업지시(완료/전체)", "진행률(%)"]
    assert [f["label"] for f in sh["plans"]["columns"] if not f.get("hidden")] == [
        "생산계획번호", "품명", "공정흐름", "공정 띠", "생산 Lot·상태", "이음 진행", "미결 부적합", "이동표", "상위 투입"]
    assert sh["units"]["select_query"] is True
    assert [j["label"] for j in d["jumps"]] == ["작업지시진행조회", "데이터북조립", "역추적", "이음현황조회"]


def test_unit_rows_exclude_rework(admin, db, make_plant):  # 06 5.14 규칙 ①: 재작업지시는 분자·분모에서 뺀다(02-05와 같다)
    ids = _data(db, make_plant)
    res = _q(admin, ids.plant)
    units = {r["unit_no"]: r for r in res["sheets"]["units"]["rows"]}
    assert set(units) == {"T-RP-U1", "T-RP-U2"}  # 다른 프로젝트는 빠진다
    u1 = units["T-RP-U1"]
    assert (u1["plan_cnt"], u1["wo_text"], u1["progress_pct"]) == (2, "3/7", "42.9")  # 완료 3(2 + 1) ÷ 작업지시 7(5 + 2), 재작업 1건 제외
    assert (u1["wo_in_progress"], u1["wo_dispatched"], u1["wo_received"], u1["wo_rework"]) == (2, 1, 1, 1)
    assert u1["joint_text"] == "3/3" and u1["judge_text"] == "합격 2 · 불합격 1 / 3" and u1["unit_name"] == "시험호기 T-RP-U1"
    assert units["T-RP-U2"]["wo_text"] == "1/1" and units["T-RP-U2"]["progress_pct"] == "100"
    assert res["sheets"]["units"]["total"]["wo_text"] == "4/8"
    res = _q(admin, ids.plant, exclude_rework=False)  # 끄면 재작업지시(배분)를 분모에 넣는다
    assert {r["unit_no"]: r["wo_text"] for r in res["sheets"]["units"]["rows"]}["T-RP-U1"] == "3/8"


def test_wbs_groups_and_plans(admin, db, make_plant):  # 06 5.14 가운데 시트: 같은 호기의 같은 작업 키(wbs_key) 묶음. 아래 시트: 생산계획과 공정 띠
    ids = _data(db, make_plant)
    res = _q(admin, ids.plant)
    wbs = res["sheets"]["wbs"]["rows"]
    g = next(r for r in wbs if r["unit_no"] == "T-RP-U1")
    assert (g["wbs_label"], g["plan_cnt"], g["wo_text"]) == ("4.5.3 [2호기] 고압 모듈 용접", 2, "3/7")
    assert next(r for r in wbs if r["unit_no"] == "T-RP-U2")["wbs_label"]  # WBS 번호가 비면 첫 생산계획의 품명
    plans = {r["erp_plan_no"]: r for r in res["sheets"]["plans"]["rows"]}
    p1 = plans["T-RP-PLAN-1"]
    assert p1["strip"] == "P50 완료 → P70 완료 → P50 진행 → P70 배분 → P50 접수 (+R P50 배분)"  # 재작업지시는 원작업지시 뒤에 붙는 괄호
    assert p1["joint_text"] == "용접 3/3 · 판정 3/3 · 합격 2 · 불합격 1"
    assert p1["lot_text"].startswith("T-RP-PLAN-1-01")


def test_select_unit_returns_wbs_and_plans_only(admin, db, make_plant):  # 위 시트에서 호기를 고르면 가운데·아래 시트만
    ids = _data(db, make_plant)
    res = _q(admin, ids.plant, key={"unit_no": "T-RP-U2"})
    assert res["head"] is None and set(res["sheets"]) == {"wbs", "plans"}
    assert [r["erp_plan_no"] for r in res["sheets"]["plans"]["rows"]] == ["T-RP-PLAN-3"]
    assert _q(admin, ids.plant, unit_no="T-RP-U1")["sheets"]["units"]["rows"][0]["unit_no"] == "T-RP-U1"


def test_pjt_required(admin, db, make_plant):  # 5.14 프로젝트★
    ids = _data(db, make_plant)
    r = admin.post(f"{P}/query", json={"cond": {"plant_seq": ids.plant, "base_date": str(TODAY), "pjt_no": ""}})
    assert r.status_code == 422


def test_past_day_reads_rp_unit_day(admin, db, make_plant):  # 06 7.17 지난 날은 rp_plan_day·rp_unit_day
    ids = _data(db, make_plant)
    assert _q(admin, ids.plant, base_date=str(PAST))["sheets"]["units"]["rows"] == []  # 집계 없음
    with db() as s:
        rp_build(PAST, plant_seq=ids.plant, session=s)
    # 집계 뒤에 원본이 바뀌어도 그날 값이다
    with db() as s:
        from mes.modules.wo.models import WoWorkorder
        from plant_common.codes import code
        from sqlalchemy import select

        w = s.scalars(select(WoWorkorder).where(WoWorkorder.erp_wo_no == "TRPF00003")).one()
        w.status = code("2501", "완료", session=s)
    res = _q(admin, ids.plant, base_date=str(PAST))
    u1 = next(r for r in res["sheets"]["units"]["rows"] if r["unit_no"] == "T-RP-U1")
    assert (u1["wo_text"], u1["progress_pct"]) == ("3/7", "42.9")
    assert len(res["sheets"]["plans"]["rows"]) == 3
    res = _q(admin, ids.plant)  # 오늘은 원본 그대로: 4/7
    assert next(r for r in res["sheets"]["units"]["rows"] if r["unit_no"] == "T-RP-U1")["wo_text"] == "4/7"
    # 재작업 제외를 끄면 지난 날도 원본에서 센다(집계는 재작업을 뺀 값만 저장한다)
    res = _q(admin, ids.plant, base_date=str(PAST), exclude_rework=False)
    assert next(r for r in res["sheets"]["units"]["rows"] if r["unit_no"] == "T-RP-U1")["wo_text"] == "4/8"


def test_permissions_and_jumps(admin, db, make_plant, make_user, login_as):  # 8.1·8.3, 5.14 Jump
    ids = _data(db, make_plant)
    tp2 = make_plant("TP2")
    v = make_user("tviewu", ["VIEWER"])
    grant_plants(db, v.worker_seq, r=[ids.plant])
    c = login_as("tviewu")
    ok = {"cond": {"plant_seq": ids.plant, "base_date": str(TODAY), "pjt_no": "T-RP-PJT"}}
    assert c.post(f"{P}/query", json=ok).status_code == 200
    assert c.post(f"{P}/query", json={"cond": {**ok["cond"], "plant_seq": tp2}}).status_code == 403
    make_user("tworkeru", ["WORKER"])
    assert login_as("tworkeru").post(f"{P}/query", json=ok).status_code == 403
    unit = next(r for r in _q(admin, ids.plant)["sheets"]["units"]["rows"] if r["unit_no"] == "T-RP-U1")
    j = admin.post(f"{P}/jump/to_progress", json={"rows": [unit]}).json()
    assert j["program_id"] == "02-05" and j["cond"]["group_by"] == "호기" and j["cond"]["plant_seq"] == ids.plant
    j = admin.post(f"{P}/jump/to_book", json={"rows": [unit]}).json()
    assert j["program_id"] == "06-08" and j["cond"]["unit_no"] == "T-RP-U1"
    j = admin.post(f"{P}/jump/to_back", json={"rows": [unit]}).json()
    assert j["program_id"] == "06-02" and j["cond"]["target_kind"] == "호기" and j["cond"]["target_key"] == "T-RP-U1"
    j = admin.post(f"{P}/jump/to_joints", json={"rows": [unit]}).json()
    assert j["program_id"] == "04-11" and j["cond"]["pjt_no"] == "T-RP-PJT"
    assert admin.post(f"{P}/jump/to_book", json={"rows": []}).status_code == 422
