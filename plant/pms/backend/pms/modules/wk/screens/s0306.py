"""03-06 승인 요청 상세 (설계서 03 5.6절, 8.1절) — 03-04에서 작업을 누르면 열리는 상세. 메뉴는 여는 목록의 `PRJ04`·`MYW01`(메뉴에 없다).

머리 + 탭(값 비교 · 산출물 · 막힘 · 이력 · 첨부). 키 `{req_seq}`.

| 구역 | 구현 |
|---|---|
| 머리 | 프로젝트·작업ID·작업명·작업종류·호기·담당자·승인자·출처·승인 상태·승인요청일, `변경 전`·`변경 후` 글, ERP 근거 문구, 상태·작업상태·지연일수·열린 Over-run·열린 지연 이슈 번호, 막힘 문구 |
| 값 비교 | 시트 `values`: 계획 / 변경 전 / 변경 후 (ERP 출처면 넷째 줄 `ERP 제안`) × 실적 시작·완료·완료율 |
| 산출물 | 시트 `deliv`: 04 `deliv_required_check`(필요 종류·등록 여부·글 수·평가). 줄마다의 `평가`(04 `deliv_evaluate`) 버튼은 04의 부품이라 여기서 달지 않는다 |
| 막힘 | 시트 `blocks`: 05 `task_blockers`의 미결 NCR·경고 자재. `block_100`이면 머리 `block_text`가 문구를 준다 |
| 이력 | 시트 `history`: 이 작업의 요청 이력(`wk_actual_log`) |
| 첨부 | 시트 `files`: 04 `file_list`(주인 `승인 요청`) |
| 버튼 | `작업승인`·`작업반려`(진행중이고 내가 처리할 수 있을 때. 서버가 같은 검사를 한다). ERP 출처 요청은 `작업승인`에서 완료율·날짜를 고쳐 승인할 수 있다(이력 `승인자 수정`) |
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, F, Head, ScreenContext, Sheet, Tab, screen

from ....screenbase import PmsScreen
from .. import actual, judge
from ..common import (
    assignees, blockers, deliv_check, nm, task_by_seq, title_of, user_names,
)
from ..models import WkActualLog, WkActualReq, WkTaskState
from ..views import d_, overrun_text, unit_text

HEAD = [
    F("req_seq", "요청", "int", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("pjt_name", "프로젝트", readonly=True),
    F("disp_id", "작업ID", readonly=True),
    F("task_name", "작업명", readonly=True),
    F("task_flag_cd", "작업종류", "code", major="2005", readonly=True),
    F("unit_text", "호기", readonly=True),
    F("assignee_name", "담당자", readonly=True),
    F("approver_name", "승인자", readonly=True),
    F("source_cd", "출처", "code", major="3040", readonly=True),
    F("req_status_cd", "승인 상태", "code", major="3030", readonly=True),
    F("req_at", "승인요청일", "datetime", readonly=True),
    F("before_text", "변경 전", "textarea", readonly=True),
    F("after_text", "변경 후", "textarea", readonly=True),
    F("erp_basis", "ERP 근거", readonly=True),
    F("status_cd", "상태", "code", major="3010", readonly=True),
    F("work_status_cd", "작업상태", "code", major="3020", readonly=True),
    F("delay_days", "지연일수", "int", readonly=True),
    F("overrun_text", "Over-run", readonly=True),
    F("issue_seq", "지연 이슈", "int", readonly=True),
    F("block_text", "막힘", readonly=True),
    F("can_decide", "처리 가능", "check", readonly=True, hidden=True),
]
VALUE_COLS = [F("kind", "구분", readonly=True), F("act_from", "실적 시작", "date", readonly=True), F("act_to", "실적 완료", "date", readonly=True),
              F("rate", "완료율", "int", readonly=True), F("note", "비고", readonly=True)]
DELIV_COLS = [F("kind_name", "필요 종류", readonly=True), F("registered", "등록 여부", readonly=True), F("doc_count", "산출물 글 수", "int", readonly=True),
              F("eval", "평가", readonly=True)]
BLOCK_COLS = [F("kind", "구분", readonly=True), F("label", "번호·품명", readonly=True), F("detail", "내용", readonly=True)]
HIST_COLS = [F("acted_at", "일시", "datetime", readonly=True), F("actor_name", "처리자", readonly=True), F("action", "처리", readonly=True),
             F("values_text", "값", readonly=True), F("comment", "내용", readonly=True)]
FILE_COLS = [F("file_name", "파일", readonly=True), F("size_bytes", "크기", "int", readonly=True), F("uploaded_by_name", "올린 사람", readonly=True),
             F("uploaded_at", "올린 일시", "datetime", readonly=True)]


@screen("03-06")
class RequestDetailScreen(PmsScreen):
    module = "wk"
    menu_cd = ("PRJ04", "MYW01")
    name = "승인 요청 상세"
    kind = "처리"
    buttons = ["query"]
    cond = [F("req_seq", "요청", "int", hidden=True)]
    head = Head(key=["req_seq"], fields=HEAD)
    tabs = [Tab(id="t1", label="값 비교", blocks=["values"]), Tab(id="t2", label="산출물", blocks=["deliv"]), Tab(id="t3", label="막힘", blocks=["blocks"]),
            Tab(id="t4", label="이력", blocks=["history"]), Tab(id="t5", label="첨부", blocks=["files"])]
    sheets = [Sheet(id=i, label=l, key=[], columns=c, editable=False, row_add=False, row_delete=False) for i, l, c in (
        ("values", "값 비교", VALUE_COLS), ("deliv", "산출물", DELIV_COLS), ("blocks", "막힘", BLOCK_COLS), ("history", "이력", HIST_COLS),
        ("files", "첨부", FILE_COLS))]
    actions = [
        Action(id="approve", label="작업승인", need="rw", scope="doc", params=[
            F("text", "작업승인 내용", "textarea"), F("edit_rate", "고친 완료율(ERP 출처만)", "int"),
            F("edit_act_from", "고친 실적 시작일(ERP 출처만)", "date"), F("edit_act_to", "고친 실적 완료일(ERP 출처만)", "date")]),
        Action(id="reject", label="작업반려", need="rw", scope="doc", params=[F("text", "작업반려 내용", "textarea", required=True)]),
    ]

    def _req(self, ctx: ScreenContext, cond: dict, key: dict | None) -> WkActualReq | None:
        seq = (key or {}).get("req_seq") or cond.get("req_seq")
        if not seq:
            return None
        r = ctx.session.get(WkActualReq, int(seq))
        if r is None:
            raise NotFound("요청을 찾을 수 없습니다.")
        self.require_project(ctx, r.pjt_seq, "PJ_VIEW")
        return r

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        r = self._req(ctx, cond, key)
        if r is None:
            return {"head": None, "sheets": {}}
        t = task_by_seq(s, r.task_seq)
        from ...pj.models import PjProject

        p = s.get(PjProject, r.pjt_seq)
        users = user_names(s, [r.requester_seq, r.approver_seq, *assignees(s, t.task_seq)])
        st = s.get(WkTaskState, t.task_seq)
        ov = judge.open_overruns(s, t.pjt_seq).get(t.task_seq)
        bl = (blockers(s, [t.task_key]).get(t.task_key) or {})
        info = deliv_check(s, [t.task_seq]).get(t.task_seq) or {}
        from ..common import cd as _cd

        block_text = None
        if bl.get("block_100"):
            nos = ", ".join(str(n.get("ncr_no")) for n in (bl.get("ncrs") or []))
            block_text = f"미결 NCR {nos}가 있어 100%로 올릴 수 없습니다. NCR이 종결되면 승인할 수 있습니다."
        can = (nm(r.req_status_cd) == "진행중" and (r.approver_seq == ctx.user.user_seq or (p.pm_user_seq == ctx.user.user_seq)))
        head = {"req_seq": r.req_seq, "pjt_seq": r.pjt_seq, "pjt_name": p.pjt_name, "disp_id": t.wbs_no or str(t.disp_id or ""), "task_name": title_of(s, t),
                "task_flag_cd": t.task_flag_cd, "unit_text": unit_text(t), "assignee_name": ", ".join(users.get(a, "") for a in assignees(s, t.task_seq)),
                "approver_name": users.get(r.approver_seq), "source_cd": r.source_cd, "req_status_cd": r.req_status_cd, "req_at": r.req_at,
                "before_text": r.before_text, "after_text": r.after_text, "erp_basis": r.erp_basis,
                "status_cd": st.status_cd if st else t.status_cd, "work_status_cd": st.work_status_cd if st else t.prog_status_cd,
                "delay_days": st.delay_days if st else 0, "overrun_text": overrun_text(ov), "issue_seq": st.delay_issue_seq if st else None,
                "block_text": block_text, "can_decide": bool(can)}
        values = [{"kind": "계획(현재 계획)", "act_from": t.plan_from, "act_to": t.plan_to, "rate": None, "note": None},
                  {"kind": "변경 전(마지막 승인 값)", "act_from": r.before_from, "act_to": r.before_to, "rate": r.before_rate, "note": None},
                  {"kind": "변경 후(요청 값)", "act_from": r.act_from, "act_to": r.act_to, "rate": r.rate, "note": "완료율이 낮아집니다" if r.rate_down_yn else None}]
        if nm(r.source_cd) == "ERP 제작 실적":
            from ..models import WkErpActual

            e = s.get(WkErpActual, r.erp_actual_seq) if r.erp_actual_seq else None
            values.append({"kind": "ERP 제안", "act_from": r.erp_from, "act_to": r.erp_to, "rate": r.erp_rate,
                           "note": f"통지 {e.notice_no if e else '-'}, 최근 실적 {e.last_result_at if e and e.last_result_at else '-'}"})
        blocks = [{"kind": "미결 NCR", "label": n.get("ncr_no"), "detail": f"{n.get('status')} · {n.get('disp_kind')} · {n.get('age_days')}일 경과"} for n in bl.get("ncrs") or []]
        blocks += [{"kind": "경고 자재", "label": m.get("item_name"), "detail": f"{m.get('alert_kind')} {m.get('days')}일"} for m in bl.get("mats") or []]
        hist_users = {}
        logs = list(s.scalars(select(WkActualLog).where(WkActualLog.task_seq == t.task_seq).order_by(WkActualLog.log_seq)))
        hist_users = user_names(s, [g.actor_seq for g in logs])
        history = [{"acted_at": g.acted_at, "actor_name": hist_users.get(g.actor_seq), "action": g.action, "values_text": _vals_text(g.values_json),
                    "comment": g.comment} for g in logs]
        files = []
        try:
            from pms.modules.gr import services as gr

            files = list(gr.file_list(s, owner_kind="승인 요청", owner_key=r.req_seq) or [])
        except ImportError:
            pass
        deliv = [{"kind_name": info.get("kind_name"), "registered": ("O" if info.get("registered") else "X") if info.get("is_required") else "—",
                  "doc_count": info.get("doc_count"), "eval": info.get("eval")}] if info else []
        return {"head": head, "sheets": {"values": {"rows": values}, "deliv": {"rows": deliv}, "blocks": {"rows": blocks},
                                         "history": {"rows": history}, "files": {"rows": files}}}

    def action_approve(self, ctx: ScreenContext, key, rows, params: dict) -> dict:
        r = self._req(ctx, {}, key)
        if r is None:
            raise Invalid("요청을 고르십시오.")
        edit = {k[5:]: v for k, v in (("edit_rate", params.get("edit_rate")), ("edit_act_from", params.get("edit_act_from")),
                                       ("edit_act_to", params.get("edit_act_to"))) if v not in (None, "")} or None
        if edit and "rate" in edit:
            edit["rate"] = int(edit["rate"])
        out = actual.approve(ctx.session, req_seq=r.req_seq, user_seq=ctx.user.user_seq, text=params.get("text") or None, edit=edit)
        return {"message": "작업승인했습니다.", "result": out}

    def action_reject(self, ctx: ScreenContext, key, rows, params: dict) -> dict:
        r = self._req(ctx, {}, key)
        if r is None:
            raise Invalid("요청을 고르십시오.")
        out = actual.reject(ctx.session, req_seq=r.req_seq, user_seq=ctx.user.user_seq, text=params.get("text") or "")
        return {"message": "작업반려했습니다.", "result": out}


def _vals_text(js: str | None) -> str | None:
    import json

    if not js:
        return None
    v = json.loads(js)
    return f"실적 시작 {v.get('act_from') or '-'} · 완료 {v.get('act_to') or '-'} · {v.get('rate')}%"
