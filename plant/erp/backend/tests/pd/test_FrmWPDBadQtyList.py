"""작업실적불량수량조회 (ERP 04 5.4.7절, 7.8절)."""

from decimal import Decimal

import pytest

from plant_common.codes import code

from erp.modules.pd.models import PdWorkorder
from erp.modules.qc.models import QcDefectType, QcNcr

from .plankit import (  # noqa: F401
    BAD_LIST, RESULT_PATH, make_plan, make_producible_item, make_workorders, mes_in, ok, result_body, result_of, sys_ctx,
)


def labels(cols):
    return [c["label"] for c in cols if not c.get("hidden")]


@pytest.fixture()
def env(admin, db, mes_in):
    item = make_producible_item(db, "TBQ-001")
    wos = make_workorders(admin, db, make_plan(admin, db, item, "10"))
    return {"item": item, "wo": wos[0], "wos": wos}


def recv(mes_in, wo, no, good, bad, seq=1, **kw):
    r = mes_in(RESULT_PATH, result_body(wo["wo_no"], no, seq, good=good, bad=bad, **kw))
    assert r.status_code == 200, r.text


def query(c, **cond):
    return ok(c.post(f"{BAD_LIST}/query", json={"cond": cond}))["sheets"]["list"]["rows"]


def add_rework(db, wo, qty, *, ncr_seq=None, wo_no="TRW0001", src_result_seq=None):
    with sys_ctx(), db() as s:
        base = s.get(PdWorkorder, wo["wo_seq"])
        s.add(PdWorkorder(wo_no=wo_no, plan_seq=base.plan_seq, step_no=10, proc_seq=base.proc_seq, work_kind=code("6011", "재작업", session=s),
                          item_seq=base.item_seq, wo_qty=Decimal(qty), status=code("6012", "작성", session=s), orig_wo_seq=base.wo_seq,
                          ncr_seq=ncr_seq, src_result_seq=src_result_seq, biz_unit_seq=base.biz_unit_seq, good_qty_sum=Decimal(0), wo_date=base.wo_date))


def test_definition_matches_design(admin):  # 5.4.7 버튼·조회조건·시트 열
    d = admin.get(f"{BAD_LIST}/def").json()["def"]
    assert d["buttons"] == ["query"] and [(j["label"], j["target"]) for j in d["jumps"]] == [("재작업지시", "FrmWPDRework")]
    assert [c["label"] for c in d["cond"]] == ["작업일(부터)", "작업일(까지)", "워크센터", "공정", "프로젝트", "호기", "불량유형", "재작업지시 미생성만"]
    assert labels(d["sheets"][0]["columns"]) == [
        "작업일", "실적번호", "작업지시번호", "공정", "제품명", "불량수량", "불량유형", "재작업지시수량", "잔량", "관련 부적합번호", "프로젝트번호", "호기품명"]


def test_only_results_with_bad_qty_are_listed(admin, db, env, mes_in):  # 5.4.7 시트, 7.8 불량으로 끝낸 실적도 나온다
    wo = env["wo"]
    recv(mes_in, wo, "WR202701050401", "9", "1")
    recv(mes_in, wo, "WR202701050402", "5", "0")
    recv(mes_in, wo, "WR202701050403", "0", "1", proc_done=True)  # 불량 1로 공정을 끝낸 실적(7.8)
    rows = query(admin, wc_seq=wo["wc_seq"], proc_seq=wo["proc_seq"])
    assert [r["result_no"] for r in rows] == ["WR202701050401", "WR202701050403"]
    assert rows[0]["bad_qty"] == "1" and rows[0]["rest_qty"] == "1" and rows[0]["rework_qty"] == "0" and rows[0]["item_nm"] and rows[0]["proc_cd"] == "P50"


def test_defect_type_and_period_conditions(admin, db, env, mes_in):  # 5.4.7 조회조건
    with sys_ctx(), db() as s:
        dt = QcDefectType(defect_type_cd="TDF01", defect_type_name="시험 불량", use_yn=True)
        s.add(dt)
        s.flush()
        dt_seq = dt.defect_type_seq
    wo = env["wo"]
    recv(mes_in, wo, "WR202701050404", "9", "1", defect_type_cd="TDF01", work_date="2027-01-05")
    recv(mes_in, wo, "WR202701080404", "9", "1", work_date="2027-01-08")
    assert [r["result_no"] for r in query(admin, defect_type_seq=dt_seq)] == ["WR202701050404"]
    assert [r["defect_type_nm"] for r in query(admin, defect_type_seq=dt_seq)] == ["시험 불량"]
    assert [r["result_no"] for r in query(admin, work_date_from="2027-01-06", work_date_to="2027-01-09")] == ["WR202701080404"]


def test_rework_qty_and_rest_allocated_by_work_date(admin, db, env, mes_in):  # 5.4.7 재작업지시수량·잔량 (계산식은 머리말)
    wo = env["wo"]
    recv(mes_in, wo, "WR202701050405", "8", "2", work_date="2027-01-05")
    recv(mes_in, wo, "WR202701060405", "9", "1", work_date="2027-01-06")
    first = result_of(db, "WR202701050405")["result_seq"]
    add_rework(db, wo, "2", src_result_seq=first)  # 재작업 한 번의 첫 공정 작업지시에만 원 불량 실적이 적힌다
    add_rework(db, wo, "2", wo_no="TRW0002")  # 두 번째 공정 작업지시: 수량이 같은 한 번의 재작업이라 세지 않는다
    rows = query(admin, wc_seq=wo["wc_seq"])
    by = {r["result_no"]: r for r in rows}
    assert by["WR202701050405"]["rework_qty"] == "2" and by["WR202701050405"]["rest_qty"] == "0"
    assert by["WR202701060405"]["rework_qty"] == "0" and by["WR202701060405"]["rest_qty"] == "1"
    only = query(admin, no_rework_only=True, wc_seq=wo["wc_seq"])
    assert [r["result_no"] for r in only] == ["WR202701060405"]


def test_related_ncr_numbers(admin, db, env, mes_in):  # 5.4.7 관련 부적합번호
    wo = env["wo"]
    recv(mes_in, wo, "WR202701050406", "9", "1")
    with sys_ctx(), db() as s:
        for n in ("TNCR-2", "TNCR-1"):
            s.add(QcNcr(ncr_no=n, wo_seq=wo["wo_seq"], status=code("6036", "발행", session=s)))
    assert query(admin, wc_seq=wo["wc_seq"])[0]["ncr_nos"] == "TNCR-1, TNCR-2"


def test_jump_rework_gives_original_workorder_and_rest(admin, db, env, mes_in):  # 5.4.8 여는 곳, 재작업지시 Jump의 init
    wo = env["wo"]
    recv(mes_in, wo, "WR202701050407", "8", "2")
    row = query(admin, wc_seq=wo["wc_seq"])[0]
    j = ok(admin.post(f"{BAD_LIST}/jump/to_rework", json={"rows": [row]}))
    assert j["program_id"] == "FrmWPDRework"
    h = j["init"]["head"]
    assert h["orig_wo_seq"] == wo["wo_seq"] and h["orig_wo_no"] == wo["wo_no"] and h["src_result_seq"] == row["result_seq"]
    assert h["rest_qty"] == "2" and h["bad_qty"] == "2" and h["item_seq"] == env["item"]
    # 잔량이 없으면 막고, 작업지시가 다른 행을 함께 고르면 막는다
    add_rework(db, wo, "2", src_result_seq=row["result_seq"])
    row2 = query(admin, wc_seq=wo["wc_seq"])[0]
    assert row2["rest_qty"] == "0"
    assert admin.post(f"{BAD_LIST}/jump/to_rework", json={"rows": [row2]}).status_code == 409
    assert admin.post(f"{BAD_LIST}/jump/to_rework", json={"rows": [row, {**row, "wo_seq": 999}]}).status_code == 409
    assert admin.post(f"{BAD_LIST}/jump/to_rework", json={"rows": []}).status_code == 409
