"""전표조회 (ERP 05 5.17절)."""

from datetime import date

from plant_common.codes import code

from erp.modules.ac import services

from .slipfix import cust, project, req
from .slipkit import acc_unit, make_slip, system_ctx

P = "/api/v1/ac/FrmWACSlipList"
L = services.AutoSlipLine


def _data(db):
    with system_ctx(), db() as s:
        unit = acc_unit(s).acc_unit_seq
        p, (u1, _), _ = project(s, "HRS-L001")
        tax = services.create_auto_slip(s, req(s, "세금계산서매출", [L({"SUPPLY": 1_200, "VAT": 120}, cust_seq=cust(s).cust_seq, pjt_seq=p.pjt_seq,
                                                                   unit_seq=u1.unit_seq, item_seq=u1.item_seq)],
                                               origin=("SLTAXBILL", 1), d=date(2026, 12, 15)))
        gen = make_slip(s, "20261216-9001", date(2026, 12, 16), [("10100", 10, 0, None, None), ("25300", 0, 10, "C00003", None)],
                        approved=False)
        gen.appr_status = code("1008", "결재중")
        make_slip(s, "20261101-9001", date(2026, 11, 1), [("10100", 7, 0, None, None), ("25300", 0, 7, "C00003", None)], type_name="기초잔액")
        return {"unit": unit, "pjt": p.pjt_seq, "tax": tax.slip_no, "gen": gen.slip_seq}


def _q(c, unit, **cond):
    r = c.post(f"{P}/query", json={"cond": {"acc_unit_seq": unit, "acct_date_from": "2026-12-01", "acct_date_to": "2026-12-31", **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]


def test_query_conditions_and_appr_display(acc, db):  # 조회조건·시트·첫 행 합계, 전자결재진행상태 세 값(4.3절 대응)
    d = _data(db)
    sh = _q(acc, d["unit"])
    nos = [r["slip_no"] for r in sh["rows"]]
    assert d["tax"] in nos and "20261216-9001" in nos and "20261101-9001" not in nos  # 기간
    by = {r["slip_no"]: r for r in sh["rows"]}
    tax = by[d["tax"]]
    assert tax["is_approved"] and tax["acct_slip_no"] and tax["appr_disp"] is None and tax["slip_type_nm"] == "세금계산서매출"
    assert tax["dr_total"] == 1_320 and tax["origin_no"] == "1"
    assert by["20261216-9001"]["appr_disp"] == "전자결재진행중"  # 결재중 → 진행중
    assert sh["total"]["dr_total"] == sum(r["dr_total"] for r in sh["rows"])
    assert [r["slip_no"] for r in _q(acc, d["unit"], approved="N")["rows"]] == ["20261216-9001"]
    assert [r["slip_no"] for r in _q(acc, d["unit"], appr_disp="전자결재진행중")["rows"]] == ["20261216-9001"]
    assert [r["slip_no"] for r in _q(acc, d["unit"], pjt_seq=d["pjt"])["rows"]] == [d["tax"]]  # 행 조건(프로젝트)
    assert _q(acc, d["unit"], slip_no="9001")["rows"][0]["slip_no"] == "20261216-9001"
    r = acc.post(f"{P}/query", json={"cond": {"acct_date_from": "2026-12-01", "acct_date_to": "2026-12-31"}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "acc_unit_seq"  # 회계단위 필수


def test_jump_to_slip(acc, db):
    d = _data(db)
    r = acc.post(f"{P}/jump/to_slip", json={"rows": [{"slip_seq": d["gen"]}]})
    assert r.status_code == 200 and r.json() == {"program_id": "FrmWACSlip", "key": {"slip_seq": d["gen"]}}
    dd = acc.get(f"{P}/def").json()["def"]
    assert dd["sheets"][0]["dblclick_jump"] == "to_slip" and [a["id"] for a in dd["actions"]] == ["retry_approve"]


def test_retry_needs_failed_link(acc, db):  # [승인재시도]는 확정실패 건만(성공 흐름은 test_ac_slip_appr.py)
    d = _data(db)
    r = acc.post(f"{P}/actions/retry_approve", json={"rows": [{"slip_seq": d["gen"]}]})
    assert r.status_code == 409 and "실패한 전표가 아닙니다" in r.json()["message"]

