"""프로젝트구매납품품목조회 (ERP 03 5.12절) — 납품 행 단위 조회와 입고로 가는 Jump.

- 조회조건: 사업단위*, 납품일*(기간), 납품번호, 구매거래처, 납품부서, 납품담당자, 검사구분, 입고진행상태(기본 `미입고`), 프로젝트, 프로젝트번호, 품명.
  프로젝트 구매납품(`PJT`)만 나오고 권한 없는 프로젝트의 행은 뺀다(8.1절).
- 첫 행은 합계(납품수량·입고수량·미입고수량·금액). 미입고수량 = 납품수량 − 입고수량 − 불합격수량. 검사결과는 수입검사 합격·불합격수량이다
  (무검사 행은 비고, 미검사인데 검사 전이면 `검사 전`).
- Jump [프로젝트구매입고입력]: 입고로 넘길 수 있는 행(무검사의 미입고 행, 수입검사가 끝난 합격수량이 남은 미검사 행)만, 같은 구매거래처 행끼리만
  넘긴다(5.12절 규칙, `in_services.init_in_from_delv`).
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code
from plant_common.screen import F, Jump, Option, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help  # noqa: F401
from ...da.models import DaItem
from ...pj.models import PjProject
from .. import doc_common as dc
from .. import in_services as ins
from ..models import PuDelv, PuDelvRow
from ..req_services import DOC_PJT, fill_item_rows, project_visible

INSP = [Option(value="무검사", label="무검사"), Option(value="미검사", label="미검사"), Option(value="전체", label="전체")]
PROGRESS = [Option(value="미입고", label="미입고"), Option(value="입고완료", label="입고완료"), Option(value="전체", label="전체")]
COLS = [
    F("delv_seq", "구매납품", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("delv_date", "납품일", "date", readonly=True, width=100),
    F("delv_no", "납품번호", readonly=True, width=170),
    F("cust_seq", "구매거래처", "help", help="cust", readonly=True, width=150),
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True, width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_seq", "호기품명", "help", help="pj_unit", readonly=True, width=130),
    F("item_seq", "품명", "help", help="item", readonly=True, width=180),
    F("item_no", "품번", readonly=True, width=120),
    F("spec", "규격", readonly=True, width=140),
    F("delv_qty", "납품수량", "qty", readonly=True, width=100),
    F("in_qty", "입고수량", "qty", readonly=True, width=100),
    F("uin_qty", "미입고수량", "qty", readonly=True, width=100),
    F("price", "단가", "price", readonly=True, amount=True, width=110),
    F("amt", "금액", "price", readonly=True, amount=True, width=120),
    F("wh_seq", "창고", "help", help="wh", readonly=True, width=110),
    F("insp_kind", "검사구분", "code", major="6030", readonly=True, width=80),
    F("insp_result", "검사결과", readonly=True, width=150),
    F("in_progress", "진행상태", "code", major="5007", readonly=True, width=80),
]


@screen("FrmWPUPjtDelvList")
class PjtDelvListScreen(Screen):
    name = "프로젝트구매납품품목조회"
    kind = "조회"
    cond = [
        F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
        F("delv_date_from", "납품일(부터)", "date", required=True, default="this_month"),
        F("delv_date_to", "납품일(까지)", "date", required=True, default="this_month"),
        F("delv_no", "납품번호"),
        F("cust_seq", "구매거래처", "help", help="cust"),
        F("dept_seq", "납품부서", "help", help="dept"),
        F("emp_seq", "납품담당자", "help", help="emp"),
        F("insp_kind", "검사구분", "select", options=INSP),
        F("in_progress", "입고진행상태", "select", options=PROGRESS, default="미입고"),
        F("pjt_seq", "프로젝트", "help", help="pjt"),
        F("pjt_no", "프로젝트번호"),
        F("item_name", "품명"),
    ]
    jumps = [Jump(id="to_in", label="프로젝트구매입고입력", target="FrmWPUPjtIn", **{"from": "list"})]
    sheets = [Sheet(id="list", label="구매납품 품목", key=["delv_seq", "serl"], columns=COLS, row_add=False, row_delete=False,
                    total_row=True)]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = (select(PuDelvRow, PuDelv).join(PuDelv, PuDelv.delv_seq == PuDelvRow.delv_seq).join(DaItem, DaItem.item_seq == PuDelvRow.item_seq)
             .where(PuDelv.doc_kind == DOC_PJT, PuDelv.biz_unit_seq == cond["biz_unit_seq"], PuDelv.delv_date >= cond["delv_date_from"],
                    PuDelv.delv_date <= cond["delv_date_to"])
             .order_by(PuDelv.delv_date, PuDelv.delv_no, PuDelvRow.serl))
        for f, col in (("cust_seq", PuDelv.cust_seq), ("dept_seq", PuDelv.dept_seq), ("emp_seq", PuDelv.emp_seq), ("pjt_seq", PuDelvRow.pjt_seq)):
            if cond.get(f):
                q = q.where(col == cond[f])
        if cond.get("delv_no"):
            q = q.where(PuDelv.delv_no.contains(cond["delv_no"]))
        if cond.get("item_name"):
            q = q.where(DaItem.item_name.contains(cond["item_name"]))
        if cond.get("pjt_no"):
            q = q.where(PuDelvRow.pjt_seq.in_(select(PjProject.pjt_seq).where(PjProject.is_current == True,  # noqa: E712
                                                                              PjProject.pjt_no.contains(cond["pjt_no"]))))
        if cond.get("insp_kind") in ("무검사", "미검사"):
            q = q.where(PuDelvRow.insp_kind == code("6030", cond["insp_kind"], session=s))
        ist = cond.get("in_progress") or "미입고"
        if ist in ("미입고", "입고완료"):
            q = q.where(PuDelvRow.in_progress == code("5007", ist, session=s))
        if (vis := project_visible(s, ctx.user, PuDelvRow.pjt_seq)) is not None:
            q = q.where(vis)
        uninspected = code("6030", "미검사", session=s)
        rows = []
        for d, dv in s.execute(q):
            r = {c.name: getattr(d, c.name, None) for c in COLS}
            r.update({"delv_date": dv.delv_date, "delv_no": dv.delv_no, "cust_seq": dv.cust_seq,
                      "uin_qty": max(Decimal(d.delv_qty) - Decimal(d.in_qty or 0) - Decimal(d.fail_qty or 0), Decimal(0))})
            if d.insp_kind == uninspected:
                done = Decimal(d.pass_qty or 0) + Decimal(d.fail_qty or 0) > 0
                r["insp_result"] = f"합격 {dc.fmt_dec(d.pass_qty)} / 불합격 {dc.fmt_dec(d.fail_qty)}" if done else "검사 전"
            rows.append(r)
        fill_item_rows(s, rows)
        fill_help(s, rows, "wh_seq", "wh")
        total = {k: sum((Decimal(x[k] or 0) for x in rows), Decimal(0)) for k in ("delv_qty", "in_qty", "uin_qty", "amt")}
        return {"head": None, "sheets": {"list": {"rows": rows, "total": total}}}

    # ---------- Jump ----------
    def jump_to_in(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        from plant_common.errors import NotFound

        keys = [(int(x["delv_seq"]), int(x["serl"])) for x in rows if x.get("delv_seq") and x.get("serl")]
        if not keys:
            raise NotFound("입고로 넘길 행을 고르십시오.")
        return {"init": ins.init_in_from_delv(ctx.session, ctx.user, keys)}
