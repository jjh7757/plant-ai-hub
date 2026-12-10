"""03-09 자재투입조회 (MES 03 5.21절, 6.7절 `mt_input`, 7.16절, 8.3절) — 조회 화면. 투입된 자재를 작업지시별·자재별로 본다.

- 조회조건: 공장★, 투입일(기간), 보기★(작업지시별·자재별), 프로젝트, 호기, 작업지시번호, 실적번호, 품명(자재), LotNo, 용해번호, 투입구분(`3515`),
  상태(`3516`, 기본 투입). 보기에 맞는 시트(작업지시별 / 자재별)만 채우고 다른 시트는 비어 있다.
- 취소된 투입은 상태 `취소`로 남고 기본 조회(상태 = 투입)에서 빠진다. 생산 Lot 투입 행은 그 생산 Lot의 생산계획으로 링크된다(Jump [생산Lot조회], 03-10).
- 03-01 [자재투입조회] Jump는 `{plant_seq, result_no, view}`로 연다.
- 데이터 권한(8.3절): 읽기 공장, 그 투입의 출고 통지 등급이 조회자의 열람 상한 이하인 것만. 합계 줄의 `hidden_rows`가 보이지 않는 행 수다.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

from sqlalchemy import func, select

from plant_common.errors import Invalid
from plant_common.screen import F, Jump, Option, Screen, ScreenContext, Sheet, Tab, screen

from ...md.models import MdItem, MdProc
from ...pp.models import PpResult
from ...sy import services as _sy
from ...wo.models import WoPlan, WoWorkorder
from .. import input_services as mi
from ..models import MtInput, MtIssue, MtProdLot
from ._common import like, need_read_plant, plant_cond, scope_of

LIMIT = 3000
VIEWS = ["작업지시별", "자재별"]
DEFAULT_STATUS = "3516001"  # 투입

WO_COLS = [
    F("input_seq", "투입", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    F("pjt_no", "프로젝트번호", readonly=True, width=120),
    F("unit_name", "호기품명", readonly=True, width=140),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("proc_name", "공정", readonly=True, width=90),
    F("wo_item_name", "제품명", readonly=True, width=140),
    F("result_no", "실적번호", readonly=True, width=130),
    F("input_kind", "투입구분", "code", major="3515", readonly=True, width=70),
    F("item_name", "자재명", readonly=True, width=140),
    F("item_no", "자재번호", readonly=True, width=120),
    F("spec", "규격", readonly=True, width=160),
    F("lot_no", "LotNo", readonly=True, width=110),
    F("heat_no", "용해번호", readonly=True, width=100),
    F("mill_cert_no", "자재성적서번호", readonly=True, width=130),
    F("tag_no", "식별표", readonly=True, width=130),
    F("piece_no", "피스", readonly=True, width=150),
    F("qty", "투입수량", "qty", readonly=True, width=80),
    F("unit_cd", "단위", readonly=True, width=50),
    F("input_at", "투입일시", "datetime", readonly=True, width=140),
    F("input_by_name", "투입한 사람", readonly=True, width=90),
    F("status", "상태", "code", major="3516", readonly=True, width=60),
    F("send_state_name", "송신 상태", readonly=True, width=80),
    F("prod_lot_no", "생산 LotNo", "text", hidden=True),
]
ITEM_COLS = [
    F("input_seq", "투입", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    F("item_name", "자재명", readonly=True, width=140),
    F("item_no", "자재번호", readonly=True, width=120),
    F("lot_no", "LotNo", readonly=True, width=110),
    F("heat_no", "용해번호", readonly=True, width=100),
    F("tag_no", "식별표", readonly=True, width=130),
    F("piece_no", "피스", readonly=True, width=150),
    F("qty", "투입수량", "qty", readonly=True, width=80),
    F("unit_cd", "단위", readonly=True, width=50),
    F("erp_wo_no", "투입된 작업지시번호", readonly=True, width=120),
    F("wo_item_name", "투입된 품명", readonly=True, width=140),
    F("pjt_no", "투입된 프로젝트번호", readonly=True, width=120),
    F("unit_no", "투입된 호기", readonly=True, width=80),
    F("result_no", "실적번호", readonly=True, width=130),
    F("input_at", "투입일시", "datetime", readonly=True, width=140),
    F("prod_lot_no", "생산 LotNo", "text", hidden=True),
]


@screen("03-09")
class InputQueryScreen(Screen):
    module = "mt"
    name = "자재투입조회"
    kind = "조회"
    cond = [
        plant_cond(),
        F("input_from", "투입일(부터)", "date"), F("input_to", "투입일(까지)", "date"),
        F("view", "보기", "select", required=True, options=[Option(value=v, label=v) for v in VIEWS], default="작업지시별"),
        F("pjt_no", "프로젝트"), F("unit_no", "호기"), F("erp_wo_no", "작업지시번호"), F("result_no", "실적번호"),
        F("item_name", "품명"), F("lot_no", "LotNo"), F("heat_no", "용해번호"),
        F("input_kind", "투입구분", "code", major="3515"),
        F("status", "상태", "multi", major="3516", default=DEFAULT_STATUS),
    ]
    sheets = [
        Sheet(id="by_wo", label="작업지시별", key=["input_seq"], columns=WO_COLS, editable=False, row_add=False, row_delete=False, total_row=True),
        Sheet(id="by_item", label="자재별", key=["input_seq"], columns=ITEM_COLS, editable=False, row_add=False, row_delete=False, total_row=True),
    ]
    tabs = [Tab(id="by_wo", label="작업지시별", blocks=["by_wo"]), Tab(id="by_item", label="자재별", blocks=["by_item"])]
    jumps = [
        Jump(id="to_results", label="공정실적조회", target="03-01", from_="by_wo"),
        Jump(id="to_pieces", label="절단피스조회", target="03-08", from_="by_wo"),
        Jump(id="to_lot", label="생산Lot조회", target="03-10", from_="by_wo"),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        plant = cond.get("plant_seq")
        if plant is None:
            raise Invalid("공장을 고르십시오.")
        need_read_plant(ctx, plant)
        view = cond.get("view") or "작업지시별"
        if view not in VIEWS:
            raise Invalid("보기는 작업지시별·자재별 중 하나입니다.")
        sc = scope_of(ctx)
        q = select(MtInput).where(MtInput.plant_seq == plant)
        if cond.get("input_from"):
            q = q.where(MtInput.input_at >= datetime.combine(cond["input_from"], time.min))
        if cond.get("input_to"):
            q = q.where(MtInput.input_at < datetime.combine(cond["input_to"] + timedelta(days=1), time.min))
        for col in ("pjt_no", "unit_no"):
            if cond.get(col):
                q = q.where(getattr(MtInput, col).like(like(cond[col])))
        if cond.get("erp_wo_no"):
            q = q.where(MtInput.wo_seq.in_(select(WoWorkorder.wo_seq).where(WoWorkorder.erp_wo_no.like(like(cond["erp_wo_no"])))))
        if cond.get("result_no"):
            q = q.where(MtInput.result_seq.in_(select(PpResult.result_seq).where(PpResult.result_no.like(like(cond["result_no"])))))
        if cond.get("item_name"):
            q = q.where(MtInput.item_seq.in_(select(MdItem.item_seq).where(MdItem.item_name.like(like(cond["item_name"])))))
        if cond.get("lot_no"):
            q = q.where(MtInput.lot_no.like(like(cond["lot_no"])))
        if cond.get("heat_no"):
            q = q.where(MtInput.heat_no.like(like(cond["heat_no"])))
        if cond.get("input_kind"):
            q = q.where(MtInput.input_kind == cond["input_kind"])
        statuses = [x.strip() for x in str(cond.get("status") or DEFAULT_STATUS).split(",") if x.strip()]
        q = q.where(MtInput.status.in_(statuses))
        total = int(s.scalar(select(func.count()).select_from(q.subquery())) or 0)
        vis = q.where(MtInput.issue_seq.in_(select(MtIssue.issue_seq).where(MtIssue.sec_grade.in_(sc.grades or ["-"]))))
        hidden = total - int(s.scalar(select(func.count()).select_from(vis.subquery())) or 0)
        rows = mi.input_rows(s, vis.order_by(MtInput.input_at.desc(), MtInput.input_seq.desc()).limit(LIMIT))
        self._decorate(s, rows)
        sums = {"qty": sum((r["qty"] for r in rows), 0), "row_count": len(rows), "hidden_rows": hidden}
        if view == "작업지시별":
            sheets = {"by_wo": {"rows": rows, "total": {"result_no": f"합계 {len(rows)}건", **sums}}, "by_item": {"rows": []}}
        else:
            sheets = {"by_wo": {"rows": []}, "by_item": {"rows": rows, "total": {"item_name": f"합계 {len(rows)}건", **sums}}}
        return {"head": None, "sheets": sheets}

    def _decorate(self, s, rows: list[dict]) -> None:
        wos = {w.wo_seq: w for w in s.scalars(select(WoWorkorder).where(WoWorkorder.wo_seq.in_({r["wo_seq"] for r in rows} or {-1})))}
        plans = {p.plan_seq: p for p in s.scalars(select(WoPlan).where(WoPlan.plan_seq.in_({w.plan_seq for w in wos.values()} or {-1})))}
        procs = {p.proc_seq: p.proc_name for p in s.scalars(select(MdProc).where(MdProc.proc_seq.in_({w.proc_seq for w in wos.values()} or {-1})))}
        items = {i.item_seq: i.item_name for i in s.scalars(select(MdItem).where(MdItem.item_seq.in_({w.item_seq for w in wos.values()} or {-1})))}
        for r in rows:
            w = wos.get(r["wo_seq"])
            pl = plans.get(w.plan_seq) if w else None
            r.update(plant_seq=w.plant_seq if w else None, erp_wo_no=w.erp_wo_no if w else None, pjt_no=w.pjt_no if w else None,
                     unit_no=w.unit_no if w else None, unit_name=pl.unit_name if pl else None, proc_name=procs.get(w.proc_seq) if w else None,
                     wo_item_name=items.get(w.item_seq) if w else None)

    # ------------------------------------------------------------ Jump
    def _first(self, rows: list[dict]) -> dict:
        if not rows:
            raise Invalid("투입 행을 먼저 고르십시오.")
        return rows[0]

    def jump_to_results(self, ctx, rows):
        r = self._first(rows)
        return {"program_id": "03-01", "cond": {"plant_seq": r.get("plant_seq"), "erp_wo_no": r.get("erp_wo_no")}}

    def jump_to_pieces(self, ctx, rows):
        r = self._first(rows)
        return {"program_id": "03-08", "cond": {"plant_seq": r.get("plant_seq"), "input_wo_no": r.get("erp_wo_no")}}

    def jump_to_lot(self, ctx, rows):
        r = next((x for x in rows if x.get("prod_lot_no")), None)
        if r is None:
            raise Invalid("생산 Lot 투입 행을 고르십시오.")
        return {"program_id": "03-10", "cond": {"plant_seq": r.get("plant_seq"), "prod_lot_no": r["prod_lot_no"]}}
