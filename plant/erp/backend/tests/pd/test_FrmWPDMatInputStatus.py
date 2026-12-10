"""실자재투입현황 (ERP 04 5.4.6절, 7.5절 "투입 수신") + IF-MES-06 수신."""

from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.integration.outbox import dispatch_due

from erp.modules.da.models import DaItem
from erp.modules.ifm.models import IfOutbox
from erp.modules.lg import services as lg
from tests.lg import ledgerhelp as lgh
from tests.pj.projectkit import make_confirmed_project

from .plankit import (
    INPUT_PATH, MAT_STATUS, RESULT_PATH, add_wbs, input_body, inputs_of, make_plan, make_producible_item, make_workorders, mes_in, ok,
    result_body, result_of, sys_ctx,
)  # noqa: F401
from .test_FrmWPDWorkResult import make_out_row  # noqa: F401


def labels(cols):
    return [c["label"] for c in cols if not c.get("hidden")]


@pytest.fixture()
def env(admin, db, mes_in):
    pjt = make_confirmed_project(admin, db, units=1)
    item = make_producible_item(db, "TMI-001")
    wbs = add_wbs(db, pjt.pjt_seq)
    plan = make_plan(admin, db, item, "10", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0], wbs_key=wbs)
    wos = make_workorders(admin, db, plan)
    with sys_ctx(), db() as s:
        mat = lgh.new_item(s, "TMI-MAT", lot=True, stocked=True, valued=True)
        lot = lg.register_lot(s, item_seq=mat.item_seq, lot_no="TMI-L1", src_kind="PUDELV", src_seq=1, src_serl=1, heat_no="HEAT-9",
                              mill_cert_no="CERT-9")
        ids = {"mat": mat.item_seq, "mat_no": mat.item_no, "lot": lot}
    r = mes_in(RESULT_PATH, result_body(wos[0]["wo_no"], "WR202701050301", 1, good="5", proc_done=False))
    assert r.status_code == 200
    return {"pjt": pjt, "wos": wos, **ids}


def feed(mes_in, env, qty="3", seq=1, lot="TMI-L1", no="WR202701050301", **kw):
    return mes_in(INPUT_PATH, input_body(no, env["wos"][0]["wo_no"], env["mat_no"], qty, seq, lot_no=lot, **kw))


def query(c, **cond):
    return ok(c.post(f"{MAT_STATUS}/query", json={"cond": cond}))["sheets"]["list"]["rows"]


def test_definition_matches_design(admin):  # 5.4.6 조회조건·시트 열
    d = admin.get(f"{MAT_STATUS}/def").json()["def"]
    assert [c["label"] for c in d["cond"]] == ["프로젝트", "호기", "작업지시번호", "자재명", "용해번호"]
    assert d["cond"][0]["required"] is True
    assert labels(d["sheets"][0]["columns"]) == [
        "프로젝트번호", "호기품명", "작업지시번호", "공정", "제품명", "자재명", "자재번호", "규격", "LotNo", "용해번호", "자재성적서번호", "투입수량", "투입일",
        "원천", "출고없음"]  # 마지막 열은 7.5절 "출고 없는 투입" 표시를 위해 더했다


def test_input_without_issue_is_saved_with_warning(admin, db, env, mes_in):  # 7.5 투입 수신: 출고 없는 투입은 저장하고 경고
    body = feed(mes_in, env, "3", ref_text="MI202612180003-01, -02", heat_no="HEAT-9").json()
    assert body["processed"] == 1 and "출고 없는 투입" in body["warnings"][0]
    res = result_of(db, "WR202701050301")
    m = inputs_of(db, res["result_seq"])[0]
    assert m["input_qty"] == Decimal(3) and m["lot_seq"] == env["lot"] and m["ledger_yn"] is False and m["out_kind"] is None
    assert m["mes_ref_text"] == "MI202612180003-01, -02" and m["source"] == code_of(db, "6013", "MES") and m["mes_seq_no"] == 1
    rows = query(admin, pjt_seq=env["pjt"].pjt_seq)
    assert len(rows) == 1 and rows[0]["no_out"] is True and rows[0]["heat_no"] == "HEAT-9" and rows[0]["mill_cert_no"] == "CERT-9"


def code_of(db, major, name):
    with db() as s:
        return code(major, name, session=s)


def test_input_is_linked_to_project_issue_row(admin, db, env, mes_in):  # 7.5 투입 수신: 같은 자재·Lot의 프로젝트자재출고 행을 out_seq로 잇는다
    out = make_out_row(db, env["pjt"], env["mat"], "5", wo_seq=env["wos"][0]["wo_seq"], lot_seq=env["lot"])
    body = feed(mes_in, env, "3").json()
    assert body["warnings"] == []
    m = inputs_of(db, result_of(db, "WR202701050301")["result_seq"])[0]
    assert (m["out_kind"], m["out_seq"], m["out_serl"]) == ("PJOUT", out[0], out[1]) and m["ledger_yn"] is False  # 수불은 만들지 않는다
    assert query(admin, pjt_seq=env["pjt"].pjt_seq)[0]["no_out"] is False
    with db() as s:
        from erp.modules.lg.models import LgStockLedger

        assert s.scalars(select(LgStockLedger).where(LgStockLedger.src_kind == "PDMAT")).first() is None


def test_issue_without_work_order_matches_same_project_and_unit(admin, db, env, mes_in):  # 7.5: 출고 행에 작업지시번호가 없으면 같은 프로젝트·호기
    make_out_row(db, env["pjt"], env["mat"], "5", wo_seq=None, lot_seq=env["lot"])
    assert feed(mes_in, env, "3").json()["warnings"] == []


def test_overwrite_seq_and_zero_deletes(admin, db, env, mes_in):  # 7.5 투입 수신: 덮어쓰기·작은 순번 무시·투입수량 0은 지움
    feed(mes_in, env, "3", seq=2)
    res_seq = result_of(db, "WR202701050301")["result_seq"]
    assert feed(mes_in, env, "9", seq=1).json()["skipped"] == 1
    assert inputs_of(db, res_seq)[0]["input_qty"] == Decimal(3)
    feed(mes_in, env, "7", seq=3)
    rows = inputs_of(db, res_seq)
    assert len(rows) == 1 and rows[0]["input_qty"] == Decimal(7)
    assert feed(mes_in, env, "0", seq=4).json()["processed"] == 1
    assert inputs_of(db, res_seq) == []
    assert feed(mes_in, env, "2", seq=5).json()["processed"] == 1 and len(inputs_of(db, res_seq)) == 1


def test_key_is_result_item_lot(admin, db, env, mes_in):  # 7.5: 실적번호 + 자재 + Lot이 키
    with sys_ctx(), db() as s:
        lg.register_lot(s, item_seq=env["mat"], lot_no="TMI-L2", src_kind="PUDELV", src_seq=1, src_serl=2, heat_no="HEAT-10")
    feed(mes_in, env, "3", lot="TMI-L1")
    feed(mes_in, env, "4", lot="TMI-L2")
    rows = inputs_of(db, result_of(db, "WR202701050301")["result_seq"])
    assert sorted(r["input_qty"] for r in rows) == [Decimal(3), Decimal(4)]
    assert len(query(admin, pjt_seq=env["pjt"].pjt_seq)) == 2
    assert [r["lot_no"] for r in query(admin, pjt_seq=env["pjt"].pjt_seq, heat_no="HEAT-10")] == ["TMI-L2"]
    assert len(query(admin, pjt_seq=env["pjt"].pjt_seq, mat_name="TMI-MAT 시험")) == 2


def test_unknown_lot_item_and_wrong_body(admin, db, env, mes_in):  # 7.5 Lot·자재를 못 찾을 때 / 본문 검사
    r = feed(mes_in, env, "3", lot="NOLOT")
    assert r.status_code == 422 and r.json()["code"] == "lot_not_found"
    r = mes_in(INPUT_PATH, input_body("WR202701050301", env["wos"][0]["wo_no"], "NOITEM", "3"))
    assert r.status_code == 404 and r.json()["code"] == "item_not_found"
    r = mes_in(INPUT_PATH, {"result_no": "WR202701050301", "item_no": env["mat_no"], "seq_no": 1, "input_qty": "-1"})
    assert r.status_code == 422 and r.json()["code"] == "invalid_body"
    r = feed(mes_in, env, "3", wo_no="x") if False else mes_in(INPUT_PATH, {**input_body("WR202701050301", "OTHER", env["mat_no"], "3"), "lot_no": "TMI-L1"})
    assert r.status_code == 422 and r.json()["code"] == "key_changed"


def test_input_before_result_is_held_until_result(admin, db, env, mes_in):  # 7.5: 실적보다 먼저 오면 보류
    r = feed(mes_in, env, "3", no="WR202701050302").json()
    assert r["held"] == 1
    mes_in(RESULT_PATH, result_body(env["wos"][0]["wo_no"], "WR202701050302", 1, good="1", proc_done=False))
    with sys_ctx():
        dispatch_due()
    assert len(inputs_of(db, result_of(db, "WR202701050302")["result_seq"])) == 1


def test_input_of_closed_month_is_held(admin, db, env, mes_in):  # 7.5 마감월 실적
    from .test_FrmWPDWorkResult import close_production, open_production

    close_production(db)
    assert feed(mes_in, env, "3").json()["held"] == 1
    assert inputs_of(db, result_of(db, "WR202701050301")["result_seq"]) == []
    open_production(db)


def test_canceled_result_inputs_are_removed(admin, db, env, mes_in):  # 7.5 수신 키(취소): 투입도 되돌린다
    feed(mes_in, env, "3")
    mes_in(RESULT_PATH, result_body(env["wos"][0]["wo_no"], "WR202701050301", 2, good="5", is_canceled=True))
    assert inputs_of(db, result_of(db, "WR202701050301")["result_seq"]) == []
    assert feed(mes_in, env, "3", seq=9).json()["skipped"] == 1
    assert query(admin, pjt_seq=env["pjt"].pjt_seq) == []


def test_project_is_required_and_authority_checked(admin, db, env, mes_in, make_user, login_as):  # 5.4.6 프로젝트* / 7.1 프로젝트 권한
    feed(mes_in, env, "3")
    assert admin.post(f"{MAT_STATUS}/query", json={"cond": {}}).status_code == 422
    make_user("viewer3", ["생산"])
    assert login_as("viewer3").post(f"{MAT_STATUS}/query", json={"cond": {"pjt_seq": env["pjt"].pjt_seq}}).status_code == 403
    rows = query(admin, pjt_seq=env["pjt"].pjt_seq, unit_seq=env["pjt"].unit_seqs[0], wo_no=env["wos"][0]["wo_no"])
    assert rows[0]["wo_no"] == env["wos"][0]["wo_no"] and rows[0]["proc_cd"] == "P50" and rows[0]["work_date"] == "2027-01-05"
    assert rows[0]["pjt_cd"] == env["pjt"].pjt_no and rows[0]["mat_no"] == env["mat_no"] and rows[0]["source_nm"] == "MES"


def test_zero_delete_keeps_seq_memory(admin, db, env, mes_in):  # 6절 순서: 투입수량 0으로 지운 뒤 더 작은 순번의 옛 통지가 와도 되살아나지 않는다
    assert feed(mes_in, env, "3", seq=1).json()["processed"] == 1
    assert feed(mes_in, env, "0", seq=5).json()["processed"] == 1
    res_seq = result_of(db, "WR202701050301")["result_seq"]
    assert inputs_of(db, res_seq) == []
    late = feed(mes_in, env, "3", seq=3).json()
    assert late["skipped"] == 1 and inputs_of(db, res_seq) == []
    assert feed(mes_in, env, "3", seq=5).json()["skipped"] == 1
    assert feed(mes_in, env, "4", seq=6).json()["processed"] == 1 and len(inputs_of(db, res_seq)) == 1
