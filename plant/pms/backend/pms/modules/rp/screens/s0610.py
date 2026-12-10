"""06-10 사용자 배정현황 (설계서 06 5.3절, 7.8절, 7.12절, 8.1절) — 여러 프로젝트에 걸친 사람별 배정. 메뉴 `USR02`(SYSADMIN·EXEC·PMO·PM·GENERAL). 실시간.

06-08과 같은 부품(`assign.assignment_tree`)이다. 다른 점: 프로젝트가 필수가 아니다(비우면 01 `visible_projects` 안의 모든 프로젝트), 작업 행의 작업명 앞에 프로젝트명이 붙고
`pjt_seq`·`pjt_name` 열이 있다, `미배정` 묶음은 없다(사람이 기준이다), 완료된 작업도 보인다(`진행중 작업만` 조건이 이 화면에는 없다).
**프로젝트는 볼 수 있는 것만**(5.0절·7.12절) — 못 보는 프로젝트를 골라도 그 프로젝트의 줄은 나오지 않는다.

`kind="custom"`, `component="PmsAssignTimeline"`: 06-08과 같은 컴포넌트다. 응답 모양도 06-08과 같다(`{head, sheets: {tree: {rows}}}`, 줄 칸은 `assign.py` 머리 주석).
`head` = `{date_from, date_to, today, scale, org_basis, person_cnt, mh_total, has_provisional, pjt_seq(고른 프로젝트, 없으면 null)}`.

조회조건: 부서(하위 포함. 기본 내 부서 `my_dept`)·프로젝트(하나 고르기. 비우면 전체)·이름 검색·조직 기준·기간 단위·`Today`, 그리고 실적공수를 세는 기간(`period_from`~`period_to`, 기본 이번 달).
일반 작업(03, 2차)은 이 화면에 넣지 않는다.
"""

from __future__ import annotations

from plant_common import clock
from plant_common.errors import Invalid
from plant_common.screen import F, Head, Jump, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ....screenbase import PmsScreen
from .. import assign
from ..uikit import SCALE_OPTIONS, TREE_COLUMNS, org_basis_cond
from .s0608 import period_of

HEAD_FIELDS = [
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True), F("date_from", "기간 시작", "date", readonly=True), F("date_to", "기간 끝", "date", readonly=True),
    F("today", "Today", "date", readonly=True), F("scale", "기간 단위", readonly=True), F("org_basis", "조직 기준", readonly=True),
    F("person_cnt", "사람 수", "int", readonly=True), F("mh_total", "실적공수(MH)", "qty", readonly=True), F("has_provisional", "잠정 포함", "check", readonly=True),
]


@screen("06-10")
class UserAssignScreen(PmsScreen):
    module = "rp"
    menu_cd = "USR02"
    in_menu = True
    name = "사용자 배정현황"
    kind = "custom"
    component = "PmsAssignTimeline"
    buttons = ["query"]
    cond = [F("dept_seq", "부서", "help", help="dept", default="my_dept"), F("pjt_seq", "프로젝트", "help", help="pjt"), F("user_name", "이름"),
            org_basis_cond(), F("scale", "기간 단위", "select", options=SCALE_OPTIONS, default="일"),
            F("period_from", "기간", "date", default="this_month"), F("period_to", "기간", "date", default="this_month")]
    head = Head(key=[], fields=HEAD_FIELDS)
    jumps = [Jump(id="open_task", label="작업 상세", target="02-07", from_="tree")]
    sheets = [Sheet(id="tree", label="사용자 배정현황", key=["row_id"], columns=TREE_COLUMNS, editable=False, row_add=False, row_delete=False,
                    dblclick_jump="open_task")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        lo, hi = period_of(cond)
        pjt = cond.get("pjt_seq")
        res = assign.assignment_tree(s, viewer_user_seq=ctx.user.user_seq, pjt_seqs=[int(pjt)] if pjt else None, dept_seq=cond.get("dept_seq") or None,
                                     org_basis=cond.get("org_basis") or "현재", name=cond.get("user_name") or None, only_open=False, date_from=lo,
                                     date_to=hi, with_project=True, with_unassigned=False)
        head = {"pjt_seq": int(pjt) if pjt else None, "date_from": lo, "date_to": hi, "today": clock.today(), "scale": cond.get("scale") or "일",
                "org_basis": f"{res['org_basis']} 조직", "person_cnt": res["person_cnt"], "mh_total": res["mh_total"], "has_provisional": res["has_provisional"]}
        fill_help(s, [head], "pjt_seq", "pjt")
        return {"head": head, "sheets": {"tree": {"rows": res["rows"]}}}

    def jump_open_task(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("task_seq") is None:
            raise Invalid("작업 행을 고르십시오.")
        return {"program_id": "02-07", "key": {"task_seq": rows[0]["task_seq"], "mode": "view"}}
