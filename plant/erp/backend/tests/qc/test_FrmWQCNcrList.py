"""부적합조회 (ERP 04 5.5.5절, 7.11절): 조회, 재작업지시·기타출고 Jump."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.lg import services as lg
from erp.modules.lg.models import LgEtcInout
from erp.modules.qc.models import QcNcr
from tests.lg.ledgerhelp import new_item

from .qckit import add_ncr, proj_wos, sysc

P = "/api/v1/qc/FrmWQCNcrList"


@pytest.fixture()
def env(admin, db):
    return proj_wos(admin, db, "TN1")


def q(c, **cond):
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["list"]["rows"]


def upd(db, n, **kw):
    with sysc(), db() as s:
        x = s.get(QcNcr, n)
        for k, v in kw.items():
            setattr(x, k, code(*v, session=s) if isinstance(v, tuple) else v)


def test_definition(admin):  # 5.5.5
    d = admin.get(f"{P}/def").json()["def"]
    assert [c["label"] for c in d["cond"]] == ["발행일(부터)", "발행일(까지)", "프로젝트", "호기", "공정", "처리유형", "상태", "미결만"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "부적합번호", "발행일", "프로젝트번호", "호기품명", "WBS", "작업지시번호", "공정", "대상", "LotNo", "용해번호", "대상수량", "부적합 내용", "불량유형",
        "불량원인", "처리유형", "보수차수", "상태", "재작업지시번호", "폐기 기타출고번호", "종결일"]
    assert [(j["label"], j["target"]) for j in d["jumps"]] == [("재작업지시", "FrmWPDRework"), ("기타출고입력", "FrmWLGEtcOut"),
                                                                 ("프로젝트공정검사결과조회", "FrmWQCProcInspList")]


def test_query_columns_and_filters(admin, env, db):
    a = add_ncr(db, env, "NCR-N-001", proc_cd="P50", status="처리중", target_desc="원주 용접부", content="기공", qty=Decimal(2),
                disp_kind=None)
    upd(db, a, disp_kind=("6035", "보수"), rework_wo_seq=env["wo"]["P70"]["wo_seq"])
    b = add_ncr(db, env, "NCR-N-002", proc_cd="P70", status="종결")
    rows = {r["ncr_no"]: r for r in q(admin, pjt_seq=env["pjt"].pjt_seq)}
    r = rows["NCR-N-001"]
    assert (r["status_nm"], r["disp_kind_nm"], r["target_desc"], r["content"], r["proc_nm"], r["wo_no"]) == ("처리중", "보수", "원주 용접부", "기공", "용접", env["wo"]["P50"]["wo_no"])
    assert r["rework_wo_no"] == env["wo"]["P70"]["wo_no"] and r["pjt_cd"] == env["pjt"].pjt_no and r["unit_nm"]
    assert {x["ncr_no"] for x in q(admin, pjt_seq=env["pjt"].pjt_seq, open_only=True)} == {"NCR-N-001"}
    assert {x["ncr_no"] for x in q(admin, pjt_seq=env["pjt"].pjt_seq, status=code("6036", "종결"))} == {"NCR-N-002"}
    assert {x["ncr_no"] for x in q(admin, pjt_seq=env["pjt"].pjt_seq, proc_seq=env["proc"]["P70"])} == {"NCR-N-002"}
    assert {x["ncr_no"] for x in q(admin, pjt_seq=env["pjt"].pjt_seq, disp_kind=code("6035", "보수"))} == {"NCR-N-001"}
    assert q(admin, pjt_seq=env["pjt"].pjt_seq, issue_date_from="2999-01-01") == []


def test_project_permission_hides_ncr(admin, env, db, make_user, login_as):  # 7.1
    add_ncr(db, env, "NCR-N-010")
    make_user("qc_ncr1", ["품질"])
    assert q(login_as("qc_ncr1"), pjt_seq=env["pjt"].pjt_seq) == []


def test_scrap_etc_no_shown(admin, env, db):  # 폐기 기타출고번호가 돌아와 보인다
    n = add_ncr(db, env, "NCR-N-020")
    with sysc(), db() as s:
        e = LgEtcInout(etc_no="TN-ETC-1", io_date=date(2027, 1, 7), io_dir=-1, etc_kind=code("6023", "불량폐기", session=s), biz_unit_seq=1)
        s.add(e)
        s.flush()
        s.get(QcNcr, n).scrap_etc_seq = e.etc_seq
    assert next(r for r in q(admin, pjt_seq=env["pjt"].pjt_seq))["scrap_etc_no"] == "TN-ETC-1"


def jump(c, jid, n):
    return c.post(f"{P}/jump/{jid}", json={"rows": [{"ncr_seq": n}]})


def test_jump_to_rework_init_and_rules(admin, env, db):  # 5.4.8 처리유형 재작업·보수 + 처리중 + 처리유형확정, 원작업지시는 결함을 만든 작업지시
    n = add_ncr(db, env, "NCR-N-030", proc_cd="P50", status="처리중", qty=Decimal(1), target_desc="이음")
    r = jump(admin, "to_rework", n)
    assert r.status_code == 409 and "재작업·보수" in r.json()["message"]  # 처리유형 없음
    upd(db, n, disp_kind=("6035", "재작업"))
    assert "확정" in jump(admin, "to_rework", n).json()["message"]
    upd(db, n, disp_confirmed=True)
    r = jump(admin, "to_rework", n)
    assert r.status_code == 200, r.text
    wo = env["wo"]["P50"]
    h = r.json()["init"]["head"]
    assert h == {"orig_wo_seq": wo["wo_seq"], "orig_wo_no": wo["wo_no"], "ncr_seq": n, "ncr_no": "NCR-N-030", "item_seq": wo["item_seq"],
                 "pjt_seq": env["pjt"].pjt_seq, "unit_seq": wo["unit_seq"], "wbs_key": env["wbs"], "proc_seq": wo["proc_seq"], "disp_kind": "재작업",
                 "ncr_qty": h["ncr_qty"], "target_desc": "이음"} and Decimal(h["ncr_qty"]) == 1
    assert r.json()["init"]["sheets"] == {}
    upd(db, n, status=("6036", "발행"))
    assert "처리중" in jump(admin, "to_rework", n).json()["message"]
    upd(db, n, status=("6036", "처리중"), rework_wo_seq=wo["wo_seq"])
    assert "이미 재작업지시" in jump(admin, "to_rework", n).json()["message"]
    upd(db, n, rework_wo_seq=None, disp_kind=("6035", "특채"))
    assert jump(admin, "to_rework", n).status_code == 409
    assert admin.post(f"{P}/jump/to_rework", json={"rows": []}).status_code == 409


def test_jump_to_etc_out_init_and_rules(admin, env, db):  # 폐기 → 기타출고입력(불량폐기), pd/NEEDS.md 5절 init 모양
    with sysc(), db() as s:
        item = new_item(s, "TN-MAT", lot=True)
        lot = lg.register_lot(s, item_seq=item.item_seq, lot_no="L-N-1", src_kind="PUDELV", src_seq=1, heat_no="H")
        item_seq = item.item_seq
    n = add_ncr(db, env, "NCR-N-040", status="처리중", qty=Decimal(3), lot_seq=lot)
    assert jump(admin, "to_etc_out", n).status_code == 409  # 처리유형이 폐기가 아님
    upd(db, n, disp_kind=("6035", "폐기"))
    assert "확정" in jump(admin, "to_etc_out", n).json()["message"]
    upd(db, n, disp_confirmed=True)
    r = jump(admin, "to_etc_out", n)
    assert r.status_code == 200, r.text
    init = r.json()["init"]
    assert init["head"]["etc_kind"] == code("6023", "불량폐기") and init["head"]["biz_unit_seq"] == 1
    it = init["sheets"]["items"][0]
    assert (it["_state"], it["item_seq"], it["lot_seq"], it["pjt_seq"], it["unit_seq"], it["ncr_seq"], Decimal(it["qty"])) == (
        "A", item_seq, lot, env["pjt"].pjt_seq, env["pjt"].unit_seqs[0], n, 3)
    assert it["ncr_nm"] == "원주" or it["lot_no"] == "L-N-1"
    upd(db, n, scrap_etc_seq=1)
    assert "이미 폐기" in jump(admin, "to_etc_out", n).json()["message"]
    upd(db, n, scrap_etc_seq=None, qty=None)
    assert "대상수량" in jump(admin, "to_etc_out", n).json()["message"]


def test_jump_scrap_without_lot_uses_work_order_item(admin, env, db):
    n = add_ncr(db, env, "NCR-N-050", qty=Decimal(1))
    upd(db, n, disp_kind=("6035", "폐기"), disp_confirmed=True)
    it = jump(admin, "to_etc_out", n).json()["init"]["sheets"]["items"][0]
    assert it["item_seq"] == env["wo"]["P50"]["item_seq"] and it["lot_seq"] is None


def test_jump_to_proc_insp(admin, env, db):
    n = add_ncr(db, env, "NCR-N-060", proc_cd="P70")
    r = jump(admin, "to_proc_insp", n)
    assert r.json()["cond"] == {"pjt_seq": env["pjt"].pjt_seq, "unit_seq": env["pjt"].unit_seqs[0], "proc_seq": env["proc"]["P70"]}
    m = add_ncr(db, None, "NCR-N-061")
    assert jump(admin, "to_proc_insp", m).status_code == 409
    assert admin.post(f"{P}/jump/to_proc_insp", json={"rows": [{"ncr_seq": n}, {"ncr_seq": m}]}).status_code == 409
