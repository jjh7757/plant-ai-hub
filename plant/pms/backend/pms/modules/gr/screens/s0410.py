"""04-10 리스크 (설계서 04 5.9절, 7.6절) — 프로젝트 안 리스크 목록 + 위험도 매트릭스 + 요약 카드.

- 프로젝트가 필수 조회조건이고 첫 줄에서 `require_project(…, "IS_VIEW")`를 판정한다. 머리(`head`)는 프로젝트 한 건이다.
- 응답 시트: `risks` 목록 / `matrix` 매트릭스 자료 — 틀이 그리지 못하는 매트릭스는 칸마다 `{prob(발생가능성 1~3), impact(영향정도 1~3), count, grade, score}` 아홉 줄로
  준다(해결을 뺀 관리·이슈를 센다, 조회조건과 상관없는 프로젝트 전체). 칸을 누르면 `prob`·`impact` 조건을 덮어 다시 조회하고 다시 누르면 푼다(화면이 한다).
- 요약 카드 넷은 건수 배지다: `attention`(주의 필요 = 관리 · 위험도 ≥ 설정 `rk.attention_score`) · `managing`(관리중) · `resolved`(해결) · `to_issue`(이슈 전환).
  배지를 누르면 `status_cd`·`attention` 조건이 덮인다.
- `해결된 리스크도 보기`(`include_resolved`, 기본 꺼짐)가 꺼져 있으면 해결을 뺀다. 상태 조건이 명시되면(`해결` 카드) 그것이 우선한다.
- 기본 정렬: 상태(관리 → 이슈 → 해결) → 위험도 큰 순 → 대응 기한. 행을 두 번 누르면 04-11, `이슈 보기`는 04-09(`open_issue`).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Invalid
from plant_common.screen import F, Head, Jump, ScreenContext, Sheet, screen

from ....screenbase import Badge, PmsScreen
from .. import risk as risk_mod
from ..models import RkRisk
from ..services import risk_summary
from ...sy.services import config
from ..uikit import project_head, risk_columns, risk_rows

MATRIX_COLS = [
    F("prob", "발생가능성", "int", readonly=True), F("impact", "영향정도", "int", readonly=True), F("count", "건수", "int", readonly=True),
    F("grade", "등급", readonly=True), F("score", "위험도", "int", readonly=True),
]


@screen("04-10")
class RiskScreen(PmsScreen):
    module = "gr"
    menu_cd = "PIN10"
    in_menu = True
    menu_label = "리스크"
    name = "리스크"
    kind = "처리"
    buttons = ["query"]
    badges = [
        Badge("attention", "주의 필요", {"attention": True, "status_cd": None, "prob": None, "impact": None}),
        Badge("managing", "관리중", {"attention": False, "status_cd": "@code:4024:관리", "prob": None, "impact": None}),
        Badge("resolved", "해결", {"attention": False, "status_cd": "@code:4024:해결", "prob": None, "impact": None}),
        Badge("to_issue", "이슈 전환", {"attention": False, "status_cd": "@code:4024:이슈", "prob": None, "impact": None}),
    ]
    cond = [F("pjt_seq", "프로젝트", "help", help="pjt", required=True), F("include_resolved", "해결된 리스크도 보기", "check")]
    cond_more = [F("status_cd", "상태", "code", major="4024"), F("attention", "주의 필요", "check"), F("prob", "발생가능성", "int"), F("impact", "영향정도", "int")]
    head = Head(key=["pjt_seq"], fields=[F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True)])
    jumps = [Jump(id="open", label="리스크 상세", target="04-11", from_="risks"), Jump(id="new", label="리스크 등록", target="04-11", from_="head"),
             Jump(id="open_issue", label="이슈 보기", target="04-09", from_="risks")]
    sheets = [
        Sheet(id="risks", label="리스크", key=["risk_seq"], columns=risk_columns(), editable=False, row_add=False, row_delete=False, dblclick_jump="open"),
        Sheet(id="matrix", label="위험도 매트릭스", key=["prob", "impact"], columns=MATRIX_COLS, editable=False, row_add=False, row_delete=False),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        pjt = int(cond["pjt_seq"])
        self.require_project(ctx, pjt, "IS_VIEW")
        summ = risk_summary(s, pjt_seqs=[pjt])
        q = select(RkRisk).where(RkRisk.pjt_seq == pjt)
        resolved = code("4024", "해결", session=s)
        if cond.get("status_cd"):
            q = q.where(RkRisk.status_cd == cond["status_cd"])
        elif not cond.get("include_resolved") and not cond.get("attention"):
            q = q.where(RkRisk.status_cd != resolved)
        if cond.get("attention"):
            q = q.where(RkRisk.status_cd == code("4024", "관리", session=s), RkRisk.score >= config("rk.attention_score", 6, session=s))
        if cond.get("prob"):
            q = q.where(RkRisk.prob == int(cond["prob"]))
        if cond.get("impact"):
            q = q.where(RkRisk.impact == int(cond["impact"]))
        rows = risk_rows(s, list(s.scalars(q)))
        badges = {"attention": summ["attention_count"], "managing": summ["managing_count"], "resolved": summ["resolved_count"], "to_issue": summ["to_issue_count"]}
        return {"head": project_head(s, pjt), "badges": badges, "sheets": {"risks": {"rows": rows}, "matrix": {"rows": risk_mod.matrix_rows(s, summ["matrix"])}}}

    def jump_open(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("risk_seq") is None:
            raise Invalid("리스크를 고르십시오.")
        return {"program_id": "04-11", "key": {"risk_seq": rows[0]["risk_seq"]}}

    def jump_open_issue(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("issue_seq") is None:
            raise Invalid("이 리스크에는 연결된 이슈가 없습니다.")
        return {"program_id": "04-09", "key": {"issue_seq": rows[0]["issue_seq"]}}

    def jump_new(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """[리스크 등록]: 프로젝트가 채워진 채로 04-11을 연다. `RK_EDIT` 권한이 없는 프로젝트면 거절한다."""
        from ..uikit import project_head as ph

        pjt = rows[0].get("pjt_seq") if rows else None
        if not pjt:
            raise Invalid("프로젝트를 먼저 조회하십시오.")
        self.require_project(ctx, int(pjt), "RK_EDIT")
        head = ph(ctx.session, int(pjt))
        head["status_text"] = "신규 리스크입니다."
        return {"program_id": "04-11", "init": {"head": head, "sheets": {}}}
