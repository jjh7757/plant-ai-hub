"""작업실적불량수량조회 (ERP 04 5.4.7절, 7.8절, 5.4.8절) — 조회 화면. 불량수량이 있는 작업실적과 재작업지시 현황을 보인다.

- 불량수량 > 0인 취소되지 않은 실적이 나온다(MES가 불량으로 공정을 끝낸 실적 포함, 7.8절).
- **재작업지시수량·잔량**(설계서가 계산식을 정하지 않아 정했다): 같은 원작업지시(`pd_workorder.orig_wo_seq`)로 부른 재작업 작업지시 가운데 부적합 없이 불량 실적에서 만든 것
  (`ncr_seq`가 비어 있는 것)의 지시수량을 그 작업지시의 불량 실적에 작업일·실적번호 순으로 채워 준다. 재작업은 공정마다 작업지시가 하나씩 생기고 수량이 같으므로
  그 가운데 가장 큰 지시수량을 한 번의 재작업 수량으로 본다. 잔량 = 불량수량 − 배정된 재작업지시수량.
- 관련 부적합번호: 그 실적의 작업지시(결함을 만든 작업지시)에 걸린 부적합(`qc_ncr.wo_seq`). 둘 이상이면 쉼표로 잇는다.
- ☐재작업지시 미생성만: 잔량이 남은 행만.
- Jump [재작업지시]: 고른 실적(작업지시 하나의 것만)으로 재작업지시(`FrmWPDRework`, 5.4.8절 — 다음 묶음)를 연다. 잔량이 없는 행은 막는다.
  `init` 머리: `orig_wo_seq`, `orig_wo_no`, `src_result_seq`(불량 실적), `item_seq`, `pjt_seq`, `unit_seq`, `wbs_key`, `bad_qty`, `rest_qty`(잔량). 시트는 비워 두며
  기본 공정(원작업지시 공정과 그 뒤의 검사 공정)과 `ncr`는 받는 화면이 채운다.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ...da.models import DaItem
from ...qc.models import QcNcr
from .. import req_services
from ..models import PdWorkorder, PdWorkResult

COLS = [
    F("result_seq", "실적", "int", hidden=True),
    F("work_date", "작업일", "date", readonly=True, width=100),
    F("result_no", "실적번호", readonly=True, width=130),
    F("wo_no", "작업지시번호", readonly=True, width=120),
    F("proc_seq", "공정", "help", help="proc", readonly=True, width=100),
    F("item_nm", "제품명", readonly=True, width=160),
    F("bad_qty", "불량수량", "qty", readonly=True, width=90),
    F("defect_type_seq", "불량유형", "help", help="defect_type", readonly=True, width=110),
    F("rework_qty", "재작업지시수량", "qty", readonly=True, width=100),
    F("rest_qty", "잔량", "qty", readonly=True, width=90),
    F("ncr_nos", "관련 부적합번호", readonly=True, width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_nm", "호기품명", readonly=True, width=120),
    F("wo_seq", "작업지시", "int", hidden=True),
    F("item_seq", "제품", "int", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("unit_seq", "호기", "int", hidden=True),
    F("wbs_key", "WBS키", hidden=True),
]


@screen("FrmWPDBadQtyList")
class BadQtyListScreen(Screen):
    name = "작업실적불량수량조회"
    kind = "조회"
    cond = [
        F("work_date_from", "작업일(부터)", "date", default="this_month"), F("work_date_to", "작업일(까지)", "date"),
        F("wc_seq", "워크센터", "help", help="wc"), F("proc_seq", "공정", "help", help="proc"),
        F("pjt_seq", "프로젝트", "help", help="pjt"), F("unit_seq", "호기", "help", help="pj_unit", help_ctx=["pjt_seq"]),
        F("defect_type_seq", "불량유형", "help", help="defect_type"),
        F("no_rework_only", "재작업지시 미생성만", "check"),
    ]
    sheets = [Sheet(id="list", label="불량 실적", key=["result_seq"], columns=COLS, editable=False, row_add=False, row_delete=False)]
    jumps = [Jump(id="to_rework", label="재작업지시", target="FrmWPDRework", **{"from": "list"})]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = (select(PdWorkResult, PdWorkorder, DaItem)
             .join(PdWorkorder, PdWorkorder.wo_seq == PdWorkResult.wo_seq)
             .join(DaItem, DaItem.item_seq == PdWorkResult.item_seq)
             .where(PdWorkResult.is_canceled == False, PdWorkResult.bad_qty > 0)  # noqa: E712
             .order_by(PdWorkResult.work_date, PdWorkResult.result_no))
        if cond.get("work_date_from"):
            q = q.where(PdWorkResult.work_date >= cond["work_date_from"])
        if cond.get("work_date_to"):
            q = q.where(PdWorkResult.work_date <= cond["work_date_to"])
        for f, col in (("wc_seq", PdWorkResult.wc_seq), ("proc_seq", PdWorkResult.proc_seq), ("pjt_seq", PdWorkResult.pjt_seq),
                       ("unit_seq", PdWorkResult.unit_seq), ("defect_type_seq", PdWorkResult.defect_type_seq)):
            if cond.get(f):
                q = q.where(col == cond[f])
        if (vis := req_services.project_visible(s, ctx.user, PdWorkResult.pjt_seq)) is not None:
            q = q.where(vis)
        picked = list(s.execute(q))
        wo_seqs = {wo.wo_seq for _r, wo, _i in picked}
        rework = self._rework_qty(s, wo_seqs)
        ncrs: dict[int, list[str]] = defaultdict(list)
        if wo_seqs:
            for n in s.scalars(select(QcNcr).where(QcNcr.wo_seq.in_(wo_seqs)).order_by(QcNcr.ncr_no)):
                ncrs[n.wo_seq].append(n.ncr_no)
        left = dict(rework)  # 작업지시마다 아직 배정하지 않은 재작업지시수량
        rows = []
        # 배정은 그 작업지시의 모든 불량 실적을 작업일 순으로 채우므로 조건에 걸러진 행이 있어도 앞 순서를 먼저 센다
        allres = defaultdict(list)
        if wo_seqs:
            for r in s.scalars(select(PdWorkResult).where(PdWorkResult.wo_seq.in_(wo_seqs), PdWorkResult.is_canceled == False,  # noqa: E712
                                                          PdWorkResult.bad_qty > 0).order_by(PdWorkResult.work_date, PdWorkResult.result_no)):
                allres[r.wo_seq].append(r)
        assigned: dict[int, Decimal] = {}
        for wo_seq, lst in allres.items():
            rest = left.get(wo_seq, Decimal(0))
            for r in lst:
                take = min(rest, Decimal(str(r.bad_qty)))
                assigned[r.result_seq] = take
                rest -= take
        for res, wo, item in picked:
            done = assigned.get(res.result_seq, Decimal(0))
            rest_qty = Decimal(str(res.bad_qty)) - done
            if cond.get("no_rework_only") and rest_qty <= 0:
                continue
            rows.append({"result_seq": res.result_seq, "work_date": res.work_date, "result_no": res.result_no, "wo_no": wo.wo_no,
                         "proc_seq": res.proc_seq, "item_nm": item.item_name, "bad_qty": res.bad_qty,
                         "defect_type_seq": res.defect_type_seq, "rework_qty": done, "rest_qty": rest_qty,
                         "ncr_nos": ", ".join(ncrs.get(wo.wo_seq, [])) or None, "wo_seq": wo.wo_seq, "item_seq": res.item_seq,
                         "pjt_seq": res.pjt_seq, "unit_seq": res.unit_seq, "wbs_key": res.wbs_key})
        fill_help(s, rows, "proc_seq", "proc")
        fill_help(s, rows, "defect_type_seq", "defect_type")
        req_services.fill_project_cols(s, rows)
        return {"head": None, "sheets": {"list": {"rows": rows}}}

    @staticmethod
    def _rework_qty(s, wo_seqs: set[int]) -> dict[int, Decimal]:
        """원작업지시마다 불량 실적에서 만든 재작업지시(부적합 없이)의 한 번 수량 합: 같은 생산계획의 공정별 작업지시는 가장 큰 지시수량을 쓴다는 뜻이다(머리말)."""
        if not wo_seqs:
            return {}
        rw = code("6011", "재작업", session=s)
        out: dict[int, Decimal] = defaultdict(Decimal)
        by_plan: dict[tuple, Decimal] = {}
        for w in s.scalars(select(PdWorkorder).where(PdWorkorder.work_kind == rw, PdWorkorder.orig_wo_seq.in_(wo_seqs),
                                                     PdWorkorder.ncr_seq.is_(None))):
            k = (w.orig_wo_seq, w.plan_seq, w.wo_date)
            by_plan[k] = max(by_plan.get(k, Decimal(0)), Decimal(str(w.wo_qty or 0)))
        for (orig, _plan, _d), q in by_plan.items():
            out[orig] += q
        return dict(out)

    def jump_to_rework(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        s = ctx.session
        if not rows:
            raise Conflict("재작업지시할 불량 실적을 먼저 고르십시오.")
        if len({r.get("wo_seq") for r in rows}) > 1:
            raise Conflict("작업지시가 다른 실적은 한 번에 재작업지시할 수 없습니다. 같은 작업지시의 실적만 고르십시오.")
        r = rows[0]
        res = s.get(PdWorkResult, r.get("result_seq")) if r.get("result_seq") else None
        if res is None or res.is_canceled:
            raise Conflict("실적이 없습니다. 다시 조회하십시오.")
        rest = Decimal(str(r.get("rest_qty") or 0))
        if rest <= 0:
            raise Conflict("재작업지시할 잔량이 없는 실적입니다.")
        wo = s.get(PdWorkorder, res.wo_seq)
        head = {"orig_wo_seq": wo.wo_seq, "orig_wo_no": wo.wo_no, "src_result_seq": res.result_seq, "item_seq": res.item_seq,
                "pjt_seq": res.pjt_seq, "unit_seq": res.unit_seq, "wbs_key": res.wbs_key, "bad_qty": res.bad_qty, "rest_qty": rest}
        return {"init": {"head": head, "sheets": {}}}
