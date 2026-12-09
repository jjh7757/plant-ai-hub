"""전표 시험 자료를 만드는 도우미. 시연 seed의 회계단위 A01(전표관리단위 하나)과 05 기준 seed를 쓴다."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from plant_common import context as ctxmod

from erp.modules.ac.models import AcAccount, AcSlip, AcSlipRow, AcSlipType
from erp.modules.da.models import DaAccUnit, DaCust, DaSlipUnit


def system_ctx():
    return ctxmod.use(user_seq=None, actor_kind="system", actor_label="t")


def acc_unit(s) -> DaAccUnit:
    return s.scalars(select(DaAccUnit).where(DaAccUnit.acc_unit_cd == "A01")).one()


def acct(s, acct_code: str) -> AcAccount:
    return s.scalars(select(AcAccount).where(AcAccount.acct_code == acct_code)).one()


def cust(s, cust_cd: str = "C00001") -> DaCust:
    return s.scalars(select(DaCust).where(DaCust.cust_cd == cust_cd)).one()


def make_slip(s, slip_no: str, acct_date: date, rows: list[tuple], *, type_name: str = "일반전표", approved: bool = True,
              origin: tuple[str, int] | None = None) -> AcSlip:
    """rows: (계정코드, 차변, 대변, 거래처코드|None, 프로젝트seq|None)."""
    unit = acc_unit(s)
    su = s.scalars(select(DaSlipUnit).where(DaSlipUnit.acc_unit_seq == unit.acc_unit_seq)).one()
    st = s.scalars(select(AcSlipType).where(AcSlipType.slip_type_name == type_name)).one()
    slip = AcSlip(slip_no=slip_no, acc_unit_seq=unit.acc_unit_seq, slip_unit_seq=su.slip_unit_seq, slip_type_seq=st.slip_type_seq,
                  acct_date=acct_date, dr_total=sum(r[1] for r in rows), cr_total=sum(r[2] for r in rows), is_approved=approved,
                  origin_kind=origin[0] if origin else None, origin_seq=origin[1] if origin else None)
    s.add(slip)
    s.flush()
    for i, (cd, dr, cr, cust_cd, pjt) in enumerate(rows, start=1):
        s.add(AcSlipRow(slip_seq=slip.slip_seq, serl=i, acct_seq=acct(s, cd).acct_seq, dr_amt=dr, cr_amt=cr, summary="시험",
                        cust_seq=cust(s, cust_cd).cust_seq if cust_cd else None, pjt_seq=pjt))
    s.flush()
    return slip
