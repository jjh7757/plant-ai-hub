"""01 품목·단위 삭제 확인: 생산·품질·물류 문서가 쓰는 품목·단위는 지울 수 없다(04 `register_in_use_check("da_item"·"da_unit", …)`)."""

from datetime import date

import pytest
from sqlalchemy import select

from plant_common import context as ctxmod
from plant_common.codes import code

from erp.modules.da import services as da
from erp.modules.da.models import DaItem, DaUnit
from erp.modules.lg import services as lgs
from erp.modules.lg.models import LgLot
from erp.modules.pd import services as pds
from erp.modules.pd.models import PdBom
from erp.modules.qc import services as qcs
from erp.modules.qc.models import QcInspReq
from tests.pd.pdhelp import make_item

P = "/api/v1/da/FrmWDAItem"


def _ctx():
    return ctxmod.use(user_seq=None, actor_kind="system", actor_label="test")


@pytest.fixture()
def checks():
    """다른 시험이 전역 등록 목록을 바꿔 둘 수 있어, 이 시험 동안만 04의 검사를 다시 건다."""
    added = []
    for table, fns in (("da_item", [pds.item_in_use_reason, qcs.item_in_use_reason, lgs.item_in_use_reason]), ("da_unit", [pds.unit_in_use_reason])):
        for fn in fns:
            if fn not in da.IN_USE.get(table, []):
                da.register_in_use_check(table, fn)
                added.append((table, fn))
    yield
    for table, fn in added:
        da.IN_USE[table].remove(fn)


def test_pd_qc_lg_documents_block_item_and_unit_delete(admin, db, checks):
    with _ctx(), db() as s:
        a, b, c, free = (make_item(s, f"TIU-{n}") for n in "ABCF")
        un = s.scalars(select(DaUnit).where(DaUnit.unit_cd == "KG")).one().unit_seq
        for seq in (a, b, c, free):
            assert da.in_use_reason(s, "da_item", seq) is None
        assert da.in_use_reason(s, "da_unit", un) is None or "생산" not in da.in_use_reason(s, "da_unit", un)
        s.add(PdBom(parent_item_seq=a, bom_rev="01", serl=1, child_item_seq=free, unit_cd=un))
        s.add(QcInspReq(insp_req_no="TIU-QR1", req_date=date(2027, 1, 5), insp_kind=code("6031", "최종검사", session=s), src_kind="PDRES", src_seq=1, item_seq=b, req_qty=1))
        s.add(LgLot(item_seq=c, lot_no="TIU-L1"))
        s.flush()
        assert "생산 BOM의 부모 품목" in da.in_use_reason(s, "da_item", a)
        assert "생산 BOM의 자식 품목" in da.in_use_reason(s, "da_item", free)
        assert "검사 의뢰" in da.in_use_reason(s, "da_item", b)
        assert "Lot" in da.in_use_reason(s, "da_item", c)
        assert "생산 BOM" in da.in_use_reason(s, "da_unit", un)
    for seq in (a, b, c):
        r = admin.post(f"{P}/delete", json={"key": {"item_seq": seq}})
        assert r.status_code == 409, r.text
    with db() as s:
        assert s.get(DaItem, a) is not None
