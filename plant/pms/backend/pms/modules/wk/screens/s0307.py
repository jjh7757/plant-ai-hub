"""03-07 실적 탭 (설계서 03 5.7절, 8.1·8.2절) — 02의 작업 상세 창(02-07) 안에 끼우는 탭. 02-07이 Jump로 열고 02는 `task_seq`를 넘긴다. 메뉴는 `PIN04`·`MYW01`(메뉴에 없다).

머리 + 탭(Over-run · 원인 패널 · 요청 이력 · 댓글). 키 `{task_seq}`(조회조건 `task_seq` 또는 `task_key`도 된다).

| 구역 | 구현 |
|---|---|
| 현재 값 | 머리 읽기 칸: 승인된 실적 시작·완료·완료율, 상태, 작업상태, 지연 구분·일수, 계획 진척률(현재 계획), 예상 완료·여유(02 `fc_to`·`total_float`) |
| 실적 입력 | 머리 입력 칸 `act_from`·`act_to`·`rate`·`memo`(`시작 (실적)`·`완료 (실적)`·완료율·메모). 완료율 `-`·`+`(10씩)는 화면 앱의 몫 |
| 진행 중 요청 | 머리 `pending_text`(`승인 대기 중 (요청일)` + 값). 서버는 진행중 요청이 있으면 저장을 막는다(409) |
| Over-run / 원인 패널 / 요청 이력 / 댓글 | 시트 `overruns`·`blocks`·`history`·`comments`. `Over-run 등록` 버튼은 Over-run 묶음이 단다 |
| 누가 무엇을 하나 | 담당자: `저장` = 작성 행에 저장(출처 담당자), `승인요청` = 저장한 작성 행을 요청. PM·지정 승인자: `저장` = 출처 `PM 입력` 요청을 만들어 바로 승인(`본인 입력 승인`). 그 밖: 읽기만(`can_edit` 거짓, 저장 403) |
| 게이트 작업 | `can_edit` 거짓, `msg` = `게이트 심사로 완료됩니다.`. 요약 행: 입력 없이 말단 수·완료·지연·계획 진척률만(`leaf_*`) |
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock

from plant_common.errors import Conflict, FieldError, Forbidden, Invalid, NotFound
from plant_common.screen import Action, F, Head, ScreenContext, Sheet, Tab, screen

from ....screenbase import PmsScreen
from .. import actual, judge
from ..common import (
    assignees, blockers, children_map, cd, rate1, is_gate_task, is_leaf_alone, load_tasks, nm, project_of, task_by_key, task_by_seq, title_of, user_names,
)
from ..models import WkActualLog, WkActualReq, WkOverrun, WkTaskState
from ..overrun_ui import OverrunMixin, overrun_actions
from ..progress import aggregate, current_plan_nodes
from ..views import d_, overrun_text

HEAD = [
    F("task_seq", "작업", "int", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("pjt_name", "프로젝트", readonly=True),
    F("task_label", "작업", readonly=True),
    F("approved_from", "승인된 실적 시작", "date", readonly=True),
    F("approved_to", "승인된 실적 완료", "date", readonly=True),
    F("approved_rate", "승인된 완료율", "int", readonly=True),
    F("status_cd", "상태", "code", major="3010", readonly=True),
    F("work_status_cd", "작업상태", "code", major="3020", readonly=True),
    F("delay_type_cd", "지연 구분", "code", major="3050", readonly=True),
    F("delay_days", "지연일수", "int", readonly=True),
    F("plan_rate", "계획 진척률", "rate", readonly=True),
    F("fc_to", "예상 완료", "date", readonly=True),
    F("total_float", "여유(일)", "int", readonly=True),
    F("leaf_total", "말단 수", "int", readonly=True),
    F("leaf_done", "완료 수", "int", readonly=True),
    F("leaf_delay", "지연 수", "int", readonly=True),
    F("pending_text", "진행 중 요청", readonly=True),
    F("pending_req_seq", "진행 중 요청 키", "int", readonly=True, hidden=True),
    F("msg", "안내", readonly=True),
    F("can_edit", "입력 가능", "check", readonly=True, hidden=True),
    F("input_mode", "입력 방식", readonly=True, hidden=True),
    F("act_from", "시작 (실적)", "date"),
    F("act_to", "완료 (실적)", "date"),
    F("rate", "완료율", "int"),
    F("memo", "메모", "textarea"),
]
OV_COLS = [F("reg_at", "등록일", "datetime", readonly=True), F("overrun_days", "추가 필요 기간(일)", "int", readonly=True),
           F("expect_finish", "예상 완료일", "date", readonly=True), F("cause_cd", "원인", "code", major="3060", readonly=True),
           F("status_cd", "상태", "code", major="3070", readonly=True), F("summary", "요약", readonly=True)]
BLOCK_COLS = [F("kind", "구분", readonly=True), F("label", "번호·품명", readonly=True), F("detail", "내용", readonly=True)]
HIST_COLS = [F("acted_at", "일시", "datetime", readonly=True), F("actor_name", "처리자", readonly=True), F("action", "처리", readonly=True),
             F("values_text", "값", readonly=True), F("comment", "내용", readonly=True)]
CMT_COLS = [F("user_name", "작성자", readonly=True), F("created_at", "일시", "datetime", readonly=True), F("body", "내용", readonly=True)]


@screen("03-07")
class ActualTabScreen(OverrunMixin, PmsScreen):
    module = "wk"
    menu_cd = ("PIN04", "MYW01")
    name = "실적"
    kind = "입력"
    buttons = ["query", "save"]
    cond = [F("task_seq", "작업", "int", hidden=True), F("task_key", "작업 키", hidden=True)]
    head = Head(key=["task_seq"], fields=HEAD)
    tabs = [Tab(id="t1", label="Over-run", blocks=["overruns"]), Tab(id="t2", label="원인 패널", blocks=["blocks"]),
            Tab(id="t3", label="요청 이력", blocks=["history"]), Tab(id="t4", label="댓글", blocks=["comments"])]
    sheets = [Sheet(id=i, label=l, key=[], columns=c, editable=False, row_add=False, row_delete=False) for i, l, c in (
        ("overruns", "Over-run", OV_COLS), ("blocks", "원인 패널", BLOCK_COLS), ("history", "요청 이력", HIST_COLS), ("comments", "댓글", CMT_COLS))]
    actions = [
        Action(id="start", label="작업시작", need="rw", scope="doc", ask="실적 시작일을 오늘로 넣습니다. 승인 없이 바로 반영됩니다."),
        Action(id="request", label="승인요청", need="rw", scope="doc", params=[F("before_text", "변경 전", "textarea"), F("after_text", "변경 후", "textarea")]),
        *overrun_actions("doc"),
        Action(id="comment", label="댓글 저장", need="rw", scope="doc", params=[F("body", "댓글", "textarea", required=True)]),
    ]

    # ---- 조회 ----
    def _task(self, ctx: ScreenContext, cond: dict, key: dict | None):
        k = key or {}
        seq, tkey = k.get("task_seq") or cond.get("task_seq"), k.get("task_key") or cond.get("task_key")
        if seq:
            return task_by_seq(ctx.session, int(seq))
        if tkey:
            return task_by_key(ctx.session, str(tkey))
        return None

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        t = self._task(ctx, cond, key)
        if t is None:
            return {"head": None, "sheets": {}}
        self.require_project(ctx, t.pjt_seq, "PJ_VIEW")
        p = project_of(s, t.pjt_seq)
        st = s.get(WkTaskState, t.task_seq)
        tasks = load_tasks(s, t.pjt_seq)
        leaf = is_leaf_alone(s, t)
        gate = leaf and is_gate_task(s, t.task_seq)
        plan = aggregate(current_plan_nodes(s, tasks, clock.today())).get(t.task_seq)
        draft = s.scalars(select(WkActualReq).where(WkActualReq.task_seq == t.task_seq, WkActualReq.req_status_cd == cd(s, "3030", "작성"))).first()
        doing = s.scalars(select(WkActualReq).where(WkActualReq.task_seq == t.task_seq, WkActualReq.req_status_cd == cd(s, "3030", "진행중"))).first()
        role = actual.input_role(s, ctx.user.user_seq, t, p) if leaf and not gate else None
        done = (t.done_rate or 0) >= 100
        can_edit = bool(role) and not done and doing is None and nm(p.mgmt_status_cd) not in ("종료", "홀드")
        shown = draft if (draft is not None and role == "담당자") else None
        msg = "게이트 심사로 완료됩니다." if gate else (None if not leaf else ("승인 대기 중입니다." if doing else None))
        head = {"task_seq": t.task_seq, "pjt_seq": t.pjt_seq, "pjt_name": p.pjt_name, "task_label": f"{t.wbs_no or t.disp_id or ''} {title_of(s, t)}".strip(),
                "approved_from": t.act_from, "approved_to": t.act_to, "approved_rate": int(t.done_rate or 0),
                "status_cd": st.status_cd if st else t.status_cd, "work_status_cd": st.work_status_cd if st else t.prog_status_cd,
                "delay_type_cd": st.delay_type_cd if st else None, "delay_days": st.delay_days if st else 0,
                "plan_rate": float(rate1(plan)) if plan is not None else None, "fc_to": t.fc_to, "total_float": t.total_float,
                "leaf_total": st.leaf_total if st else None, "leaf_done": st.leaf_done if st else None, "leaf_delay": st.leaf_delay if st else None,
                "pending_text": (f"승인 대기 중 ({doing.req_at:%Y-%m-%d}): 실적 시작 {doing.act_from or '-'} · 완료 {doing.act_to or '-'} · {doing.rate}%" if doing else None),
                "pending_req_seq": doing.req_seq if doing else None, "msg": msg, "can_edit": can_edit, "input_mode": role or "",
                "act_from": shown.act_from if shown else t.act_from, "act_to": shown.act_to if shown else t.act_to,
                "rate": shown.rate if shown else int(t.done_rate or 0), "memo": shown.memo if shown else None}
        ovs = [{"reg_at": o.reg_at, "overrun_days": o.overrun_days, "expect_finish": o.expect_finish, "cause_cd": o.cause_cd, "status_cd": o.status_cd,
                "summary": overrun_text(o)} for o in s.scalars(select(WkOverrun).where(WkOverrun.task_seq == t.task_seq).order_by(WkOverrun.overrun_seq.desc()))]
        bl = blockers(s, [t.task_key]).get(t.task_key) or {} if leaf else {}
        blocks = [{"kind": "미결 NCR", "label": n.get("ncr_no"), "detail": f"{n.get('status')} · {n.get('disp_kind')} · {n.get('age_days')}일 경과"} for n in bl.get("ncrs") or []]
        blocks += [{"kind": "경고 자재", "label": m.get("item_name"), "detail": f"{m.get('alert_kind')} {m.get('days')}일"} for m in bl.get("mats") or []]
        logs = list(s.scalars(select(WkActualLog).where(WkActualLog.task_seq == t.task_seq).order_by(WkActualLog.log_seq.desc())))
        users = user_names(s, [g.actor_seq for g in logs])
        from .s0306 import _vals_text

        history = [{"acted_at": g.acted_at, "actor_name": users.get(g.actor_seq), "action": g.action, "values_text": _vals_text(g.values_json),
                    "comment": g.comment} for g in logs]
        comments = []
        try:
            from pms.modules.gr import services as gr

            comments = list(gr.comment_list(s, owner_kind="TASK", owner_key=str(t.task_seq)) or [])
        except ImportError:
            pass
        return {"head": head, "sheets": {"overruns": {"rows": ovs}, "blocks": {"rows": blocks}, "history": {"rows": history}, "comments": {"rows": comments}}}

    # ---- 저장: 담당자 = 작성 행, PM·지정 승인자 = 바로 승인 ----
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        if not head or not head.get("task_seq"):
            raise Invalid("작업을 정해야 합니다.")
        t = task_by_seq(s, int(head["task_seq"]))
        p = project_of(s, t.pjt_seq)
        if not is_leaf_alone(s, t):
            raise Conflict(actual.NOT_INPUT)
        role = actual.input_role(s, ctx.user.user_seq, t, p)
        if role is None:
            raise Forbidden("이 작업의 실적을 입력할 수 없습니다. 담당자, PM, 지정 승인자만 입력합니다.")
        af, at = d_(head.get("act_from")), d_(head.get("act_to"))
        rate = head.get("rate") if head.get("rate") not in (None, "") else 0
        try:
            if role == "담당자":
                actual.save_draft(s, task_seq=t.task_seq, user_seq=ctx.user.user_seq, act_from=af, act_to=at, rate=rate, memo=head.get("memo"))
                msg = "저장했습니다. 승인요청을 해야 반영됩니다."
            else:
                actual.pm_input(s, task_seq=t.task_seq, user_seq=ctx.user.user_seq, act_from=af, act_to=at, rate=rate, memo=head.get("memo"))
                msg = "저장하고 바로 승인했습니다(본인 입력 승인)."
        except Invalid as e:
            raise Invalid(e.message, [FieldError("head", None, f.field, f.message) for f in e.errors] or None) from None
        return {"key": {"task_seq": t.task_seq}, "message": msg}

    def _mine(self, ctx: ScreenContext, key) -> int:
        seq = (key or {}).get("task_seq")
        if not seq:
            raise Invalid("작업을 정해야 합니다.")
        return int(seq)

    def action_start(self, ctx: ScreenContext, key, rows, params: dict) -> dict:
        out = actual.start_task(ctx.session, task_seq=self._mine(ctx, key), user_seq=ctx.user.user_seq)
        return {"message": "실적 시작일을 오늘로 넣었습니다.", "result": {"act_from": out["act_from"]}}

    def action_request(self, ctx: ScreenContext, key, rows, params: dict) -> dict:
        out = actual.request_approval(ctx.session, task_seqs=[self._mine(ctx, key)], user_seq=ctx.user.user_seq, before_text=params.get("before_text"),
                                      after_text=params.get("after_text"))
        problems = out["blocked"] + out["skipped"]
        if not out["requested"]:
            raise Conflict("; ".join(b["reason"] for b in problems) or "승인요청할 수 없습니다.")
        return {"message": "승인요청했습니다.", "result": out}

    def action_comment(self, ctx: ScreenContext, key, rows, params: dict) -> dict:
        s = ctx.session
        t = task_by_seq(s, self._mine(ctx, key))
        self.require_project(ctx, t.pjt_seq, "PJ_VIEW")
        from pms.modules.gr import services as gr

        out = gr.comment_add(s, owner_kind="TASK", owner_key=str(t.task_seq), pjt_seq=t.pjt_seq, body=params["body"], user_seq=ctx.user.user_seq)
        return {"message": "댓글을 저장했습니다.", "result": out}
