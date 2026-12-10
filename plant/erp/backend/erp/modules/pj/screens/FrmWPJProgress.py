"""프로젝트WBS진척보고등록 (ERP 02 5.3절 S26, 6.4절, 7.5절, 9절 IF-PMS-05) — PMS가 승인한 진척을 보고차수별로 받아 보여 주는 화면.

- 진척 값은 IF-PMS-05로만 들어온다(`interfaces/pms_progress.py`). ERP 사용자가 고치는 것은 `상황요약`과 `주간보고서첨부`뿐이다 [저장].
- 조회조건 사업단위·프로젝트(`pjt_seq`)·보고차수. 보고차수를 비우면 그 프로젝트에서 가장 최근에 받은 차수를 연다. 고른 차수를 아직 받지 않았으면 머리의
  `수신상태`가 `수신 전`이고 값 칸은 비어 있다.
- 화면 틀에 트리가 없어 설계서의 "왼쪽 WBS 트리"는 시트 `tree`로 옮겼다 [자체]. 트리에서 노드를 고르면 그 노드와 하위 작업만 `WBS실적갱신` 시트에 나오고
  머리의 `WBS`에 노드 이름이 나온다(고른 행의 키 `wbs_key`로 다시 조회, 응답에는 머리와 `rows` 시트만 담는다). 요약 행(하위가 있는 작업)은 `요약` 열이 켜진다
  (화면 틀에 행 음영이 없다).
- 표시 계산은 7.5절(`wbs_services.compute_display`): 상위 작업은 바로 아래 작업의 실적가중치 가중평균, 달성률은 진척률 ÷ 계획진척률 × 100(계획이 0이면 비움),
  삭제됨 작업은 뺀다. 머리의 계획진척률·진척률·달성률은 받을 때 정해 저장한 값이다.
- 프로젝트 데이터 권한(8.3절): 권한이 없는 프로젝트는 403.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import attach
from plant_common.errors import Conflict
from plant_common.screen import F, Head, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen

from erp.lookups import fill_help

from .. import project_services as ps
from .. import services as pj
from .. import wbs_services as ws
from ..models import PjProgressReport, PjProject, PjReportPeriod

INDENT = "　"
COND = [
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", default="my_biz_unit"),
    F("pjt_seq", "프로젝트명", "help", help="pjt"),
    F("period_seq", "보고차수", "help", help="pj_report_period", help_ctx=["biz_unit_seq"]),
]
HEAD = [
    F("report_seq", "진척보고", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", readonly=True),
    F("pjt_seq", "프로젝트명", "help", help="pjt", readonly=True),
    F("pjt_no", "프로젝트번호", readonly=True),
    F("plan_period", "계획기간", readonly=True),
    F("resp_emp_seq", "책임자", "help", help="emp", readonly=True),
    F("reporter_emp_seq", "보고자", "help", help="emp", readonly=True),
    F("period_seq", "보고차수", "help", help="pj_report_period", readonly=True),
    F("report_date", "보고일", "date", readonly=True),
    F("report_period", "보고기간", readonly=True),
    F("plan_rate", "계획진척률", "rate", readonly=True),
    F("prog_rate", "진척률", "rate", readonly=True),
    F("achv_rate", "달성률", "rate", readonly=True),
    F("current_stage", "현재 STAGE", readonly=True),
    F("recv_at", "수신일시", "datetime", readonly=True),
    F("recv_state", "수신상태", readonly=True),
    F("sel_wbs_name", "WBS", readonly=True),
    F("summary_text", "상황요약", "textarea", width=6),
    F("attach_group_seq", "주간보고서첨부", "int", hidden=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
TREE_COLS = [
    F("wbs_key", "작업 키", hidden=True),
    F("wbs_order", "작업순서", readonly=True, width=90),
    F("wbs_name", "WBS", readonly=True, width=260),
]
ROW_COLS = [
    F("wbs_key", "작업 키", hidden=True),
    F("is_summary", "요약", "check", readonly=True, hidden=True),
    F("wbs_order", "작업순서", readonly=True, width=90),
    F("wbs_name", "WBS", readonly=True, width=260),
    F("is_done", "완료여부", "check", readonly=True, width=70),
    F("plan_rate", "계획진척률", "rate", readonly=True, width=90),
    F("prog_rate", "진척률", "rate", readonly=True, width=80),
    F("achv_rate", "달성률", "rate", readonly=True, width=80),
    F("act_from", "작업시작일", "date", readonly=True),
    F("act_to", "작업종료일", "date", readonly=True),
    F("note", "비고", readonly=True, width=160),
    F("plan_from", "계획시작일", "date", readonly=True),
    F("plan_to", "계획종료일", "date", readonly=True),
    F("weight", "실적가중치", "price", readonly=True, width=80),
]


@screen("FrmWPJProgress")
class ProgressScreen(Screen):
    name = "프로젝트WBS진척보고등록"
    kind = "입력"
    buttons = ["query", "save"]
    cond = COND
    head = Head(key=["report_seq"], fields=HEAD)
    tabs = [Tab(id="t_wbs", label="WBS실적갱신", blocks=["tree", "rows"]),
            Tab(id="t_sum", label="상황요약", blocks=[], head_fields=["summary_text"])]
    sheets = [Sheet(id="tree", label="WBS 트리", key=["wbs_key"], columns=TREE_COLS, editable=False, row_add=False, row_delete=False,
                    select_query=True),
              Sheet(id="rows", label="WBS실적갱신", key=["wbs_key"], columns=ROW_COLS, editable=False, row_add=False, row_delete=False)]
    attach = True
    attach_source = ("pj_progress_report", "report_seq")

    def attach_check(self, s, user, doc: dict, need_rw: bool) -> None:
        """첨부는 문서 화면과 같은 프로젝트 데이터 권한을 따른다(8.3절)."""
        ps.get_current(s, int(doc["pjt_seq"]), user)  # 권한이 없으면 `Forbidden`

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        key = key or {}
        seq = int(cond.get("pjt_seq") or key.get("pjt_seq") or 0)
        if not seq:
            return {"head": None, "sheets": {"tree": {"rows": []}, "rows": {"rows": []}}}
        p = ps.get_current(s, seq, ctx.user)
        rep, period = self._report(s, p, cond.get("period_seq"))
        wbs = ws.wbs_list(s, p.pjt_seq, with_deleted=False)
        report_rows = ws.report_rows(s, rep.report_seq) if rep else {}
        report_date = rep.report_date if rep else None
        disp = ws.compute_display(wbs, report_rows, report_date)
        sel = key.get("wbs_key")
        selected = {w.wbs_key: w for w in wbs}.get(sel) if sel else None
        head = self._head(s, p, rep, period, selected)
        out_rows = self._rows(wbs, disp, report_rows, selected)
        sheets = {"rows": {"rows": out_rows}}
        if ctx.query_from != "tree":
            sheets["tree"] = {"rows": [{"wbs_key": w.wbs_key, "wbs_order": w.wbs_order, "wbs_name": INDENT * ws.depth_of(w) + (w.wbs_name or "")}
                                       for w in wbs]}
        return {"head": head, "sheets": sheets}

    @staticmethod
    def _report(s, p: PjProject, period_seq) -> tuple[PjProgressReport | None, PjReportPeriod | None]:
        if period_seq:
            period = s.get(PjReportPeriod, int(period_seq))
            rep = s.scalars(select(PjProgressReport).where(PjProgressReport.pjt_seq == p.pjt_seq,
                                                           PjProgressReport.period_seq == int(period_seq))).first()
            return rep, period
        q = (select(PjProgressReport, PjReportPeriod).join(PjReportPeriod, PjReportPeriod.period_seq == PjProgressReport.period_seq)
             .where(PjProgressReport.pjt_seq == p.pjt_seq).order_by(PjReportPeriod.from_date.desc()).limit(1))
        row = s.execute(q).first()
        return (row[0], row[1]) if row else (None, None)

    @staticmethod
    def _head(s, p: PjProject, rep: PjProgressReport | None, period: PjReportPeriod | None, selected) -> dict:
        head = {f.name: None for f in HEAD}
        head.update(biz_unit_seq=p.biz_unit_seq, pjt_seq=p.pjt_seq, pjt_no=p.pjt_no, resp_emp_seq=p.resp_emp_seq,
                    plan_period=" ~ ".join(x.isoformat() for x in (p.plan_from, p.plan_to) if x),
                    period_seq=period.period_seq if period else None,
                    report_period=f"{period.from_date.isoformat()} ~ {period.to_date.isoformat()}" if period else None,
                    sel_wbs_name=selected.wbs_name if selected else None, recv_state="수신 전")
        if rep is not None:
            head.update(report_seq=rep.report_seq, reporter_emp_seq=rep.reporter_emp_seq, report_date=rep.report_date,
                        plan_rate=rep.plan_rate, prog_rate=rep.prog_rate, achv_rate=rep.achv_rate, current_stage=rep.current_stage,
                        recv_at=rep.recv_at, recv_state="수신", summary_text=rep.summary_text, attach_group_seq=rep.attach_group_seq,
                        updated_at=rep.updated_at)
        for f, k in (("biz_unit_seq", "biz_unit"), ("pjt_seq", "pjt"), ("resp_emp_seq", "emp"), ("reporter_emp_seq", "emp"),
                     ("period_seq", "pj_report_period")):
            fill_help(s, [head], f, k)
        return head

    @staticmethod
    def _rows(wbs, disp: dict, report_rows: dict, selected) -> list[dict]:
        if selected is not None:
            keep, stack = {selected.wbs_key}, [selected.wbs_key]
            while stack:
                cur = stack.pop()
                for w in wbs:
                    if w.parent_key == cur and w.wbs_key not in keep:
                        keep.add(w.wbs_key)
                        stack.append(w.wbs_key)
            wbs = [w for w in wbs if w.wbs_key in keep]
        out = []
        for w in wbs:
            d, r = disp[w.wbs_key], report_rows.get(w.wbs_key)
            out.append({"wbs_key": w.wbs_key, "is_summary": d["is_summary"], "wbs_order": w.wbs_order,
                        "wbs_name": INDENT * ws.depth_of(w) + (w.wbs_name or ""), "is_done": d["done"], "plan_rate": d["plan"],
                        "prog_rate": d["prog"], "achv_rate": d["achv"], "act_from": r.act_from if r else None,
                        "act_to": r.act_to if r else None, "note": r.note if r else None, "plan_from": w.plan_from,
                        "plan_to": w.plan_to, "weight": w.weight})
        return out

    # ------------------------------------------------------------ 저장 (상황요약·첨부만)
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = dict(head or {})
        rep = s.get(PjProgressReport, int(head["report_seq"])) if head.get("report_seq") else None
        if rep is None:
            raise Conflict("PMS에서 아직 받지 않은 보고차수입니다(수신 전). 진척이 들어온 뒤 상황요약을 저장할 수 있습니다.")
        pj.validate_project_ref(s, rep.pjt_seq, user=ctx.user, new_input=False)  # 연동으로 받은 값은 못 고친다. 권한은 8.3절
        check_updated_at(rep, head.get("updated_at"))
        text = head.get("summary_text")
        rep.summary_text = (text.strip() or None) if isinstance(text, str) else rep.summary_text
        if head.get("attach_group_seq"):
            attach.claim(head["attach_group_seq"], "pj_progress_report", rep.report_seq, user_seq=ctx.user.user_seq, session=s)
            rep.attach_group_seq = head["attach_group_seq"]
        s.flush()
        return {"key": {"pjt_seq": rep.pjt_seq}, "message": "상황요약을 저장했습니다."}

