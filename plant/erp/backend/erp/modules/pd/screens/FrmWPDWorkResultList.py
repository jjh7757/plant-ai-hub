"""작업실적조회 (ERP 04 5.4.2절, 7.5절) — 조회 화면. 취소되지 않은 작업실적을 조건에 맞게 보인다(첫 행 합계).

- 열은 작업실적입력의 열에서 고른 것이다. 프로젝트 데이터 권한(7.1절)이 없는 프로젝트의 실적은 빠진다. 워크센터·사업단위 코드권한은 2차다(8.3절).
- Jump [작업실적입력]: 고른 실적의 사업단위·작업일·생산부서로 작업실적입력을 조회 조건으로 연다. 행을 두 번 눌러도 같다.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common.errors import Conflict
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from ...da.models import DaItem
from .. import req_services
from .. import result_services as rs
from ..models import PdWorkorder, PdWorkResult

COLS = [
    F("result_seq", "실적", "int", hidden=True),
    F("work_date", "작업일", "date", readonly=True, width=100),
    F("result_no", "실적번호", readonly=True, width=130),
    F("wo_no", "작업지시번호", readonly=True, width=120),
    F("wc_seq", "워크센터", "help", help="wc", readonly=True, width=120),
    F("proc_seq", "공정", "help", help="proc", readonly=True, width=100),
    F("routing_seq", "공정차수", "help", help="routing", readonly=True, width=110),
    F("item_nm", "제품명", readonly=True, width=160),
    F("item_no", "제품번호", readonly=True, width=120),
    F("prod_qty", "생산수량", "qty", readonly=True, width=90),
    F("good_qty", "양품수량", "qty", readonly=True, width=90),
    F("bad_qty", "불량수량", "qty", readonly=True, width=90),
    F("work_min", "작업시간(분)", "int", readonly=True, width=90),
    F("worker_cnt", "작업인원", "int", readonly=True, width=70),
    F("labor_hr", "작업공수", "qty", readonly=True, width=80),
    F("rep_emp_seq", "대표작업자", "help", help="emp", readonly=True, width=110),
    F("lot_no", "LotNo", readonly=True, width=130),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_nm", "호기품명", readonly=True, width=120),
    F("wbs_name", "WBS", readonly=True, width=120),
    F("source", "원천", "code", major="6013", readonly=True, width=60),
    F("in_status", "입고상태", "code", major="6015", readonly=True, width=80),
    F("biz_unit_seq", "사업단위", "int", hidden=True),
    F("result_dept_seq", "생산부서", "int", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("unit_seq", "호기", "int", hidden=True),
    F("wbs_key", "WBS키", hidden=True),
    F("wo_seq", "작업지시", "int", hidden=True),
    F("item_seq", "제품", "int", hidden=True),
]


@screen("FrmWPDWorkResultList")
class WorkResultListScreen(Screen):
    name = "작업실적조회"
    kind = "조회"
    cond = [
        F("work_date_from", "작업일(부터)", "date", default="this_month"), F("work_date_to", "작업일(까지)", "date"),
        F("prod_dept_seq", "생산부서", "help", help="dept"), F("wc_seq", "워크센터", "help", help="wc"),
        F("proc_seq", "공정", "help", help="proc"), F("wo_no", "작업지시번호"),
        F("item_name", "제품명"), F("item_no", "제품번호"),
        F("pjt_seq", "프로젝트", "help", help="pjt"), F("unit_seq", "호기", "help", help="pj_unit", help_ctx=["pjt_seq"]),
        F("source", "원천", "code", major="6013"),
    ]
    sheets = [Sheet(id="list", label="작업실적", key=["result_seq"], columns=COLS, editable=False, row_add=False, row_delete=False,
                    total_row=True, dblclick_jump="to_input")]
    jumps = [Jump(id="to_input", label="작업실적입력", target="FrmWPDWorkResult", **{"from": "list"})]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = (select(PdWorkResult, PdWorkorder, DaItem)
             .join(PdWorkorder, PdWorkorder.wo_seq == PdWorkResult.wo_seq)
             .join(DaItem, DaItem.item_seq == PdWorkResult.item_seq)
             .where(PdWorkResult.is_canceled == False)  # noqa: E712
             .order_by(PdWorkResult.work_date, PdWorkResult.result_no))
        if cond.get("work_date_from"):
            q = q.where(PdWorkResult.work_date >= cond["work_date_from"])
        if cond.get("work_date_to"):
            q = q.where(PdWorkResult.work_date <= cond["work_date_to"])
        for f, col in (("prod_dept_seq", PdWorkResult.result_dept_seq), ("wc_seq", PdWorkResult.wc_seq), ("proc_seq", PdWorkResult.proc_seq),
                       ("pjt_seq", PdWorkResult.pjt_seq), ("unit_seq", PdWorkResult.unit_seq), ("source", PdWorkResult.source)):
            if cond.get(f):
                q = q.where(col == cond[f])
        if cond.get("wo_no"):
            q = q.where(PdWorkorder.wo_no.contains(cond["wo_no"]))
        if cond.get("item_name"):
            q = q.where(DaItem.item_name.contains(cond["item_name"]))
        if cond.get("item_no"):
            q = q.where(DaItem.item_no.contains(cond["item_no"]))
        if (vis := req_services.project_visible(s, ctx.user, PdWorkResult.pjt_seq)) is not None:
            q = q.where(vis)
        rows, total = [], {k: Decimal(0) for k in ("prod_qty", "good_qty", "bad_qty", "work_min", "labor_hr")}
        for res, wo, _item in s.execute(q):
            row = {c.name: getattr(res, c.name, None) for c in COLS if hasattr(res, c.name)}
            row["wo_no"] = wo.wo_no
            rows.append(row)
            for k in total:
                total[k] += Decimal(str(getattr(res, k) or 0))
        rs.fill_result_rows(s, rows)
        return {"head": None, "sheets": {"list": {"rows": rows, "total": {
            "work_date": f"합계 {len(rows)}건", **{k: (int(v) if k == "work_min" else v) for k, v in total.items()}}}}}

    def jump_to_input(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """고른 실적의 사업단위·생산부서·작업일(·워크센터)로 작업실적입력을 조회 조건으로 연다. 조회 조건이 하나뿐이라 첫 행을 쓴다."""
        if not rows or not rows[0].get("result_seq"):
            raise Conflict("실적을 먼저 고르십시오.")
        r = rows[0]
        return {"program_id": "FrmWPDWorkResult",
                "cond": {"biz_unit_seq": r.get("biz_unit_seq"), "prod_dept_seq": r.get("result_dept_seq"), "work_date": r.get("work_date")}}
