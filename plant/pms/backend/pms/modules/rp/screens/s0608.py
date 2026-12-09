"""06-08 배정현황 (프로젝트 안) (설계서 06 5.3절, 7.8절, 7.13절, 8.1·8.2절) — 프로젝트 화면. 메뉴 `PIN06`(PARTNER를 뺀 그룹). 실시간으로 읽고 조회만 한다.

막대 타임라인(완료율 채움, 예상완료 빗금, 겹침 칠, 실적공수 점, `Today` 선)은 공용 틀로 못 그린다 → `kind="custom"`, `component="PmsAssignTimeline"`.
화면 앱의 컴포넌트가 이 파일이 주는 자료를 그린다. 같은 자료를 틀의 표(트리 열)로도 읽을 수 있게 시트 `tree`의 열을 설계서 5.3절 표 그대로 정의했다.
계산은 `assign.assignment_tree`가 한다(줄과 칸의 뜻은 그 파일 머리 주석). 이 화면은 조건을 받아 그 처리를 부르는 얇은 층이다.

## 조회 `POST …/query`  요청 `{cond: {pjt_seq(필수), dept_seq?, org_basis?, user_name?, unit_seq?, only_open?, period_from?, period_to?, scale?}}`

- `org_basis` `현재 조직`(기본)·`당시 조직`, `only_open`(진행중 작업만. 기본 켬), `period_from`~`period_to`(실적공수와 작업 계획 기간이 겹치는 기준. 기본 이번 달), `scale`(`일`·`주`·`월`. 막대의 눈금 단위. 서버는 그대로 돌려줄 뿐이다).
- 첫 줄에서 `require_project(…, "PJ_VIEW")`(01 7.2절·8.3절)로 못 보는 프로젝트를 403으로 거절한다.

## 응답 `{head, sheets: {tree: {rows}}}`

`head` = `{pjt_seq(+pjt_no·pjt_nm), pjt_name, date_from, date_to, today, scale, org_basis, person_cnt, mh_total(부서 행 합 + 미등록 사번), has_provisional(`잠정 포함`)}`.
`tree.rows`의 줄은 깊이 우선 순서이고 칸은 `assign.py` 머리 주석의 표를 따른다: 부서 행 → 사람 행 → 작업 행(`bar`)·`배정 밖 공수` 줄, 맨 아래 `미배정` 묶음과 `미등록 사번` 묶음.
작업 행을 두 번 누르면 Jump `open_task`가 02-07 작업 상세 창(읽기)을 연다. 배정을 고치는 것은 02의 화면에서 한다.
"""

from __future__ import annotations

from plant_common import clock
from plant_common.errors import Invalid
from plant_common.screen import F, Head, Jump, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ....screenbase import PmsScreen
from .. import assign
from ..uikit import SCALE_OPTIONS, TREE_COLUMNS, org_basis_cond

HEAD_FIELDS = [
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True), F("date_from", "기간 시작", "date", readonly=True), F("date_to", "기간 끝", "date", readonly=True),
    F("today", "Today", "date", readonly=True), F("scale", "기간 단위", readonly=True), F("org_basis", "조직 기준", readonly=True),
    F("person_cnt", "사람 수", "int", readonly=True), F("mh_total", "실적공수(MH)", "qty", readonly=True), F("has_provisional", "잠정 포함", "check", readonly=True),
]


def period_of(cond: dict):
    lo, hi = cond.get("period_from"), cond.get("period_to")
    if not lo and not hi:
        return assign.default_period()
    d0, d1 = assign.default_period()
    lo, hi = lo or d0, hi or d1
    if lo > hi:
        raise Invalid("기간의 시작일이 끝일보다 늦습니다.")
    return lo, hi


@screen("06-08")
class AssignStatusScreen(PmsScreen):
    module = "rp"
    menu_cd = "PIN06"
    in_menu = True
    name = "배정현황"
    kind = "custom"
    component = "PmsAssignTimeline"
    buttons = ["query"]
    cond = [F("pjt_seq", "프로젝트", "help", help="pjt", required=True), F("dept_seq", "부서", "help", help="dept"), org_basis_cond(),
            F("user_name", "이름"), F("unit_seq", "호기", "int"), F("only_open", "진행중 작업만", "check", default=True),
            F("period_from", "기간", "date", default="this_month"), F("period_to", "기간", "date", default="this_month"),
            F("scale", "기간 단위", "select", options=SCALE_OPTIONS, default="일")]
    head = Head(key=["pjt_seq"], fields=HEAD_FIELDS)
    jumps = [Jump(id="open_task", label="작업 상세", target="02-07", from_="tree")]
    sheets = [Sheet(id="tree", label="배정현황", key=["row_id"], columns=TREE_COLUMNS, editable=False, row_add=False, row_delete=False,
                    dblclick_jump="open_task")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        from ...pj.models import PjProject

        s = ctx.session
        pjt = int(cond["pjt_seq"])
        self.require_project(ctx, pjt, "PJ_VIEW")
        lo, hi = period_of(cond)
        only_open = True if cond.get("only_open") is None else bool(cond["only_open"])
        res = assign.assignment_tree(s, viewer_user_seq=ctx.user.user_seq, pjt_seqs=[pjt], dept_seq=cond.get("dept_seq") or None,
                                     org_basis=cond.get("org_basis") or "현재", name=cond.get("user_name") or None, unit_seq=cond.get("unit_seq") or None,
                                     only_open=only_open, date_from=lo, date_to=hi, with_project=False, with_unassigned=True)
        head = {"pjt_seq": pjt, "pjt_name": s.get(PjProject, pjt).pjt_name, "date_from": lo, "date_to": hi, "today": clock.today(),
                "scale": cond.get("scale") or "일", "org_basis": f"{res['org_basis']} 조직", "person_cnt": res["person_cnt"], "mh_total": res["mh_total"],
                "has_provisional": res["has_provisional"]}
        fill_help(s, [head], "pjt_seq", "pjt")
        return {"head": head, "sheets": {"tree": {"rows": res["rows"]}}}

    def jump_open_task(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("task_seq") is None:
            raise Invalid("작업 행을 고르십시오.")
        return {"program_id": "02-07", "key": {"task_seq": rows[0]["task_seq"], "mode": "view"}}
