"""프로젝트장비호기별원가배부 화면 (ERP 06 5.13절, 7.6·7.7절). 7절 예의 한 달(test_co_close_calc.build)로 본다."""

from sqlalchemy import select

from erp.modules.co import close_engine as ce
from erp.modules.co.models import CoCloseStep

from tests.co import closekit as ck
from tests.co.costkit import acc, system_ctx
from tests.co.test_co_close_calc import build, compute

P = "/api/v1/co/FrmWCOUnitAlloc"


def test_def(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert [c["label"] for c in d["cond"]] == ["회계단위", "원가연월", "프로젝트유형", "프로젝트"]
    top, bottom = d["sheets"]
    assert [c["label"] for c in top["columns"] if not c.get("hidden")] == ["프로젝트번호", "프로젝트명", "매출원가계상시점", "공통 당월원가", "배부한금액",
                                                                          "차액", "배부대상 호기 수", "당월 납품 호기 수"]
    assert top["select_query"] and [c["label"] for c in bottom["columns"] if not c.get("hidden")][:3] == ["호기품명", "호기품번", "배부기준"]


def test_alloc_and_view(admin, db):  # 5.13 배부처리 → 위·아래 시트, 차액 0
    with system_ctx(), db() as s:
        e = build(s)
        compute(s)
        a, p1 = acc(s), e["p1"].pjt_seq
        run = ce.get_run(s, a, ck.YM)
        for st in s.scalars(select(CoCloseStep).where(CoCloseStep.run_seq == run.run_seq)):
            st.is_done = ce.step_index(st.step_code) < ce.step_index("T2_2_3_UNIT_ALLOC")
    cond = {"acc_unit_seq": a, "yyyymm": ck.YM}
    r = admin.post(f"{P}/actions/alloc", json={"cond": cond})
    assert r.status_code == 200 and r.json()["result"]["done"] == ["T2_2_3_UNIT_ALLOC"], r.text
    top = {x["pjt_no"]: x for x in admin.post(f"{P}/query", json={"cond": cond}).json()["sheets"]["pjt"]["rows"]}
    t = top["TCL-HRS"]
    assert (t["common_amt"], t["alloc_amt"], t["diff_amt"], t["target_cnt"], t["deliv_cnt"]) == (64200000, 64200000, 0, 4, 1)
    assert top["TCL-BLR"]["cogs_point_nm"] == "매월" and top["TCL-BLR"]["alloc_amt"] == 0
    units = admin.post(f"{P}/query", json={"cond": cond, "key": {"pjt_seq": p1}, "from": "pjt"}).json()["sheets"]["units"]["rows"]
    u1 = units[0]
    assert (u1["mat_amt"], u1["labor_amt"], u1["exp_amt"], u1["alloc_sum"]) == (3000000, 900000, 15360000, 19260000)
    assert "계약금액비율" in u1["basis_nm"] and u1["cogs_rate"] == "1" and u1["deliv_date"] == "2026-12-15"
    assert units[1]["cogs_rate"] == "0"
    r = admin.post(f"{P}/actions/cancel", json={"cond": cond})
    assert r.status_code == 200, r.text
    top = {x["pjt_no"]: x for x in admin.post(f"{P}/query", json={"cond": cond}).json()["sheets"]["pjt"]["rows"]}
    assert top["TCL-HRS"]["alloc_amt"] == 0 and top["TCL-HRS"]["diff_amt"] == 64200000
