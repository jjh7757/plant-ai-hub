"""결산데이터체크조회 (ERP 06 5.17절, 7.10절 결산 전 항목)."""

from sqlalchemy import select

from erp.modules.co import check_services as chk
from erp.modules.da.models import DaAccUnit

from tests.co import closekit as ck
from tests.co.costkit import project, system_ctx

P = "/api/v1/co/FrmWCOCloseCheckList"


def _acc(db) -> int:
    with db() as s:
        return s.scalars(select(DaAccUnit).where(DaAccUnit.acc_unit_cd == "A01")).one().acc_unit_seq


def test_def(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert [c["label"] for c in d["cond"]] == ["회계단위", "원가연월", "체크구분"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == ["체크항목", "결과", "건수", "금액 차이", "내용"]


def test_pre_checks_and_jump(admin, db):  # 7.10 결산 전: 업무마감·프로젝트마감 오류, 호기 불일치 오류, 원인 화면 Jump
    with system_ctx(), db() as s:
        p, us = project(s, "TCL-CHK")
        q, uq = project(s, "TCL-CHK2")
        it = ck.mat_item(s, "TCL-CHKI")
        ck.ledger(s, "구매입고", it, 5, pjt=p.pjt_seq, price=100)
        ck.pj_out(s, it, 1, p.pjt_seq)
        from erp.modules.pj.models import PjMatOutRow

        s.scalars(select(PjMatOutRow).where(PjMatOutRow.pjt_seq == p.pjt_seq)).one().unit_seq = uq[0].unit_seq  # 다른 프로젝트의 호기
    cond = {"acc_unit_seq": _acc(db), "yyyymm": "202612", "check_kind": "결산 전"}
    r = admin.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    rows = {x["check_code"]: x for x in r.json()["sheets"]["list"]["rows"]}
    assert set(rows) == {c.code for c in chk.CHECKS.values() if c.timing == chk.PRE}
    assert rows["PRE_BIZ_CLOSE"]["result"] == "오류" and rows["PRE_BIZ_CLOSE"]["count"] == 5
    assert rows["PRE_OUT_UNIT"]["result"] == "오류" and rows["PRE_OUT_UNIT"]["count"] == 1
    assert rows["PRE_UNAPPROVED"]["result"] == "정상"
    j = admin.post(f"{P}/jump/to_cause", json={"rows": [rows["PRE_BIZ_CLOSE"]]})
    assert j.status_code == 200 and j.json()["program_id"] == "FrmWACBizClose" and j.json()["cond"]["yyyymm"] == "202612"
    assert admin.post(f"{P}/jump/to_cause", json={"rows": [rows["PRE_UNAPPROVED"]]}).status_code == 422
    post = admin.post(f"{P}/query", json={"cond": cond | {"check_kind": "결산 후"}}).json()["sheets"]["list"]["rows"]
    assert all(x["check_code"] not in rows for x in post)  # 결산 후 항목은 둘째 묶음이 등록한다
