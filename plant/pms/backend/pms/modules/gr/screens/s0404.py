"""04-04 Gate 점검 현황 (설계서 04 5.4절, 8.1·8.2절) — 전 프로젝트의 게이트 목록. 메뉴 `MFG01`(제조 > Gate 점검 현황). 행을 두 번 누르면 04-02.

- 조회조건: 사업부, 프로젝트(코드도움은 하나씩 고른다), PM, 게이트(GR1~GR7), 계획일 기간(둘 다 비우면 오늘 −30일 ~ +60일), `내 승인만`(내가 승인자·점검자), `지연·임박만`.
- 건수 배지: 대기 · 진행 · 심사중(진행의 일부) · 반려 · 조건부 · 통과 · 스킵 · 지연. 건수는 상태 조건을 뺀 나머지 조건에 맞는 게이트를 센다.
- 목록은 `visible_projects`로 한 번에 거른다(행마다 판정하지 않는다). 기본 정렬: 지연 큰 순 → 계획일 빠른 순.
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import and_, or_, select

from plant_common import clock
from plant_common.errors import Invalid
from plant_common.screen import F, Jump, Option, ScreenContext, Sheet, screen

from ....screenbase import Badge, PmsScreen
from ...pj.models import PjProject, WbStage, WbTask
from ...sy.access import visible_projects
from ...sy.models import SyBizUnit
from ...sy.services import config
from .. import gate as G
from .. import gate_view as V
from ..models import GrGate

COLS = [
    F("gate_seq", "게이트", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True), F("pjt_name", "프로젝트(프로젝트번호)", readonly=True, width=220),
    F("gate_label", "게이트", readonly=True, width=160), F("status_text", "상태", readonly=True, width=90),
    F("status_cd", "상태 코드", "code", major="4001", hidden=True), F("cur_review_no", "차수", "int", readonly=True, width=50),
    F("plan_to", "계획일", "date", readonly=True, width=90), F("decided_on", "판정일", "date", readonly=True, width=90),
    F("delay_text", "지연·임박", readonly=True, width=80), F("pm_name", "PM", readonly=True, width=80), F("approver_name", "승인자", readonly=True, width=80),
    F("progress", "점검 진행률", "int", readonly=True, width=80), F("check_text", "Pass/Partial/Fail/미점검", readonly=True, width=130),
    F("blocker_count", "GR 블로커 수", "int", readonly=True, width=80), F("unconfirmed_cond_count", "미이행 조건 수", "int", readonly=True, width=90),
    F("deliv_missing_count", "필수 산출물 미등록 수", "int", readonly=True, width=110),
    F("delay_days", "지연 일수", "int", hidden=True), F("in_review", "심사중", "check", hidden=True),
]


@screen("04-04")
class GateStatusScreen(PmsScreen):
    module = "gr"
    menu_cd = "MFG01"
    in_menu = True
    name = "Gate 점검 현황"
    kind = "처리"
    buttons = ["query"]
    badges = [Badge("wait", "대기", {"status_cd": "@code:4001:대기", "view": ""}), Badge("doing", "진행", {"status_cd": "@code:4001:진행", "view": ""}),
              Badge("review", "심사중", {"status_cd": "", "view": "review"}), Badge("reject", "반려", {"status_cd": "@code:4001:반려", "view": ""}),
              Badge("cond", "조건부", {"status_cd": "@code:4001:조건부통과", "view": ""}), Badge("pass", "통과", {"status_cd": "@code:4001:통과", "view": ""}),
              Badge("skip", "스킵", {"status_cd": "@code:4001:스킵", "view": ""}), Badge("delay", "지연", {"status_cd": "", "view": "delay"})]
    cond = [F("biz_unit_seq", "사업부", "help", help="biz_unit"), F("pjt_seq", "프로젝트", "help", help="pjt"), F("pm_user_seq", "PM", "help", help="user"),
            F("gate_code", "게이트", "select", options=[Option(value="", label="전체")] + [Option(value=f"GR{i}", label=f"GR{i}") for i in range(1, 8)]),
            F("plan_from", "계획일", "date"), F("plan_to", "계획일", "date"), F("mine", "내 승인만", "check"), F("late_soon", "지연·임박만", "check"),
            F("status_cd", "상태", "code", major="4001", hidden=True), F("view", "보기", hidden=True)]
    jumps = [Jump(id="open", label="게이트 상세", target="04-02", from_="sheet1")]
    sheets = [Sheet(id="sheet1", label="게이트", key=["gate_seq"], columns=COLS, editable=False, row_add=False, row_delete=False, dblclick_jump="open")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        u = ctx.user.user_seq
        today = clock.today()
        soon = int(config("gr.due_soon_days", 7, session=s))
        w = [GrGate.is_void == False, GrGate.pjt_seq.in_(visible_projects(s, u))]  # noqa: E712
        if cond.get("pjt_seq"):
            w.append(GrGate.pjt_seq == int(cond["pjt_seq"]))
        if cond.get("pm_user_seq"):
            w.append(PjProject.pm_user_seq == int(cond["pm_user_seq"]))
        if cond.get("biz_unit_seq"):
            w.append(PjProject.biz_unit_cd == s.scalar(select(SyBizUnit.biz_unit_cd).where(SyBizUnit.biz_unit_seq == int(cond["biz_unit_seq"]))))
        if cond.get("gate_code"):
            w.append(GrGate.gate_code == cond["gate_code"])
        pf, pt = cond.get("plan_from"), cond.get("plan_to")
        if pf is None and pt is None:
            pf, pt = today - timedelta(days=30), today + timedelta(days=60)
        if pf:
            w.append(WbTask.plan_to >= pf)
        if pt:
            w.append(WbTask.plan_to <= pt)
        if cond.get("mine"):
            w.append(or_(GrGate.approver_user_seq == u, and_(GrGate.approver_user_seq.is_(None), PjProject.pmo_user_seq == u), GrGate.checker_user_seq == u))
        if cond.get("late_soon"):
            w += [GrGate.status_cd.in_(G.live_cds(s)), WbTask.plan_to <= today + timedelta(days=soon)]
        gates = list(s.scalars(select(GrGate).join(PjProject, PjProject.pjt_seq == GrGate.pjt_seq).outerjoin(WbTask, WbTask.task_seq == GrGate.gate_task_seq)
                               .where(*w).limit(5000)))
        rows = V.gate_rows(s, gates, with_deliv=True)
        for r in rows:
            r["pjt_name"] = f"{r['pjt_name']} ({r['pjt_no']})"
        cnt = {k: sum(1 for r in rows if r["status_cd"] == G.st(s, n)) for k, n in
               (("wait", "대기"), ("doing", "진행"), ("reject", "반려"), ("cond", "조건부통과"), ("pass", "통과"), ("skip", "스킵"))}
        cnt["review"] = sum(1 for r in rows if r["in_review"])
        cnt["delay"] = sum(1 for r in rows if r["delay_days"] > 0)
        if cond.get("status_cd"):
            rows = [r for r in rows if r["status_cd"] == cond["status_cd"]]
        if cond.get("view") == "review":
            rows = [r for r in rows if r["in_review"]]
        elif cond.get("view") == "delay":
            rows = [r for r in rows if r["delay_days"] > 0]
        rows.sort(key=lambda r: (-r["delay_days"], r["plan_to"] or date.max, r["gate_seq"]))
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}, "badges": cnt}

    def jump_open(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("gate_seq") is None:
            raise Invalid("게이트를 고르십시오.")
        return {"program_id": "04-02", "key": {"gate_seq": rows[0]["gate_seq"]}}


_ = WbStage
