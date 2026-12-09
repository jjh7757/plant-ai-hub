"""02가 열어 둔 등록 자리에 03·04가 건 것: 재료자원 진행수량의 세 원천(구매요청 + 외주계약요청 + 생산의뢰) 합 (02 9절, S33 규칙 5; 03 7.1; 04 7.2)."""

from datetime import date
from decimal import Decimal

from sqlalchemy import select

from plant_common import context as ctxmod
from plant_common.codes import code

from erp.modules.da.models import DaDept, DaItem, DaUnit
from erp.modules.hr.models import HrEmp
from erp.modules.os.models import OsContractReq, OsContractReqRow
from erp.modules.pd import services as pd_services
from erp.modules.pd.models import PdReq, PdReqRow
from erp.modules.pj import services
from erp.modules.pj.models import PjBom
from erp.modules.pu import services as pu_services
from erp.modules.pu.models import PuReq, PuReqRow

PJT = 9100  # 시험용 프로젝트 키(이 시험의 행은 모두 이 키에 달린다. 롤백한다)


def _ctx():
    return ctxmod.use(user_seq=None, actor_kind="system", actor_label="test")


def test_bom_progress_sources_registered_once_each():  # 03·04가 가져올 때 등록했고, 같은 함수는 한 번만 걸린다
    from erp.modules.pd.codehelps import extension_points  # noqa: F401  (등록은 가져올 때 일어난다)
    from erp.modules.pu.codehelps import links  # noqa: F401

    assert services.BOM_PROGRESS_SOURCES.count(pu_services.bom_progress_total) == 1  # 외주는 이 안에 들어 있어 따로 없다
    assert services.BOM_PROGRESS_SOURCES.count(pd_services.req_progress_total) == 1
    before = list(services.BOM_PROGRESS_SOURCES)
    services.register_bom_progress_source(pu_services.bom_progress_total)  # 두 번째 등록은 무시한다
    services.register_bom_progress_source(pd_services.req_progress_total)
    assert services.BOM_PROGRESS_SOURCES == before


def test_refresh_bom_progress_sums_pu_os_pd(db):  # 02 9절: 진행수량 = 구매요청 + 외주계약요청 + 생산의뢰(중단 잔량은 뺀다)
    with _ctx(), db() as s:
        it, un = s.scalars(select(DaItem)).first(), s.scalars(select(DaUnit)).first()
        dept, emp = s.scalars(select(DaDept)).first(), s.scalars(select(HrEmp)).first()
        s.add(PjBom(pjt_seq=PJT, serl=1, bom_level="1", total_qty=Decimal("500")))
        s.add(PjBom(pjt_seq=PJT, serl=2, bom_level="2", total_qty=Decimal("20")))
        req = PuReq(req_no="T-LNK-1", doc_kind="PJT", req_date=date(2026, 12, 9), dept_seq=dept.dept_seq, emp_seq=emp.emp_seq,
                    req_kind=code("5001", "프로젝트재료자원"), is_confirmed=True)
        s.add(req)
        oreq = OsContractReq(creq_no="T-LNK-O1", creq_date=date(2026, 12, 9), emp_seq=emp.emp_seq, dept_seq=dept.dept_seq,
                             os_type=code("5010", "외주제작"))
        s.add(oreq)
        preq = PdReq(req_no="T-LNK-P1", req_date=date(2026, 12, 9), biz_unit_seq=1)
        s.add(preq)
        s.flush()
        common = dict(req_seq=req.req_seq, item_seq=it.item_seq, unit_code=un.unit_seq, due_req_date=date(2027, 2, 15),
                      in_out_kind=code("5003", "내수"), progress=code("5005", "작성"), from_kind="PJBOM", from_seq=PJT)
        s.add_all([
            PuReqRow(serl=1, req_qty=100, from_serl=1, **common),
            PuReqRow(serl=2, req_qty=40, appro_qty=15, from_serl=2, is_stopped=True, **common),  # 중단: 25를 뺀 15
        ])
        s.add(OsContractReqRow(creq_seq=oreq.creq_seq, serl=1, item_seq=it.item_seq, qty=24, ctr_qty=0, from_kind="PJBOM",
                               from_seq=PJT, from_serl=1, progress=code("5005", "작성")))
        s.add_all([
            PdReqRow(req_seq=preq.req_seq, serl=1, item_seq=it.item_seq, req_qty=Decimal("7"), plan_qty=0, from_kind="PJBOM",
                     from_seq=PJT, from_serl=1, progress=code("6016", "작성")),
            PdReqRow(req_seq=preq.req_seq, serl=2, item_seq=it.item_seq, req_qty=Decimal("8"), plan_qty=Decimal("3"),
                     from_kind="PJBOM", from_seq=PJT, from_serl=2, progress=code("6016", "중단")),  # 중단: 8 − 5 = 3
        ])
        s.flush()
        # 재료자원 1: 구매 100 + 외주 24 + 생산 7 = 131 (외주를 두 번 세지 않는다). 재료자원 2: 구매 15 + 생산 3 = 18 ≤ 20 → 진행중
        one = services.refresh_bom_progress(s, PJT, 1)
        assert one.progress_qty == Decimal("131") and one.progress_cd == code("1019", "진행중")
        two = services.refresh_bom_progress(s, PJT, 2)
        assert two.progress_qty == Decimal("18") and two.progress_cd == code("1019", "진행중")
        # 구매요청 행을 지우고 다시 세면 그만큼 준다(삭제·수량 변경 뒤에도 같은 처리로 되돌린다)
        s.delete(s.get(PuReqRow, (req.req_seq, 1)))
        s.flush()
        assert services.refresh_bom_progress(s, PJT, 1).progress_qty == Decimal("31")
        s.rollback()
