"""프로젝트공정검사결과조회 (ERP 04 5.5.4절, 6.5절 `qc_proc_insp`, 7.6절) — 위 시트(공정 단위) + 아래 시트(검사번호 × 검사항목) 조회 화면.

- 모든 줄은 MES에서 IF-MES-07로 받은 것이다. 이 화면에서 고치지 않는다.
- 조회조건 프로젝트*는 필수다. 프로젝트 데이터 권한이 없는 프로젝트는 403이다(7.1절). 호기·WBS·공정은 두 시트를, 검사일(기간)·검사주체·판정은 아래 시트의 줄을 좁힌다.
  ☐불합격만은 공정검사 최종판정이 불합격인 공정(위)과 항목판정이나 검사판정이 불합격인 줄(아래)만 남긴다.
- 위 시트: 그 프로젝트의 생산계획 × 공정검사여부가 켜진 공정 하나가 한 줄이다(결과가 아직 없는 공정도 `미완료`로 나온다). 필수검사항목수·합격항목수는 필수 (검사항목, 검사주체) 수와
  그중 가장 최근 결과가 합격인 수, 공정검사최종판정은 `qc.services.proc_insp_final_judge`와 같은 판정(`합격`·`불합격`·`미완료`, 미결 부적합 포함)이다.
- 아래 시트는 위 시트의 행을 고르면(`select_query`) 그 공정의 줄만, 처음 조회에서는 조건에 맞는 모든 줄을 보인다.
- Jump [부적합조회]·[작업지시조회]: 고른 공정 줄의 프로젝트·호기·공정으로 조회 화면을 연다(`cond`).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict, FieldError, Forbidden, Invalid
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ...da.models import DaItem
from ...pd.models import PdPlan, PdProc, PdWorkorder
from ...pd.req_services import fill_project_cols
from ...pj import services as pj
from ...pj.models import PjWbs
from ..models import QcNcr, QcProcInsp
from ..services import JUDGE_FAIL, proc_insp_summary

PROC_COLS = [
    F("plan_seq", "생산계획", "int", hidden=True),
    F("proc_seq", "공정", "int", hidden=True),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_nm", "호기품명", readonly=True, width=120),
    F("wbs_name", "WBS", readonly=True, width=130),
    F("plan_no", "생산계획번호", readonly=True, width=130),
    F("item_nm", "제품명", readonly=True, width=170),
    F("proc_nm", "공정", readonly=True, width=130),
    F("req_cnt", "필수검사항목수", "int", readonly=True, width=100),
    F("pass_cnt", "합격항목수", "int", readonly=True, width=90),
    F("judge_nm", "공정검사최종판정", readonly=True, width=120),
    F("last_date", "최근검사일", "date", readonly=True, width=100),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("unit_seq", "호기", "int", hidden=True),
]
RESULT_COLS = [
    F("proc_insp_seq", "줄", "int", hidden=True),
    F("plan_seq", "생산계획", "int", hidden=True),
    F("proc_seq", "공정", "int", hidden=True),
    F("mes_insp_no", "검사번호", readonly=True, width=130),
    F("insp_date", "검사일", "date", readonly=True, width=100),
    F("insp_item_seq", "검사항목", "help", help="insp_item", readonly=True, width=150),
    F("result_value", "측정값", readonly=True, width=90),
    F("item_judge", "항목판정", "code", major="6034", readonly=True, width=80),
    F("insp_judge", "검사판정", "code", major="6034", readonly=True, width=80),
    F("insp_party", "검사주체", "code", major="6032", readonly=True, width=90),
    F("witness_kind", "입회구분", "code", major="6033", readonly=True, width=80),
    F("inspector_name", "검사자", readonly=True, width=120),
    F("report_no", "성적서번호", readonly=True, width=120),
    F("repair_rev", "보수차수", readonly=True, width=70),
    F("ncr_no", "부적합번호", readonly=True, width=130),
    F("recv_at", "수신일시", "datetime", readonly=True, width=140),
]


@screen("FrmWQCProcInspList")
class ProcInspListScreen(Screen):
    name = "프로젝트공정검사결과조회"
    kind = "조회"
    cond = [
        F("pjt_seq", "프로젝트", "help", help="pjt", required=True), F("unit_seq", "호기", "help", help="pj_unit", help_ctx=["pjt_seq"]),
        F("wbs_name", "WBS"), F("proc_seq", "공정", "help", help="proc"),
        F("insp_date_from", "검사일(부터)", "date"), F("insp_date_to", "검사일(까지)", "date"),
        F("insp_party", "검사주체", "code", major="6032"), F("judge", "판정", "code", major="6034"), F("fail_only", "불합격만", "check"),
    ]
    sheets = [
        Sheet(id="procs", label="공정", key=["plan_seq", "proc_seq"], columns=PROC_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="results", label="검사번호 × 검사항목", key=["proc_insp_seq"], columns=RESULT_COLS, editable=False, row_add=False, row_delete=False),
    ]
    jumps = [Jump(id="to_ncr", label="부적합조회", target="FrmWQCNcrList", **{"from": "procs"}),
             Jump(id="to_wo", label="작업지시조회", target="FrmWPDWorkOrderList", **{"from": "procs"})]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        pjt_seq = (cond or {}).get("pjt_seq")
        if not pjt_seq:
            raise Invalid("프로젝트를 입력하십시오.", [FieldError("cond", None, "pjt_seq", "프로젝트는 필수 항목입니다.")])
        if not pj.has_project_access(s, int(pjt_seq), ctx.user):
            raise Forbidden("이 프로젝트를 볼 권한이 없습니다.")
        fail = code("6034", "불합격", session=s)

        # 아래 시트: 줄
        q = select(QcProcInsp).where(QcProcInsp.pjt_seq == pjt_seq).order_by(QcProcInsp.insp_date.desc(), QcProcInsp.mes_insp_no, QcProcInsp.insp_item_seq)
        if key:
            q = q.where(QcProcInsp.plan_seq == key.get("plan_seq"), QcProcInsp.proc_seq == key.get("proc_seq"))
        for f, col in (("unit_seq", QcProcInsp.unit_seq), ("proc_seq", QcProcInsp.proc_seq), ("insp_party", QcProcInsp.insp_party),
                       ("judge", QcProcInsp.insp_judge)):
            if cond.get(f) and not (key and f == "proc_seq"):
                q = q.where(col == cond[f])
        if cond.get("wbs_name"):  # 위 시트와 같은 조건: 그 이름이 든 WBS의 줄만
            q = q.where(QcProcInsp.wbs_key.in_(select(PjWbs.wbs_key).where(PjWbs.pjt_seq == pjt_seq, PjWbs.wbs_name.contains(cond["wbs_name"]))))
        if cond.get("insp_date_from"):
            q = q.where(QcProcInsp.insp_date >= cond["insp_date_from"])
        if cond.get("insp_date_to"):
            q = q.where(QcProcInsp.insp_date <= cond["insp_date_to"])
        if cond.get("fail_only"):
            q = q.where((QcProcInsp.item_judge == fail) | (QcProcInsp.insp_judge == fail))
        rows = []
        for r in s.scalars(q):
            row = {c.name: getattr(r, c.name, None) for c in RESULT_COLS}
            n = s.get(QcNcr, r.ncr_seq) if r.ncr_seq else None
            row["ncr_no"] = n.ncr_no if n else None
            rows.append(row)
        fill_help(s, rows, "insp_item_seq", "insp_item")
        if key:  # 위 시트의 행을 골랐다: 아래 시트만 바꾼다
            return {"head": None, "sheets": {"results": {"rows": rows}}}
        return {"head": None, "sheets": {"procs": {"rows": self._proc_rows(s, int(pjt_seq), cond)}, "results": {"rows": rows}}}

    def _proc_rows(self, s, pjt_seq: int, cond: dict) -> list[dict]:
        q = select(PdPlan).where(PdPlan.pjt_seq == pjt_seq).order_by(PdPlan.plan_no)
        if cond.get("unit_seq"):
            q = q.where(PdPlan.unit_seq == cond["unit_seq"])
        if cond.get("wbs_name"):
            q = q.where(PdPlan.wbs_key.in_(select(PjWbs.wbs_key).where(PjWbs.pjt_seq == pjt_seq, PjWbs.wbs_name.contains(cond["wbs_name"]))))
        rows: list[dict] = []
        for plan in s.scalars(q):
            procs = {w.proc_seq: w.step_no or 0 for w in s.scalars(select(PdWorkorder).where(PdWorkorder.plan_seq == plan.plan_seq)) if w.proc_seq}
            item = s.get(DaItem, plan.item_seq)
            for proc_seq in sorted(procs, key=lambda p: (procs[p], p)):
                proc = s.get(PdProc, proc_seq)
                if proc is None or not proc.is_proc_insp or (cond.get("proc_seq") and cond["proc_seq"] != proc_seq):
                    continue
                sm = proc_insp_summary(s, plan_seq=plan.plan_seq, proc_seq=proc_seq)
                if cond.get("fail_only") and sm["judge"] != JUDGE_FAIL:
                    continue
                rows.append({"plan_seq": plan.plan_seq, "proc_seq": proc_seq, "pjt_seq": plan.pjt_seq, "unit_seq": plan.unit_seq,
                             "wbs_key": plan.wbs_key, "plan_no": plan.plan_no, "item_nm": item.item_name if item else None,
                             "proc_nm": proc.proc_name, "req_cnt": sm["required"], "pass_cnt": sm["passed"], "judge_nm": sm["judge"],
                             "last_date": sm["last_date"]})
        fill_project_cols(s, rows)
        return rows

    # ---------- Jump ----------
    def _cond_of(self, rows: list[dict]) -> dict:
        if not rows:
            raise Conflict("공정을 먼저 고르십시오.")
        r = rows[0]
        cond = {"pjt_seq": r.get("pjt_seq"), "proc_seq": r.get("proc_seq")}
        if r.get("unit_seq"):
            cond["unit_seq"] = r["unit_seq"]
        return {"cond": cond}

    def jump_to_ncr(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return self._cond_of(rows)

    def jump_to_wo(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return self._cond_of(rows)
