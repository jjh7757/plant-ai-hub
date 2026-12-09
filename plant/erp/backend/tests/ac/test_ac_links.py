"""05의 전표 원천 등록 자리에 03이 건 것: 구매매입정산처리·외주정산처리 전표를 전표입력에서 지우면 정산의 전표 칸이 빈다 (05 4.4절 2번, 03 5.15·5.27절)."""

from datetime import date

from sqlalchemy import select

from plant_common import context as ctxmod

from erp.modules.ac import services
from erp.modules.da.models import DaCust, DaDept
from erp.modules.hr.models import HrEmp
from erp.modules.os.models import OsSettle
from erp.modules.pu.models import PuSettle


def _ctx():
    return ctxmod.use(user_seq=None, actor_kind="system", actor_label="test")


def test_settle_origins_registered_with_on_deleted():  # 03이 가져올 때 등록한다. 05가 부르는 모양은 fn(s, origin_seq, slip_seq) -> bool
    from erp.modules.os.codehelps import links as os_links  # noqa: F401
    from erp.modules.pu.codehelps import links as pu_links  # noqa: F401

    for kind in ("PUSETTLE", "OSSETTLE"):
        assert services.SLIP_ORIGINS[kind].on_deleted is not None


def test_notify_origin_deleted_clears_pu_settle_slip(db):  # 03 5.15: 전표가 지워지면 정산의 slip_seq·slip_no가 빈다
    with _ctx(), db() as s:
        cu = s.scalars(select(DaCust)).first()
        st = PuSettle(settle_no="T-LNK-ST", doc_kind="PJT", acc_date=date(2026, 12, 31), cust_seq=cu.cust_seq,
                      tax_inv_date=date(2026, 12, 31), evid_code="3001001", settle_unit="5013001", slip_seq=77, slip_no="X-77")
        s.add(st)
        s.flush()
        assert services.notify_origin_deleted(s, "PUSETTLE", st.settle_seq, 78) is False  # 다른 전표면 비우지 않고 거절 → 05가 삭제를 되돌린다
        assert (st.slip_seq, st.slip_no) == (77, "X-77")
        assert services.notify_origin_deleted(s, "PUSETTLE", st.settle_seq, 77) is True
        assert st.slip_seq is None and st.slip_no is None
        assert services.notify_origin_deleted(s, "PUSETTLE", st.settle_seq, 77) is True  # 이미 비었으면 참
        s.rollback()


def test_notify_origin_deleted_clears_os_settle_slip(db):  # 03 5.27
    with _ctx(), db() as s:
        cu = s.scalars(select(DaCust)).first()
        dept, emp = s.scalars(select(DaDept)).first(), s.scalars(select(HrEmp)).first()
        st = OsSettle(settle_no="T-LNK-OS", settle_date=date(2026, 12, 31), cust_seq=cu.cust_seq, emp_seq=emp.emp_seq,
                      dept_seq=dept.dept_seq, slip_seq=5, slip_no="S-5")
        s.add(st)
        s.flush()
        assert services.notify_origin_deleted(s, "OSSETTLE", st.settle_seq, 6) is False
        assert services.notify_origin_deleted(s, "OSSETTLE", st.settle_seq, 5) is True
        assert st.slip_seq is None and st.slip_no is None
        s.rollback()
