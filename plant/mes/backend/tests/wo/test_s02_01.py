"""02-01 작업지시접수 화면(02 5.1절, 8.1·8.3절)."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from plant_common import clock

from mes.modules.md.models import MdPlant
from mes.modules.md.seed.s310_accounts import DEMO_PASSWORD

from .helpers import erp_body, recv, send_wo, set_dispatched, wo_by_no

P = "/api/v1/mes/wo/02-01"


def _p1(db) -> int:
    with db() as s:
        return s.scalars(select(MdPlant.plant_seq).where(MdPlant.biz_unit_cd == "P1")).one()


def _setup(erp_call, db):
    today = clock.today()
    recv(erp_call, "T00000001", work_date=(today + timedelta(days=2)).isoformat())  # 작업예정일 − 3일 ≤ 오늘 → 미배분 경고
    recv(erp_call, "T00000002", proc_cd="P70", step_no=20, is_last_proc=True, wc_cd="WC170",
         work_date=(today + timedelta(days=30)).isoformat())
    recv(erp_call, "T00000003", plan_no="T-PLN-0002")
    send_wo(erp_call, erp_body("T00000004", item_no="TW-NOPE"))  # 보류
    send_wo(erp_call, erp_body("T00000005", step_no=None))  # 거부 422
    with db() as s:
        set_dispatched(s, wo_by_no(s, "T00000003"))


def test_def_and_buttons(admin):  # 02 5.1 버튼: 조회·엑셀, Jump 셋
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "작업지시접수" and d["kind"] == "처리"
    assert {j["id"] for j in d["jumps"]} >= {"to_dispatch", "to_query", "to_queue"}
    assert [c["name"] for c in d["cond"]][0] == "plant_seq"
    assert {t["id"] for t in d["tabs"]} == {"wait", "recv", "plan"}


def test_query_tabs(admin, erp_call, db):  # 02 5.1 규칙 ②③: 접수 대기는 상태 접수, 미배분 경고, 수신 기록, 생산계획 건수
    _setup(erp_call, db)
    r = admin.post(f"{P}/query", json={"cond": {"plant_seq": _p1(db)}})
    assert r.status_code == 200, r.text
    sh = r.json()["sheets"]
    wait = {x["erp_wo_no"]: x for x in sh["wait"]["rows"] if x["erp_wo_no"].startswith("T0000000")}
    assert set(wait) == {"T00000001", "T00000002"}  # 배분한 0003은 빠진다
    assert wait["T00000001"]["not_dispatched"] == "미배분" and wait["T00000002"]["not_dispatched"] is None
    assert wait["T00000001"]["erp_wc_cd"] == "WC150" and wait["T00000001"]["proc_cd"] == "P50"
    recv_rows = [x for x in sh["recv"]["rows"] if x["erp_wo_no"].startswith("T0000000")]
    by = {x["erp_wo_no"]: x for x in recv_rows}
    assert by["T00000005"]["http_status"] == 422 and by["T00000005"]["err_code"] == "invalid_body"
    assert by["T00000004"]["result_nm"] == "보류"
    plan = {x["erp_plan_no"]: x for x in sh["plan"]["rows"]}
    assert plan["T-PLN-0001"]["wo_counts"] == "접수 2" and plan["T-PLN-0002"]["wo_counts"] == "배분 1"
    assert sh["badge"]["rows"][0]["held_master"] >= 1
    r2 = admin.post(f"{P}/query", json={"cond": {"plant_seq": _p1(db), "only_open": True}})
    assert "T-PLN-0002" not in {x["erp_plan_no"] for x in r2.json()["sheets"]["plan"]["rows"]}


def test_jumps(admin, erp_call, db):  # 02 5.1 규칙 ⑤: [작업지시배분]은 고른 접수 행을 02-02에 넣어 연다
    _setup(erp_call, db)
    with db() as s:
        a, b = wo_by_no(s, "T00000001"), wo_by_no(s, "T00000002")
    rows = [{"wo_seq": a.wo_seq, "plant_seq": a.plant_seq, "sel": True}, {"wo_seq": b.wo_seq, "plant_seq": b.plant_seq, "sel": True}]
    r = admin.post(f"{P}/jump/to_dispatch", json={"rows": rows}).json()
    assert r["program_id"] == "02-02" and r["cond"]["wo_seqs"] == f"{a.wo_seq},{b.wo_seq}" and r["cond"]["status"] == "접수"
    q = admin.post(f"{P}/jump/to_queue", json={"rows": [{}]}).json()
    assert q["program_id"] == "01-32" and q["cond"]["state"]


def test_data_scope_and_grade(erp_call, db, login_as, make_plant):  # 02 8.3: 읽기 공장만, 등급 상한 넘는 행은 안 보임
    _setup(erp_call, db)
    recv(erp_call, "T00000006", sec_grade=4, plan_no="T-PLN-0006")  # 통제기술
    c = login_as("170031", DEMO_PASSWORD)  # 오세훈: 대외비까지
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": _p1(db)}})
    assert r.status_code == 200, r.text
    nos = {x["erp_wo_no"] for x in r.json()["sheets"]["wait"]["rows"]}
    assert "T00000001" in nos and "T00000006" not in nos
    other = make_plant("TP9")  # 모든 그룹은 P1만 읽는다(01 8.3 seed)
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": other}}).status_code == 403
