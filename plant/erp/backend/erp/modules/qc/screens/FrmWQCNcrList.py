"""부적합조회 (ERP 04 5.5.5절, 6.5절 `qc_ncr`, 7.11절) — 조회 화면.

- 부적합의 내용·처리유형·상태는 MES가 원천이고 ERP는 고치지 않는다(IF-MES-07). 이 화면은 읽기만 한다. ERP가 채우는 칸은 둘뿐이다: 재작업지시번호(`rework_wo_seq`,
  재작업지시가 채운다), 폐기 기타출고번호(`scrap_etc_seq`, 기타출고입력이 채운다). 번호는 이 화면에 돌아와 보인다.
- 조회조건: 발행일(기간), 프로젝트, 호기, 공정, 처리유형, 상태, ☐미결만(상태가 `종결`이 아닌 것). 프로젝트 데이터 권한이 없는 프로젝트의 부적합은 나오지 않는다(8.3절, 7.1절).
- Jump [재작업지시]: 처리유형 `재작업`·`보수`이고 상태가 `처리중`이며 처리유형확정이 1인 부적합 하나로 재작업지시(`FrmWPDRework`)의 새 문서를 연다(5.4.8절).
  원작업지시는 그 부적합의 작업지시(결함을 만든 작업지시)다. 이미 재작업지시가 있으면 막는다. `init.head` = `{orig_wo_seq, orig_wo_no, ncr_seq, ncr_no, item_seq, pjt_seq,
  unit_seq, wbs_key, proc_seq, disp_kind(이름), ncr_qty(대상수량), target_desc}`, 시트는 비어 있다(기본 공정은 받는 화면이 채운다).
- Jump [기타출고입력]: 처리유형 `폐기`이고 처리유형확정이 1인 부적합 하나로 기타출고입력(`FrmWLGEtcOut`)의 새 문서를 연다(기타출고구분 `불량폐기`, `pd/NEEDS.md` 5절 2번의 `init` 모양):
  머리 `{etc_kind, biz_unit_seq, use_dept_seq}`, 시트 `items` 한 행 `{item_seq, qty(대상수량), lot_seq, pjt_seq, unit_seq, ncr_seq}`. 품목은 대상 Lot의 품목, Lot이 없으면 작업지시의 제품이다.
  이미 폐기 기타출고가 있으면 막는다.
- Jump [프로젝트공정검사결과조회]: 그 부적합의 프로젝트·호기·공정으로 조회 화면을 연다(`cond`).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ...lg.models import LgEtcInout, LgLot
from ...pd.models import PdWorkorder
from ...pd.req_services import fill_project_cols, forbid_project, project_visible
from .. import services as qc_services
from ..models import QcNcr

COLS = [
    F("ncr_seq", "부적합", "int", hidden=True),
    F("ncr_no", "부적합번호", readonly=True, width=130),
    F("issue_date", "발행일", "date", readonly=True, width=100),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_nm", "호기품명", readonly=True, width=120),
    F("wbs_name", "WBS", readonly=True, width=130),
    F("wo_no", "작업지시번호", readonly=True, width=120),
    F("proc_seq", "공정", "help", help="proc", readonly=True, width=110),
    F("target_desc", "대상", readonly=True, width=220),
    F("lot_no", "LotNo", readonly=True, width=110),
    F("heat_no", "용해번호", readonly=True, width=110),
    F("qty", "대상수량", "qty", readonly=True, width=90),
    F("content", "부적합 내용", readonly=True, width=240),
    F("defect_type_seq", "불량유형", "help", help="defect_type", readonly=True, width=110),
    F("defect_cause_seq", "불량원인", "help", help="defect_cause", readonly=True, width=110),
    F("disp_kind", "처리유형", "code", major="6035", readonly=True, width=80),
    F("repair_rev", "보수차수", readonly=True, width=70),
    F("status", "상태", "code", major="6036", readonly=True, width=80),
    F("rework_wo_no", "재작업지시번호", readonly=True, width=120),
    F("scrap_etc_no", "폐기 기타출고번호", readonly=True, width=130),
    F("closed_date", "종결일", "date", readonly=True, width=100),
    F("wo_seq", "작업지시", "int", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("unit_seq", "호기", "int", hidden=True),
    F("wbs_key", "WBS키", hidden=True),
    F("lot_seq", "Lot", "int", hidden=True),
    F("disp_confirmed", "처리유형확정", "check", hidden=True),
    F("rework_wo_seq", "재작업지시", "int", hidden=True),
    F("scrap_etc_seq", "폐기 기타출고", "int", hidden=True),
]


@screen("FrmWQCNcrList")
class NcrListScreen(Screen):
    name = "부적합조회"
    kind = "조회"
    cond = [
        F("issue_date_from", "발행일(부터)", "date", default="this_month"), F("issue_date_to", "발행일(까지)", "date"),
        F("pjt_seq", "프로젝트", "help", help="pjt"), F("unit_seq", "호기", "help", help="pj_unit", help_ctx=["pjt_seq"]),
        F("proc_seq", "공정", "help", help="proc"), F("disp_kind", "처리유형", "code", major="6035"),
        F("status", "상태", "code", major="6036"), F("open_only", "미결만", "check"),
    ]
    sheets = [Sheet(id="list", label="부적합", key=["ncr_seq"], columns=COLS, editable=False, row_add=False, row_delete=False)]
    jumps = [Jump(id="to_rework", label="재작업지시", target="FrmWPDRework", **{"from": "list"}),
             Jump(id="to_etc_out", label="기타출고입력", target="FrmWLGEtcOut", **{"from": "list"}),
             Jump(id="to_proc_insp", label="프로젝트공정검사결과조회", target="FrmWQCProcInspList", **{"from": "list"})]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(QcNcr).order_by(QcNcr.issue_date.desc(), QcNcr.ncr_no.desc())
        if cond.get("issue_date_from"):
            q = q.where(QcNcr.issue_date >= cond["issue_date_from"])
        if cond.get("issue_date_to"):
            q = q.where(QcNcr.issue_date <= cond["issue_date_to"])
        for f, col in (("pjt_seq", QcNcr.pjt_seq), ("unit_seq", QcNcr.unit_seq), ("proc_seq", QcNcr.proc_seq), ("disp_kind", QcNcr.disp_kind),
                       ("status", QcNcr.status)):
            if cond.get(f):
                q = q.where(col == cond[f])
        if cond.get("open_only"):
            q = q.where((QcNcr.status.is_(None)) | (QcNcr.status != code("6036", "종결", session=s)))
        if (vis := project_visible(s, ctx.user, QcNcr.pjt_seq)) is not None:
            q = q.where(vis)
        ncrs = list(s.scalars(q))
        rows = [{c.name: getattr(n, c.name, None) for c in COLS if hasattr(QcNcr, c.name)} for n in ncrs]
        wos = {w.wo_seq: w.wo_no for w in s.scalars(select(PdWorkorder).where(PdWorkorder.wo_seq.in_(
            {n.wo_seq for n in ncrs} | {n.rework_wo_seq for n in ncrs} - {None} or [-1])))}
        etcs = {e.etc_seq: e.etc_no for e in s.scalars(select(LgEtcInout).where(LgEtcInout.etc_seq.in_({n.scrap_etc_seq for n in ncrs} - {None} or [-1])))}
        lots = {x.lot_seq: x for x in s.scalars(select(LgLot).where(LgLot.lot_seq.in_({n.lot_seq for n in ncrs} - {None} or [-1])))}
        for r in rows:
            r["wo_no"] = wos.get(r["wo_seq"])
            r["rework_wo_no"] = wos.get(r["rework_wo_seq"])
            r["scrap_etc_no"] = etcs.get(r["scrap_etc_seq"])
            lot = lots.get(r["lot_seq"])
            r["lot_no"], r["heat_no"] = (lot.lot_no, lot.heat_no) if lot else (None, None)
        fill_help(s, rows, "proc_seq", "proc")
        fill_help(s, rows, "defect_type_seq", "defect_type")
        fill_help(s, rows, "defect_cause_seq", "defect_cause")
        fill_project_cols(s, rows)
        return {"head": None, "sheets": {"list": {"rows": rows}}}

    # ---------- Jump ----------
    @staticmethod
    def _one(ctx: ScreenContext, rows: list[dict]) -> QcNcr:
        if len(rows) != 1:
            raise Conflict("부적합을 하나만 고르십시오.")
        n = ctx.session.get(QcNcr, rows[0].get("ncr_seq"))
        if n is None:
            raise Conflict("부적합이 없습니다. 다시 조회하십시오.")
        forbid_project(ctx.session, ctx.user, n.pjt_seq, "권한이 없는 프로젝트의 부적합입니다.")  # 8.3절
        return n

    def jump_to_rework(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        s = ctx.session
        n = self._one(ctx, rows)
        kind = code_name(n.disp_kind, session=s)
        if kind not in ("재작업", "보수"):
            raise Conflict(f"처리유형이 재작업·보수인 부적합만 재작업지시를 열 수 있습니다({n.ncr_no}: {kind or '처리유형 없음'}).")
        if code_name(n.status, session=s) != "처리중":
            raise Conflict(f"상태가 처리중인 부적합만 재작업지시를 열 수 있습니다({n.ncr_no}: {code_name(n.status, session=s) or '상태 없음'}).")
        if not n.disp_confirmed:
            raise Conflict(f"처리유형확정 전입니다. MES 품질책임자가 처리유형을 정한 뒤에 열 수 있습니다({n.ncr_no}).")
        if (why := qc_services.rework_block_reason(s, n)) is not None:  # 이미 지워진 작업지시를 가리키는 연결은 없는 것으로 보고, 앞 재작업지시가 끝나고 새 보수 차수가 확정되면 다시 연다
            raise Conflict(why)
        wo = s.get(PdWorkorder, n.wo_seq) if n.wo_seq else None
        if wo is None:
            raise Conflict(f"부적합 {n.ncr_no}의 작업지시(결함을 만든 작업지시)가 ERP에 없습니다.")
        head = {"orig_wo_seq": wo.wo_seq, "orig_wo_no": wo.wo_no, "ncr_seq": n.ncr_seq, "ncr_no": n.ncr_no, "item_seq": wo.item_seq,
                "pjt_seq": n.pjt_seq or wo.pjt_seq, "unit_seq": n.unit_seq or wo.unit_seq, "wbs_key": n.wbs_key or wo.wbs_key,
                "proc_seq": n.proc_seq or wo.proc_seq, "disp_kind": kind, "ncr_qty": n.qty, "target_desc": n.target_desc}
        return {"init": {"head": head, "sheets": {}}}

    def jump_to_etc_out(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        s = ctx.session
        n = self._one(ctx, rows)
        kind = code_name(n.disp_kind, session=s)
        if kind != "폐기":
            raise Conflict(f"처리유형이 폐기인 부적합만 기타출고(불량폐기)를 열 수 있습니다({n.ncr_no}: {kind or '처리유형 없음'}).")
        if not n.disp_confirmed:
            raise Conflict(f"처리유형확정 전입니다. MES 품질책임자가 처리유형을 정한 뒤에 열 수 있습니다({n.ncr_no}).")
        if n.scrap_etc_seq:
            raise Conflict(f"이미 폐기 기타출고가 있습니다({n.ncr_no}).")
        if n.qty is None or n.qty <= 0:
            raise Conflict(f"부적합 {n.ncr_no}에 대상수량이 없어 폐기 수량을 정할 수 없습니다.")
        lot = s.get(LgLot, n.lot_seq) if n.lot_seq else None
        wo = s.get(PdWorkorder, n.wo_seq) if n.wo_seq else None
        item_seq = lot.item_seq if lot else (wo.item_seq if wo else None)
        if item_seq is None:
            raise Conflict(f"부적합 {n.ncr_no}의 폐기 품목을 알 수 없습니다(대상 Lot도 작업지시도 없음).")
        head = {"etc_kind": code("6023", "불량폐기", session=s), "etc_kind_nm": "불량폐기", "biz_unit_seq": n.biz_unit_seq,
                "use_dept_seq": ctx.user.dept_seq, "io_date": clock.today()}
        fill_help(s, [head], "biz_unit_seq", "biz_unit")
        fill_help(s, [head], "use_dept_seq", "dept")
        item = {"_state": "A", "item_seq": item_seq, "qty": n.qty, "lot_seq": n.lot_seq, "pjt_seq": n.pjt_seq, "unit_seq": n.unit_seq,
                "ncr_seq": n.ncr_seq, "lot_no": lot.lot_no if lot else None}
        fill_help(s, [item], "item_seq", "item")
        fill_help(s, [item], "ncr_seq", "lg_ncr")
        fill_project_cols(s, [item])
        return {"init": {"head": head, "sheets": {"items": [item]}}}

    def jump_to_proc_insp(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        n = self._one(ctx, rows)
        if not n.pjt_seq:
            raise Conflict(f"부적합 {n.ncr_no}에 프로젝트가 없어 공정검사 결과를 조회할 수 없습니다.")
        cond = {"pjt_seq": n.pjt_seq}
        if n.unit_seq:
            cond["unit_seq"] = n.unit_seq
        if n.proc_seq:
            cond["proc_seq"] = n.proc_seq
        return {"cond": cond}
