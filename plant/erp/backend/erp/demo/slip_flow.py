"""시연 3가의 단계들이 같이 쓰는 전표 도우미. `dNN_` 단계 파일이 아니라 실행기가 단계로 돌지 않는다.

| 도우미 | 하는 일 |
|---|---|
| `enter(s, who, at, acct_date, rows, slip_type=…)` | 전표입력(`FrmWACSlip`) 저장. 행은 `line(...)`로 만든다 |
| `line(s, 계정코드, 차변, 대변, 적요, cust=, cc=, pjt=, unit=)` | 전표 행 한 줄. `pjt`·`unit`을 주면 원가항목 = 프로젝트·호기(05 7.3절) |
| `approve(s, who, at, slip)` | 전표승인(`FrmWACSlipApprove` [승인처리]). 결재연동이 아닌 유형(기초잔액 등) |
| `approve_gw(s, slip, …)` | 일반전표(결재연동): [결재상신](IF-GW-02) → 그룹웨어 통지(IF-GW-03 상신·승인·완료) → 승인 |
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from plant_common.codes import code

from ..modules.ac.models import AcAccount, AcSlip, AcSlipType
from ..modules.co.models import CoCostCenter
from ..modules.da.models import DaAccUnit, DaSlipUnit
from ..modules.pj.models import PjProject, PjUnit
from ..modules.sy import appr
from . import pu_flow as gw
from . import util as u


def ids(s) -> dict:
    unit = s.scalars(select(DaAccUnit).where(DaAccUnit.acc_unit_cd == "A01")).one()
    su = s.scalars(select(DaSlipUnit).where(DaSlipUnit.acc_unit_seq == unit.acc_unit_seq)).one()
    return {"unit": unit.acc_unit_seq, "su": su.slip_unit_seq}


def slip_type(s, name: str) -> int:
    return s.scalars(select(AcSlipType).where(AcSlipType.slip_type_name == name)).one().slip_type_seq


def acct(s, cd: str) -> AcAccount:
    return s.scalars(select(AcAccount).where(AcAccount.acct_code == cd)).one()


def cc_of(s, cc_code: str) -> int:
    return s.scalars(select(CoCostCenter).where(CoCostCenter.cc_code == cc_code)).one().cc_seq


def pjt_of(s, pjt_no: str) -> PjProject:
    return s.scalars(select(PjProject).where(PjProject.pjt_no == pjt_no, PjProject.is_current == True)).one()  # noqa: E712


def unit_of(s, unit_no: str) -> PjUnit:
    return s.scalars(select(PjUnit).where(PjUnit.unit_no == unit_no)).one()


def line(s, cd: str, dr: int, cr: int, summary: str, *, cust: str | None = None, cc: str | None = None, pjt: str | None = None,
         unit: str | None = None, evidence: str | None = None) -> dict:
    row = {"acct_seq": acct(s, cd).acct_seq, "dr_amt": dr, "cr_amt": cr, "summary": summary}
    if cust:
        row["cust_seq"] = u.cust_by(s, cust).cust_seq
    if cc:
        row["cc_seq"] = cc_of(s, cc)
    if unit:
        row["cost_item_kind"], row["cost_item_seq"] = code("3004", "호기", session=s), unit_of(s, unit).unit_seq
    elif pjt:
        row["cost_item_kind"], row["cost_item_seq"] = code("3004", "프로젝트", session=s), pjt_of(s, pjt).pjt_seq
    if evidence:
        row["evidence_cd"] = code("3007", evidence, session=s)
    return row


def enter(s, who: str, at: str, acct_date: str, rows: list[dict], *, kind: str = "일반전표", remark: str | None = None) -> AcSlip:
    """전표입력 저장. 기표부서·기표자는 저장한 사람이다."""
    i = ids(s)
    sheet = [{"_state": "A", "serl": n, **r} for n, r in enumerate(rows, start=1)]
    with u.as_user(s, who, at) as p:
        head = {"acc_unit_seq": i["unit"], "slip_unit_seq": i["su"], "slip_type_seq": slip_type(s, kind), "acct_date": acct_date,
                "dept_seq": p.dept_seq, "emp_seq": p.emp_seq, "remark": remark}
        r = u.screen_save(s, p, "FrmWACSlip", head=head, sheets={"rows": sheet})
    return s.get(AcSlip, r["key"]["slip_seq"])


def approve(s, who: str, at: str, slip: AcSlip) -> AcSlip:
    """전표승인 화면에서 [승인처리](승인일 = 회계일)."""
    with u.as_user(s, who, at) as p:
        u.screen_action(s, p, "FrmWACSlipApprove", "approve", rows=[{"slip_seq": slip.slip_seq, "sel": True}], params={})
    s.flush()
    s.expire_all()
    slip = s.get(AcSlip, slip.slip_seq)
    assert slip.is_approved, f"{slip.slip_no} 전표가 승인되지 않았습니다"
    return slip


def approve_gw(s, slip: AcSlip, *, drafter: str, drafter_dept: str, submit_at: str, approver: str, approve_at: str, doc_id: str,
               doc_no: str) -> AcSlip:
    """일반전표(결재연동, 05 5.15절 ④): [결재상신] → 그룹웨어 상신 → 결재자 승인 → 완료 통지 → ERP 전표 승인."""
    with gw.date_gw():
        with u.as_user(s, drafter, submit_at) as p:
            with u.if_log_in_session():
                appr.submit("Slip", slip.slip_seq, p, session=s)
        sub = u.dt(submit_at) + timedelta(minutes=6)
        gw.approve_flow(s, doc_kind="Slip", erp_doc_no=slip.slip_no, rnd=1, doc_id=doc_id, drafter=drafter, drafter_dept=drafter_dept,
                        doc_no=doc_no, final=approver,
                        events=[(sub.strftime("%Y-%m-%d %H:%M:%S"), "상신", None, None, None, None),
                                (approve_at, "승인", approver, 1, "결재", "해당 기안을 승인합니다.")])
    s.flush()
    s.expire_all()
    slip = s.get(AcSlip, slip.slip_seq)
    assert slip.is_approved, f"{slip.slip_no} 전표가 승인되지 않았습니다"
    return slip
