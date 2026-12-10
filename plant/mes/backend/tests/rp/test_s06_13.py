"""06-13 품질검사현황 (06 5.13절, 7.17절, 8.1·8.3절). 시험 공장 TP1, 오늘 = 2027-01-19, 어제 = 2027-01-18."""

from __future__ import annotations

from datetime import date, datetime

from mes.modules.rp.calc_services import rp_build

from ..md.helpers import grant_plants
from ..pp.helpers import set_env
from .helpers import PAST, TODAY, joints, ncr, nde, plan, req, setup, wo

P = "/api/v1/mes/rp/06-13"


def _q(c, plant, **cond):
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": plant, "base_date": str(TODAY), **cond}})
    assert r.status_code == 200, r.text
    return r.json()


def _data(db, make_plant):
    ids = setup(db, make_plant)
    with db() as s:
        p = plan(s, ids.plant)
        a = wo(s, p, "TRPB00001", "진행")
        b = wo(s, p, "TRPB00002", "배분", step=20)
        q = plan(s, ids.plant, "T-RP-PLAN-2", unit="T-RP-U2")
        c = wo(s, q, "TRPB00003", "진행")
        js = joints(s, a, ["합격", "불합격", "합격"])
        nde(s, js[0], "합격")
        nde(s, js[1], "불합격")
        nde(s, js[2], "불합격")  # 첫 판정 불합격 → 보수 뒤 합격
        ncr(s, p, a, "NCR-T-RPB-1", status="발행")
        ncr(s, q, c, "NCR-T-RPB-2", status="처리중", step="보수중")
        req(s, p, a, "QR-T-RPB-1", "요청")
        req(s, p, b, "QR-T-RPB-2", "접수", notice_due=datetime(2027, 1, 19, 9, 0))
        req(s, q, c, "QR-T-RPB-3", "검사중")
    return ids


def test_def(admin):  # 06 5.13: 조회조건·머리·탭 다섯·Jump 여섯
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "품질검사현황" and d["kind"] == "조회"
    assert [f["label"] for f in d["cond"]] == ["공장", "기준일", "합격률 기간(부터)", "합격률 기간(까지)", "프로젝트", "호기", "검사 워크센터"]
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")][:6] == [
        "기준일", "계산 방식", "검사 요청 대기", "통지 기한 지남", "H 대기 작업지시", "미결 부적합"]
    assert [t["label"] for t in d["tabs"]] == ["검사 대기", "H 대기", "미결 부적합", "이음 합격률", "계측기"]
    sh = {s["id"]: s for s in d["sheets"]}
    assert [f["label"] for f in sh["wait"]["columns"] if not f.get("hidden")] == [
        "요청번호", "요청일시", "작업지시번호", "활동", "대상 이음 수", "희망일시", "상태", "외부 통지(주체·기한·결과)", "경과 시간"]
    assert [f["label"] for f in sh["ncr"]["columns"] if not f.get("hidden")][-4:] == ["결함 작업지시", "경과일", "호기", "데이터북 막음"]
    assert [j["label"] for j in d["jumps"]] == ["검사요청현황", "부적합조회", "ITP관리", "이음현황조회", "계측기교정현황", "데이터북현황"]


def test_live_header_and_tabs(admin, db, make_plant, hold_for):  # 06 7.17 오늘은 열 때 계산
    ids = _data(db, make_plant)
    hold_for({"TRPB00002"})
    res = _q(admin, ids.plant)
    h = res["head"]
    assert h["calc_mode"] == "10:00 조회 때 계산"
    assert (h["req_waiting"], h["notice_overdue"], h["hold_wait_wo"], h["ncr_open"], h["ncr_issued"], h["ncr_in_process"]) == (3, 1, 1, 2, 1, 1)
    assert (h["joints_judged"], h["pass_rate"]) == (3, "33.3")  # rp.pass_basis 첫판정: 합격 1, 불합격 2
    assert [r["req_no"] for r in res["sheets"]["wait"]["rows"]] == ["QR-T-RPB-1", "QR-T-RPB-2", "QR-T-RPB-3"]
    assert res["sheets"]["wait"]["rows"][1]["notice_text"].startswith("공인검사원 · 기한 01-19 09:00")
    assert [r["erp_wo_no"] for r in res["sheets"]["hold"]["rows"]] == ["TRPB00002"]
    assert res["sheets"]["hold"]["rows"][0]["point_text"].startswith("용접부 육안")
    assert [r["ncr_no"] for r in res["sheets"]["ncr"]["rows"]] == ["NCR-T-RPB-1", "NCR-T-RPB-2"]
    assert res["sheets"]["ncr"]["rows"][0]["days"] == 8
    rate = res["sheets"]["rate"]["rows"]
    assert len(rate) == 1 and (rate[0]["unit_no"], rate[0]["method"], rate[0]["judged"], rate[0]["pass_cnt"], rate[0]["fail_cnt"]) == ("T-RP-U1", "RT", 3, 1, 2)


def test_pass_basis_setting_changes_rate(admin, db, make_plant):  # 7.17 rp.pass_basis `최종`: 보수 뒤 합격한 이음은 합격
    ids = _data(db, make_plant)
    set_env(db, "rp.pass_basis", "최종")
    h = _q(admin, ids.plant)["head"]
    assert h["pass_rate"] == "66.7"


def test_pass_period_condition(admin, db, make_plant):  # 5.13 합격률 기간: 기준일 − 30일 ~ 기준일이 기본, 바꾸면 그 기간에 판정된 것만
    ids = _data(db, make_plant)
    assert _q(admin, ids.plant, pass_from="2027-01-20", pass_to="2027-01-25")["head"]["joints_judged"] == 0
    assert _q(admin, ids.plant, pass_from="2027-01-19", pass_to="2027-01-19")["head"]["joints_judged"] == 3


def test_filters_apply_to_tabs(admin, db, make_plant):  # 5.13 프로젝트·호기·검사 워크센터: 탭에 건다(머리는 공장 합계)
    ids = _data(db, make_plant)
    res = _q(admin, ids.plant, unit_no="T-RP-U2")
    assert [r["req_no"] for r in res["sheets"]["wait"]["rows"]] == ["QR-T-RPB-3"]
    assert [r["ncr_no"] for r in res["sheets"]["ncr"]["rows"]] == ["NCR-T-RPB-2"] and res["sheets"]["rate"]["rows"] == []
    assert res["head"]["req_waiting"] == 3
    res = _q(admin, ids.plant, wc_seq=ids.wc)  # 검사 워크센터 = 요청 작업지시의 배분 워크센터
    assert len(res["sheets"]["wait"]["rows"]) == 3
    assert _q(admin, ids.plant, pjt_no="없는프로젝트")["sheets"]["wait"]["rows"] == []


def test_past_day_header_reads_rp_qi_day(admin, db, make_plant):  # 06 7.17 지난 날 머리는 rp_qi_day(규칙 ③)
    ids = _data(db, make_plant)
    res = _q(admin, ids.plant, base_date=str(PAST))
    assert res["head"]["calc_mode"].startswith("집계 없음") and res["head"]["req_waiting"] is None
    with db() as s:
        rp_build(PAST, plant_seq=ids.plant, session=s)
    res = _q(admin, ids.plant, base_date=str(PAST))
    assert res["head"]["calc_mode"] == "RP.DAILY 집계 2027-01-19 10:00"
    # 어제(01-18) 끝 기준: 요청은 오늘 아침 이후라 아직 없고, 이음 판정(오늘 10:00)도 아직 없다. 부적합 발행(01-11)은 있다
    assert (res["head"]["req_waiting"], res["head"]["ncr_issued"], res["head"]["ncr_in_process"], res["head"]["joints_judged"]) == (0, 1, 1, 0)


def test_permissions_and_jumps(admin, db, make_plant, make_user, login_as):  # 8.1·8.3
    ids = _data(db, make_plant)
    tp2 = make_plant("TP2")
    v = make_user("tviewq", ["VIEWER"])
    grant_plants(db, v.worker_seq, r=[ids.plant])
    c = login_as("tviewq")
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": ids.plant, "base_date": str(TODAY)}}).status_code == 200
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": tp2, "base_date": str(TODAY)}}).status_code == 403
    make_user("tworkerq", ["WORKER"])
    assert login_as("tworkerq").post(f"{P}/query", json={"cond": {"plant_seq": ids.plant}}).status_code == 403
    head = _q(admin, ids.plant, pjt_no="T-RP-PJT", unit_no="T-RP-U1")["head"]
    for jid, pid in (("to_req", "05-04"), ("to_ncr", "05-11"), ("to_itp", "05-02"), ("to_joints", "04-11"), ("to_gauge", "05-15"), ("to_book", "06-09")):
        j = admin.post(f"{P}/jump/{jid}", json={"rows": [head]}).json()
        assert j["program_id"] == pid and j["cond"]["plant_seq"] == ids.plant
    assert admin.post(f"{P}/jump/to_ncr", json={"rows": [head]}).json()["cond"]["unit_no"] == "T-RP-U1"
