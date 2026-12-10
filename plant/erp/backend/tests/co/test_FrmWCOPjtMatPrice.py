"""자재단가계산처리(프로젝트개별법) 화면 (ERP 06 5.11절, 7.1·7.2절)."""

from sqlalchemy import select

from erp.modules.co import close_engine as ce
from erp.modules.co.models import CoCloseStep

from tests.co import closekit as ck
from tests.co.costkit import acc, system_ctx
from tests.co.test_co_close_prep import _pricing_case

P = "/api/v1/co/FrmWCOPjtMatPrice"


def _ready(db):
    """7.1절 예의 자료와, 단가계산 앞 단계들이 끝난 결산 실행."""
    with system_ctx(), db() as s:
        p, us, it, o1, o2 = _pricing_case(s)
        q = ck.mat_item(s, "TCL-QTY", valued=False)
        ck.ledger(s, "생산입고", q, 3, pjt=p.pjt_seq, unit=us[0].unit_seq)
        run = ce.ensure_run(s, acc(s), ck.YM)
        for st in s.scalars(select(CoCloseStep).where(CoCloseStep.run_seq == run.run_seq)):
            if ce.step_index(st.step_code) < ce.step_index("T1_2_2_PRICE_MAT"):
                st.is_done = True
        return acc(s), p.pjt_no, it.item_no


def test_def(admin):  # 5.11 머리·시트·버튼
    d = admin.get(f"{P}/def").json()["def"]
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")] == ["평가법"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")][-4:] == ["대체출고금액", "기말수량", "기말금액", "처리결과"]
    assert {a["label"] for a in d["actions"]} == {"단가계산", "계산취소"}


def test_calc_and_cancel(admin, db):  # 7.1 계산 결과가 화면에, 7.2 수량관리 행
    a, pjt_no, item_no = _ready(db)
    cond = {"acc_unit_seq": a, "yyyymm": ck.YM}
    r = admin.post(f"{P}/actions/calc", json={"cond": cond})
    assert r.status_code == 200 and r.json()["result"]["error"] is None, r.text
    q = admin.post(f"{P}/query", json={"cond": cond}).json()
    assert q["head"]["eval_method"] == "프로젝트개별법"
    rows = {(x["item_no"], x["pjt_no"]): x for x in q["sheets"]["list"]["rows"]}
    row = rows[(item_no, pjt_no)]
    assert row["unit_price"] == "1531428.5714" and row["out_amt"] == 42880000 and row["end_amt"] == 10720000 and row["proc_result"] == "단가계산 완료"
    assert rows[(item_no, None)]["end_amt"] == 7400000  # 공용(프로젝트번호 빈칸)
    qty = rows[("TCL-QTY", pjt_no)]
    assert qty["proc_result"] == "수량관리" and qty["end_amt"] is None and qty["end_qty"] == "3"
    r = admin.post(f"{P}/actions/cancel", json={"cond": cond})
    assert r.status_code == 200, r.text
    rows = {(x["item_no"], x["pjt_no"]): x for x in admin.post(f"{P}/query", json={"cond": cond}).json()["sheets"]["list"]["rows"]}
    assert rows[(item_no, pjt_no)]["proc_result"] == "단가계산 전" and rows[(item_no, pjt_no)]["out_amt"] == 0


def test_calc_needs_previous_steps(admin, db):  # 5.10 앞 단계가 완료되지 않으면 돌지 않는다
    with db() as s:
        a = acc(s)
    r = admin.post(f"{P}/actions/calc", json={"cond": {"acc_unit_seq": a, "yyyymm": ck.YM}})
    assert r.status_code == 200 and r.json()["result"]["done"] == [] and "완료되지 않아" in r.json()["message"]


