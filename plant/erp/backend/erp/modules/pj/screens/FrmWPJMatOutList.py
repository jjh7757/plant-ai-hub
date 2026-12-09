"""프로젝트자재출고조회 (ERP 02 5.7절 S40) — 조회 화면. 제품의 프로젝트자재투입내역조회를 이 화면으로 갈음한다 [자체].

- 출고(프로젝트출고·매출대상외출고·사급출고) 행을 출고일 순으로 보인다. 출고단가·출고금액은 06이 결산 때 채운 뒤에 보이고(평가대상이 아니면 0) 금액 권한이 없으면 가려진다.
  반품수량은 이 출고 행을 원천으로 한 프로젝트반품(S42, 2차)의 수량 합이다(1차에는 늘 0).
- 첫 행 합계: 수량·반품수량·출고금액. 권한 있는 프로젝트의 행만 나온다(8.3절).
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func, select

from plant_common.codes import code
from plant_common.screen import F, Screen, ScreenContext, Sheet, screen

from erp.lookups import fill_help

from ...da.models import DaItem
from .. import matout_services as ms
from ..models import PjMatOut, PjMatOutRow, PjProject

COND = [
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", default="my_biz_unit"),
    F("out_date_from", "출고일(시작)", "date"),
    F("out_date_to", "출고일(끝)", "date"),
    F("out_kind_cd", "출고구분", "code", major="7011"),
    F("pjt_seq", "프로젝트", "help", help="pjt"),
    F("pjt_no", "프로젝트번호"),
    F("unit_seq", "호기번호", "help", help="pj_unit", help_ctx=["pjt_seq"]),
    F("item_name", "자재명"),
    F("wh_seq", "창고", "help", help="wh"),
]
COLS = [
    F("out_date", "출고일", "date", readonly=True, width=90),
    F("out_no", "출고번호", readonly=True, width=130),
    F("out_kind_cd", "출고구분", "code", major="7011", readonly=True, width=90),
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True, width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_seq", "호기품명", "help", help="pj_unit", readonly=True, width=130),
    F("unit_cd", "호기품번", readonly=True, width=120),
    F("wbs_nm", "WBS명", readonly=True, width=140),
    F("item_seq", "자재명", "help", help="item", readonly=True, width=180),
    F("item_no", "자재번호", readonly=True, width=120),
    F("wh_seq", "창고", "help", help="wh", readonly=True, width=110),
    F("qty", "수량", "qty", readonly=True, width=90),
    F("out_price", "출고단가", "price", readonly=True, amount=True, width=90),
    F("out_amt", "출고금액", "amount", readonly=True, amount=True, width=100),
    F("ret_qty", "반품수량", "qty", readonly=True, width=80),
    F("out_seq", "출고", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
]


@screen("FrmWPJMatOutList")
class MatOutListScreen(Screen):
    name = "프로젝트자재출고조회"
    kind = "조회"
    cond = COND
    sheets = [Sheet(id="list", label="출고", key=["out_seq", "serl"], columns=COLS, editable=False, row_add=False, row_delete=False,
                    total_row=True)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = (select(PjMatOut, PjMatOutRow).join(PjMatOutRow, PjMatOutRow.out_seq == PjMatOut.out_seq)
             .order_by(PjMatOut.out_date.desc(), PjMatOut.out_no.desc(), PjMatOutRow.serl))
        if (vis := ms.project_visible(s, ctx.user, PjMatOutRow.pjt_seq)) is not None:
            q = q.where(vis)
        if cond.get("biz_unit_seq"):
            q = q.where(PjMatOut.biz_unit_seq == int(cond["biz_unit_seq"]))
        if cond.get("out_date_from"):
            q = q.where(PjMatOut.out_date >= cond["out_date_from"])
        if cond.get("out_date_to"):
            q = q.where(PjMatOut.out_date <= cond["out_date_to"])
        if cond.get("out_kind_cd"):
            q = q.where(PjMatOut.out_kind_cd == cond["out_kind_cd"])
        for f in ("pjt_seq", "unit_seq", "wh_seq"):
            if cond.get(f):
                q = q.where(getattr(PjMatOutRow, f) == int(cond[f]))
        if cond.get("pjt_no"):
            q = q.where(PjMatOutRow.pjt_seq.in_(select(PjProject.pjt_seq).where(
                PjProject.pjt_no.like(cond["pjt_no"].strip().replace("%", "") + "%"), PjProject.is_current == True)))  # noqa: E712
        if cond.get("item_name"):
            q = q.where(PjMatOutRow.item_seq.in_(select(DaItem.item_seq).where(DaItem.item_name.contains(cond["item_name"].strip()))))
        ret_kind = code("7011", "프로젝트반품", session=s)
        rows: list[dict] = []
        for hdr, r in s.execute(q):
            d = {c.name: getattr(r, c.name, None) for c in COLS}
            d.update(out_date=hdr.out_date, out_no=hdr.out_no, out_kind_cd=hdr.out_kind_cd)
            d["ret_qty"] = Decimal(str(s.scalar(select(func.coalesce(func.sum(PjMatOutRow.qty), 0)).join(
                PjMatOut, PjMatOut.out_seq == PjMatOutRow.out_seq).where(
                PjMatOut.out_kind_cd == ret_kind, PjMatOutRow.from_kind == "PJOUT", PjMatOutRow.from_seq == r.out_seq,
                PjMatOutRow.from_serl == r.serl)) or 0))
            rows.append(d)
        ms.decorate_rows(s, rows)
        fill_help(s, rows, "item_seq", "item")
        total = {"item_no": "합계", "qty": sum((Decimal(str(r["qty"] or 0)) for r in rows), Decimal(0)),
                 "ret_qty": sum((r["ret_qty"] for r in rows), Decimal(0)),
                 "out_amt": sum((int(r["out_amt"] or 0) for r in rows), 0)}
        return {"head": None, "sheets": {"list": {"rows": rows, "total": total}}}
