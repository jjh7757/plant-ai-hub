"""03-04 프로젝트 작업 승인 — 작업 승인 요청 목록 (설계서 03 5.4절, 8.1절). 메뉴 `PRJ04`. 작업승인·작업반려 창(03-05)은 두 버튼의 입력 창이다(03 12절).

- 보이는 범위: 내가 승인자인 요청 + 내가 PM인 프로젝트의 요청(`wk.pm_can_approve_all`). `전체 프로젝트 보기`는 읽기 전용으로 01 `visible_projects` 범위를 보인다(`can_handle` 거짓인 줄).
- 건수 배지 `진행중·반려·승인완료·전체`(기본 진행중). 조회조건 출처·승인요청일 기간(기본 최근 30일, 진행중은 기간과 상관없이 모두).
- `작업승인`·`작업반려`는 여러 줄을 한 번에 처리한다. 한 줄이라도 검사(7.3절)에 걸리면 그 줄만 되돌리고 나머지를 처리한 뒤 걸린 줄과 사유를 알린다
  (하나도 처리하지 못하면 그 오류를 그대로 돌려준다: 403·409·422). PM이 지정 승인자 대신 처리하면 이력에 `PM 대리 처리`가 남는다.
- 정렬은 승인요청일 오름차순. 작업을 두 번 누르면 승인 요청 상세(03-06)로 간다.
"""

from __future__ import annotations

from plant_common.screen import Action, F, Jump, ScreenContext, Sheet, screen
from plant_common.errors import Invalid

from ....screenbase import Badge, PmsScreen
from .. import actual, views

COLS = [
    F("req_seq", "요청", "int", hidden=True),
    F("task_seq", "작업", "int", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("pjt_name", "프로젝트", readonly=True, width=200),
    F("disp_id", "작업ID", readonly=True, width=70),
    F("task_name", "작업", readonly=True, width=240),
    F("task_flag_cd", "작업종류", "code", major="2005", readonly=True, width=70),
    F("req_status_cd", "상태", "code", major="3030", readonly=True, width=80),
    F("source_cd", "출처", "code", major="3040", readonly=True, width=110),
    F("deliv_mark", "산출물 필수", readonly=True, width=80),
    F("deliv_eval", "산출물 평가", readonly=True, width=80),
    F("plan_from", "계획 시작일", "date", readonly=True, width=100),
    F("plan_to", "계획 완료일", "date", readonly=True, width=100),
    F("act_from", "실적 시작일", "date", readonly=True, width=100),
    F("act_to", "실적 완료일", "date", readonly=True, width=100),
    F("before_rate", "변경 전 완료율", "int", readonly=True, width=80),
    F("rate", "완료율", "int", readonly=True, width=70),
    F("locked", "막힘(100%)", "check", readonly=True, width=70),
    F("overrun_text", "Over-run", readonly=True, width=110),
    F("requester_name", "승인요청자", readonly=True, width=90),
    F("approver_name", "승인자", readonly=True, width=80),
    F("req_at", "승인요청일", "datetime", readonly=True, width=140),
    F("can_handle", "처리 가능", "check", readonly=True, hidden=True),
]


@screen("03-04")
class TaskApprovalScreen(PmsScreen):
    module = "wk"
    menu_cd = "PRJ04"
    in_menu = True
    menu_label = "프로젝트 작업 승인"
    name = "프로젝트 작업 승인"
    kind = "처리"
    badges = [
        Badge("doing", "진행중", {"req_status_cd": "@code:3030:진행중"}), Badge("rejected", "반려", {"req_status_cd": "@code:3030:반려"}),
        Badge("approved", "승인완료", {"req_status_cd": "@code:3030:승인완료"}), Badge("all", "전체", {"req_status_cd": None}),
    ]
    cond = [
        F("pjt_seq", "프로젝트", "help", help="pjt"),
        F("source_cd", "출처", "code", major="3040"),
        F("req_from", "승인요청일", "date"),
        F("req_to", "승인요청일", "date"),
        F("all_projects", "전체 프로젝트 보기", "check", default=False),
        F("req_status_cd", "상태", "code", major="3030", default="3030002"),
    ]
    jumps = [Jump(id="open_detail", label="승인 요청 상세", target="03-06", from_="sheet1")]
    sheets = [Sheet(id="sheet1", label="작업 승인 요청 목록", key=["req_seq"], columns=COLS, editable=False, row_add=False, row_delete=False,
                    dblclick_jump="open_detail")]
    actions = [
        Action(id="approve", label="작업승인", need="rw", scope="rows", params=[F("text", "작업승인 내용", "textarea")]),
        Action(id="reject", label="작업반려", need="rw", scope="rows", params=[F("text", "작업반려 내용", "textarea", required=True)]),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        rows, counts = views.approval_rows(ctx.session, ctx, cond)
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}, "badges": counts}

    def _decide(self, ctx: ScreenContext, rows: list[dict], fn, verb: str) -> dict:
        s = ctx.session
        done, blocked = views.run_each(s, views.need_rows(rows), fn, lambda r: str(r.get("task_name") or r.get("req_seq")))
        return {"message": views.summary_message(verb, done, blocked), "result": {"done": len(done), "blocked": blocked}}

    def action_approve(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        return self._decide(ctx, rows, lambda r: actual.approve(s, req_seq=int(r["req_seq"]), user_seq=ctx.user.user_seq,
                                                              text=(params.get("text") or None)), "작업승인")

    def action_reject(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        return self._decide(ctx, rows, lambda r: actual.reject(s, req_seq=int(r["req_seq"]), user_seq=ctx.user.user_seq,
                                                             text=params.get("text") or ""), "작업반려")

    def jump_open_detail(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if len(rows) != 1 or not rows[0].get("req_seq"):
            raise Invalid("요청 한 줄을 고르십시오.")
        return {"key": {"req_seq": int(rows[0]["req_seq"])}}
