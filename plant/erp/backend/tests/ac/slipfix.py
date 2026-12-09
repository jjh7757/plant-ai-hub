"""자동전표·전표 화면 시험 자료: 프로젝트·호기·활동센터, 매출 품목, 자동전표 요청 만들기.

시연 seed의 회계단위 A01, 거래처 C00001~, 표준 자재(원자재 `TB-SA210A1-508`, `PL-SA516G70-25`)를 쓴다.
프로젝트는 02의 처리를 거치지 않고 표만 채운다(02 시험 `tests/pj/test_pj_services.py`와 같은 방식).
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.ac import services
from erp.modules.ac.models import AcSlipRow, AcSlipType
from erp.modules.co.models import CoCostCenter
from erp.modules.da.models import DaItem, DaItemAsset
from erp.modules.pj.models import PjProject, PjType, PjUnit
from erp.modules.pj.services import new_pjt_seq

from .slipkit import acc_unit, acct, cust


def project(s, no: str = "T-260001", *, units: int = 2, status: str = "확정", pm_emp_seq: int | None = None,
            with_cc: bool = True) -> tuple[PjProject, list[PjUnit], CoCostCenter | None]:
    t = PjType(type_name=f"시험유형{no}")
    s.add(t)
    s.flush()
    p = PjProject(pjt_seq=new_pjt_seq(s), rev="00", is_current=True, pjt_no=no, pjt_name=f"시험프로젝트 {no}", type_seq=t.type_seq,
                  status_cd=code("7003", status), is_confirmed=status != "작성", pm_emp_seq=pm_emp_seq)
    s.add(p)
    s.flush()
    us = []
    for i in range(1, units + 1):
        u = PjUnit(pjt_seq=p.pjt_seq, unit_order=i, unit_no=f"{no}-{i:02d}", unit_name=f"{no} {i}호기",
                   item_seq=sales_item(s).item_seq)
        s.add(u)
        us.append(u)
    cc = None
    if with_cc:
        cc = CoCostCenter(cc_code=no, cc_name=f"{no} 활동센터", cc_class=code("8001", "프로젝트직접"), cc_kind=code("8002", "프로젝트"),
                          src_pjt_seq=p.pjt_seq, acc_unit_seq=acc_unit(s).acc_unit_seq, use_yn=True)
        s.add(cc)
    s.flush()
    return p, us, cc


def other_cc(s, cd: str = "TCC-GEN") -> CoCostCenter:
    cc = s.scalars(select(CoCostCenter).where(CoCostCenter.cc_code == cd)).first()
    if cc is None:
        cc = CoCostCenter(cc_code=cd, cc_name="시험 일반센터", cc_class=code("8001", "일반관리"), cc_kind=code("8002", "수기입력"),
                          acc_unit_seq=acc_unit(s).acc_unit_seq, use_yn=True)
        s.add(cc)
        s.flush()
    return cc


def item(s, item_no: str) -> DaItem:
    return s.scalars(select(DaItem).where(DaItem.item_no == item_no)).one()


def sales_item(s) -> DaItem:
    """호기 품목 대신 쓰는 품목: 표준 강판의 품목자산분류를 프로젝트제품(매출계정 제품매출)으로 바꾼다(시험 DB 안에서만)."""
    it = item(s, "PL-SA516G70-25")
    asset = s.scalars(select(DaItemAsset).where(DaItemAsset.asset_name == "프로젝트제품")).one()
    it.asset_seq = asset.asset_seq
    return it


def slip_type(s, name: str) -> AcSlipType:
    return s.scalars(select(AcSlipType).where(AcSlipType.slip_type_name == name)).one()


def req(s, slip_type_name: str, lines, *, origin=("TSTORG", 1), d: date = date(2026, 12, 15), **kw) -> services.AutoSlipRequest:
    return services.AutoSlipRequest(slip_type=slip_type_name, acc_unit_seq=acc_unit(s).acc_unit_seq, acct_date=d,
                                    origin_kind=origin[0], origin_seq=origin[1], lines=lines, **kw)


def rows_of(s, slip_seq: int) -> list[AcSlipRow]:
    return list(s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq == slip_seq).order_by(AcSlipRow.serl)))


def journal(s, slip_seq: int) -> list[tuple]:
    """(계정코드, 차변, 대변, 거래처코드) 목록."""
    from erp.modules.ac.models import AcAccount
    from erp.modules.da.models import DaCust

    out = []
    for r in rows_of(s, slip_seq):
        a = s.get(AcAccount, r.acct_seq)
        c = s.get(DaCust, r.cust_seq) if r.cust_seq else None
        out.append((a.acct_code, int(r.dr_amt), int(r.cr_amt), c.cust_cd if c else None))
    return out


__all__ = ["project", "other_cc", "item", "sales_item", "slip_type", "req", "rows_of", "journal", "acct", "cust", "acc_unit"]
