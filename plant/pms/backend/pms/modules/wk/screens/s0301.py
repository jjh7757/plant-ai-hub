"""03-01 내 작업 (설계서 03 5.1절, 8.1·8.2절) — 처리 화면. 메뉴 `MYW01`. 승인요청 창(03-02)은 `승인요청` 버튼의 입력 창이다(03 12절).

- 로그인한 사람이 담당자인 말단 작업. 종료 프로젝트는 빠지고 홀드는 `홀드 포함`을 켜야 보인다. 진행중 요청이 있는 작업, 100% 승인된 작업(`완료 포함`·`완료` 배지)은 기본 목록에서 빠진다.
- **줄 편집**(`Edit` → `Update`)은 시트를 편집 가능으로 두고 실적 시작일·실적 완료일·완료율 세 칸만 고칠 수 있게 한다. 저장은 7.1절 검사 뒤 작성 행에 쓰고 바로 반영되지 않는다
  (`is_draft`가 참인 줄은 작성 값이라 화면이 기울임으로 보인다). 오류는 `{block: sheet1, row, field}`로 돌려준다.
- `승인함 리스트 보기` 체크: 탭 `승인함`(시트 `sheet2`)이 채워지고 `내 작업` 탭은 비어 있다. 건수 배지는 두 묶음(`전체·시작전·진행중·지연·완료` / `req_…`)이다.
- 버튼: `작업시작`, `승인요청`(입력 창: `변경 전`·`변경 후`), `회수`(승인함 줄), `작업 상세`(02-07을 여는 응답 `open`. 02-07 화면은 02가 만든다), `엑셀 다운로드`(틀).
  `Over-run 등록`(03-03의 입력 창)·`Over-run 등록 취소`는 `overrun_ui.py`가 처리한다. 게이트 작업 줄은 `Edit`·`작업시작`·`승인요청`이 막힌다(`게이트 심사로 완료됩니다.`, 서버가 거절).
- 작업 이름을 두 번 누르면 03-07(실적 탭)로 Jump한다. 5.1절의 "02-07 내 작업 모드"는 02-07이 03-07을 탭으로 끼우므로 `작업 상세` 버튼의 `open`으로 연다.
"""

from __future__ import annotations

from plant_common.errors import FieldError, Forbidden, Invalid
from plant_common.screen import Action, F, Jump, ScreenContext, Sheet, Tab, screen

from ....screenbase import Badge, PmsScreen
from .. import actual, views
from ..common import task_by_seq
from ..overrun_ui import OverrunMixin, overrun_actions

COLS = [
    F("task_seq", "작업", "int", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("pjt_name", "프로젝트", readonly=True, width=200),
    F("pjt_no", "프로젝트번호", readonly=True, width=120),
    F("disp_id", "작업ID", readonly=True, width=70),
    F("task_name", "작업", readonly=True, width=240),
    F("task_flag_cd", "작업종류", "code", major="2005", readonly=True, width=70),
    F("module_name", "모듈", readonly=True, width=150),
    F("unit_text", "호기", readonly=True, width=50),
    F("proc_cd", "종류", "code", major="2006", readonly=True, width=60),
    F("approver_name", "승인자", readonly=True, width=80),
    F("work_status_cd", "작업상태", "code", major="3020", readonly=True, width=80),
    F("status_cd", "상태", "code", major="3010", readonly=True, width=70),
    F("delay_days", "지연(일)", "int", readonly=True, width=60),
    F("plan_from", "계획 시작일", "date", readonly=True, width=100),
    F("plan_to", "계획 완료일", "date", readonly=True, width=100),
    F("act_from", "실적 시작일", "date", width=100),
    F("act_to", "실적 완료일", "date", width=100),
    F("rate", "완료율", "int", width=70),
    F("deliv_mark", "산출물", readonly=True, width=60),
    F("overrun_text", "Over-run", readonly=True, width=110),
    F("overrun_days", "Over-run 일수", "int", readonly=True, hidden=True),
    F("req_text", "승인", readonly=True, width=70),
    F("is_draft", "작성 값", "check", readonly=True, hidden=True),
    F("is_gate", "게이트 작업", "check", readonly=True, hidden=True),
    F("has_act_start", "실적 시작 있음", "check", readonly=True, hidden=True),
    F("task_key", "작업 키", readonly=True, hidden=True),
]

BOX_COLS = [
    F("req_seq", "요청", "int", hidden=True),
    F("task_seq", "작업", "int", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("pjt_name", "프로젝트", readonly=True, width=200),
    F("disp_id", "작업ID", readonly=True, width=70),
    F("task_name", "작업", readonly=True, width=240),
    F("req_status_cd", "승인 상태", "code", major="3030", readonly=True, width=80),
    F("source_cd", "출처", "code", major="3040", readonly=True, width=110),
    F("change_text", "변경 전 → 변경 후", readonly=True, width=120),
    F("act_from", "실적 시작일", "date", readonly=True, width=100),
    F("act_to", "실적 완료일", "date", readonly=True, width=100),
    F("approver_name", "승인자", readonly=True, width=80),
    F("req_at", "승인요청일", "datetime", readonly=True, width=140),
    F("decided_at", "처리일", "datetime", readonly=True, width=140),
    F("decide_text", "처리 내용", readonly=True, width=240),
    F("can_withdraw", "회수 가능", "check", readonly=True, hidden=True),
]

REQUEST_PARAMS = [F("before_text", "변경 전", "textarea"), F("after_text", "변경 후", "textarea")]


@screen("03-01")
class MyTaskScreen(OverrunMixin, PmsScreen):
    module = "wk"
    menu_cd = "MYW01"
    in_menu = True
    menu_label = "내 작업"
    name = "내 작업"
    kind = "처리"
    badges = [
        Badge("all", "전체", {"status_cd": None}), Badge("todo", "시작전", {"status_cd": "@code:3010:시작전"}),
        Badge("doing", "진행중", {"status_cd": "@code:3010:진행중"}), Badge("delay", "지연", {"status_cd": "@code:3010:지연"}),
        Badge("done", "완료", {"status_cd": "@code:3010:완료"}),
        Badge("req_doing", "진행중(승인함)", {"approval_box": True, "req_status_cd": "@code:3030:진행중"}),
        Badge("req_withdrawn", "회수", {"approval_box": True, "req_status_cd": "@code:3030:회수"}),
        Badge("req_rejected", "반려", {"approval_box": True, "req_status_cd": "@code:3030:반려"}),
        Badge("req_approved", "승인완료", {"approval_box": True, "req_status_cd": "@code:3030:승인완료"}),
        Badge("req_all", "전체(승인함)", {"approval_box": True, "req_status_cd": None}),
    ]
    cond = [
        F("pjt_seq", "프로젝트", "help", help="pjt"),
        F("period_from", "기간", "date"),
        F("period_to", "기간", "date"),
        F("include_done", "완료 포함", "check", default=False),
        F("include_hold", "홀드 포함", "check", default=False),
        F("approval_box", "승인함 리스트 보기(진행중, 회수, 반려, 승인완료)", "check", default=False),
    ]
    cond_more = [F("status_cd", "상태", "code", major="3010"), F("req_status_cd", "승인 상태", "code", major="3030")]
    tabs = [Tab(id="t1", label="내 작업", blocks=["sheet1"]), Tab(id="t2", label="승인함", blocks=["sheet2"])]
    jumps = [Jump(id="open_actual", label="실적", target="03-07", from_="sheet1")]
    sheets = [
        Sheet(id="sheet1", label="내 작업", key=["task_seq"], columns=COLS, editable=True, row_add=False, row_delete=False, dblclick_jump="open_actual"),
        Sheet(id="sheet2", label="승인함", key=["req_seq"], columns=BOX_COLS, editable=False, row_add=False, row_delete=False),
    ]
    actions = [
        Action(id="start", label="작업시작", need="rw", scope="rows", ask="고른 줄의 실적 시작일을 오늘로 넣습니다. 승인 없이 바로 반영됩니다."),
        Action(id="request", label="승인요청", need="rw", scope="rows", params=REQUEST_PARAMS),
        Action(id="withdraw", label="회수", need="rw", scope="rows", ask="고른 요청을 회수하시겠습니까?"),
        *overrun_actions("rows"),
        Action(id="open_task", label="작업 상세", need="read", scope="rows"),
    ]
    buttons = ["query", "save"]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        rows, counts = views.my_task_rows(s, ctx, cond)
        box, bcounts = views.request_rows(s, ctx, cond)
        if cond.get("approval_box"):
            rows = []
        else:
            box = []
        return {"head": None, "sheets": {"sheet1": {"rows": rows}, "sheet2": {"rows": box}}, "badges": {**counts, **bcounts}}

    # ---- Update: 작성 행에 저장 (7.1절) ----
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict[str, list[dict]]) -> dict:
        s = ctx.session
        n = 0
        for i, r in enumerate(sheets.get("sheet1", [])):
            if r.get("_state") not in ("U", "A"):
                continue
            try:
                actual.save_draft(s, task_seq=int(r["task_seq"]), user_seq=ctx.user.user_seq, act_from=views.d_(r.get("act_from")),
                                  act_to=views.d_(r.get("act_to")), rate=r.get("rate") if r.get("rate") not in (None, "") else 0)
            except Invalid as e:
                raise Invalid(e.message, [FieldError("sheet1", i, f.field, f.message) for f in e.errors] or None) from None
            n += 1
        return {"key": {}, "message": f"{n}건 저장했습니다. 승인요청을 해야 반영됩니다."}

    # ---- 버튼 ----
    def action_start(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        done, blocked = views.run_each(s, views.need_rows(rows), lambda r: actual.start_task(s, task_seq=int(r["task_seq"]), user_seq=ctx.user.user_seq),
                                       lambda r: str(r.get("task_name") or r.get("task_seq")))
        return {"message": views.summary_message("작업시작", done, blocked), "result": {"done": len(done), "blocked": blocked}}

    def action_request(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        rows = views.need_rows(rows)
        seqs = [int(r["task_seq"]) for r in rows]
        files = None
        out = actual.request_approval(s, task_seqs=seqs, user_seq=ctx.user.user_seq, before_text=params.get("before_text"),
                                      after_text=params.get("after_text"), files=files)
        problems = out["blocked"] + out["skipped"]
        if not out["requested"] and problems:
            from plant_common.errors import Conflict

            raise Conflict("; ".join(f"{b['task_name']} — {b['reason']}" for b in problems))
        msg = f"{len(out['requested'])}건 승인요청했습니다."
        if problems:
            msg += f" {len(problems)}건은 건너뛰었습니다: " + "; ".join(f"{b['task_name']} — {b['reason']}" for b in problems)
        return {"message": msg, "result": out}

    def action_withdraw(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        reqs = [r for r in views.need_rows(rows) if r.get("req_seq")]
        if not reqs:
            raise Invalid("승인함 리스트에서 회수할 요청을 고르십시오.")
        done, blocked = views.run_each(s, reqs, lambda r: actual.withdraw(s, req_seq=int(r["req_seq"]), user_seq=ctx.user.user_seq),
                                       lambda r: str(r.get("task_name") or r.get("req_seq")))
        return {"message": views.summary_message("회수", done, blocked), "result": {"done": len(done), "blocked": blocked}}

    def action_open_task(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        if len(rows) != 1:
            raise Invalid("작업 한 줄을 고르십시오.")
        t = task_by_seq(ctx.session, int(rows[0]["task_seq"]))
        self.require_project(ctx, t.pjt_seq, "PJ_VIEW")
        return {"message": "", "open": {"program_id": "02-07", "key": {"task_seq": t.task_seq, "mode": "mine"}}}

    def jump_open_actual(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if len(rows) != 1:
            raise Invalid("작업 한 줄을 고르십시오.")
        t = task_by_seq(ctx.session, int(rows[0]["task_seq"]))
        self.require_project(ctx, t.pjt_seq, "PJ_VIEW")
        return {"key": {"task_seq": t.task_seq}}
