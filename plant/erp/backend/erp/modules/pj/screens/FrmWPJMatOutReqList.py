"""프로젝트자재출고요청조회 (ERP 02 5.7절 S38) — 조회 화면. 출고요청 행의 출고 진행을 보고 출고로 넘긴다.

- 미출고수량 = 요청수량 − 출고수량(중단된 행은 0으로 보이지 않고 그대로 보이며 `중단`이 켜진다). 진행상태는 미진행·진행중·완료(4.4절).
- 권한 있는 프로젝트의 행만 나온다(8.3절). 출고요청만 나온다(반품요청은 S41, 2차).
- Jump [프로젝트자재출고]: 고른 행(중단·완료가 아닌 것)을 출고 새 문서로 넘긴다. 수량 = 요청수량 − 출고수량.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common.errors import Conflict
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from .. import matout_services as ms
from ..models import PjMatOutReq, PjMatOutReqRow, PjProject

COND = [
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", default="my_biz_unit"),
    F("req_date_from", "요청일(시작)", "date"),
    F("req_date_to", "요청일(끝)", "date"),
    F("req_dept_seq", "요청부서", "help", help="dept"),
    F("req_emp_seq", "요청자", "help", help="emp"),
    F("type_seq", "프로젝트유형", "help", help="pj_type"),
    F("pjt_seq", "프로젝트", "help", help="pjt"),
    F("item_name", "자재명"),
    F("item_no", "자재번호"),
    F("progress_cd", "진행상태", "code", major="1019"),
]
COLS = [
    F("is_stopped", "중단", "check", readonly=True, width=50),
    F("req_date", "요청일", "date", readonly=True, width=90),
    F("req_no", "요청번호", readonly=True, width=130),
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True, width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_seq", "호기번호", "help", help="pj_unit", readonly=True, width=130),
    F("item_seq", "자재번호", "help", help="item", readonly=True, width=140),
    F("item_nm", "자재명", readonly=True, width=180),
    F("req_qty", "요청수량", "qty", readonly=True, width=90),
    F("done_qty", "출고수량", "qty", readonly=True, width=90),
    F("undone_qty", "미출고수량", "qty", readonly=True, width=90),
    F("progress_cd", "진행상태", "code", major="1019", readonly=True, width=70),
    F("req_seq", "출고요청", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
]


@screen("FrmWPJMatOutReqList")
class MatOutReqListScreen(Screen):
    name = "프로젝트자재출고요청조회"
    kind = "조회"
    cond = COND
    sheets = [Sheet(id="list", label="출고요청", key=["req_seq", "serl"], columns=COLS, editable=False, row_add=False, row_delete=False)]
    jumps = [Jump(id="to_out", label="프로젝트자재출고", target="FrmWPJMatOut", **{"from": "list"})]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        from ...da.models import DaItem

        s = ctx.session
        q = (select(PjMatOutReq, PjMatOutReqRow).join(PjMatOutReqRow, PjMatOutReqRow.req_seq == PjMatOutReq.req_seq)
             .where(PjMatOutReq.req_kind == ms.REQ_KIND_OUT)
             .order_by(PjMatOutReq.req_date.desc(), PjMatOutReq.req_no.desc(), PjMatOutReqRow.serl))
        if (vis := ms.project_visible(s, ctx.user, PjMatOutReqRow.pjt_seq)) is not None:
            q = q.where(vis)
        for f, col in (("biz_unit_seq", PjMatOutReq.biz_unit_seq), ("req_dept_seq", PjMatOutReq.req_dept_seq),
                       ("req_emp_seq", PjMatOutReq.req_emp_seq), ("pjt_seq", PjMatOutReqRow.pjt_seq),
                       ("progress_cd", PjMatOutReqRow.progress_cd)):
            if cond.get(f):
                q = q.where(col == (int(cond[f]) if f != "progress_cd" else cond[f]))
        if cond.get("req_date_from"):
            q = q.where(PjMatOutReq.req_date >= cond["req_date_from"])
        if cond.get("req_date_to"):
            q = q.where(PjMatOutReq.req_date <= cond["req_date_to"])
        if cond.get("type_seq"):
            q = q.where(PjMatOutReqRow.pjt_seq.in_(select(PjProject.pjt_seq).where(PjProject.type_seq == int(cond["type_seq"]),
                                                                                   PjProject.is_current == True)))  # noqa: E712
        name, no = (cond.get("item_name") or "").strip(), (cond.get("item_no") or "").strip()
        if name or no:
            iq = select(DaItem.item_seq)
            if name:
                iq = iq.where(DaItem.item_name.contains(name))
            if no:
                iq = iq.where(DaItem.item_no.contains(no))
            q = q.where(PjMatOutReqRow.item_seq.in_(iq))
        rows: list[dict] = []
        for hdr, r in s.execute(q):
            d = {c.name: getattr(r, c.name, None) for c in COLS}
            d.update(req_date=hdr.req_date, req_no=hdr.req_no,
                     undone_qty=max(Decimal(str(r.req_qty or 0)) - Decimal(str(r.done_qty or 0)), Decimal(0)))
            rows.append(d)
        ms.decorate_rows(s, rows)
        return {"head": None, "sheets": {"list": {"rows": rows}}}

    def jump_to_out(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        keys = [(int(x["req_seq"]), int(x["serl"])) for x in rows if x.get("req_seq") and x.get("serl")]
        if not keys:
            raise Conflict("출고로 넘길 요청 행을 고르십시오.")
        return {"init": ms.init_out_from_req(ctx.session, ctx.user, keys)}
