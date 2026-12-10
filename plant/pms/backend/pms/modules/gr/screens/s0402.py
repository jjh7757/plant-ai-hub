"""04-02 게이트 상세 (설계서 04 5.2·5.3절, 7.1~7.3절, 8.3절) — 게이트 하나의 창. 04-01·04-04에서 연다. 공용 틀에는 창이 없어 탭으로 열린다.
04-03의 심사 요청 창·판정 창·스킵 창은 이 화면의 `Action(params=[…])` 입력 창이다.

머리: 게이트 명·PM·계획 종료일·실적 종료일·상태·차수·대기/완료·점검 현황·필수 산출물 미등록·심사 보고서·승인자·점검자·종합 의견. 머리의 숨은 `can_actions`는 지금
이 사람이 누를 수 있는 버튼 id 목록(쉼표)이고, `block_text`는 판정 창의 막힘 표시(7.2절)다. 서버는 어느 버튼이든 다시 판정한다.
탭(PSO 점검은 2차라 만들지 않는다): `t1` Gate 점검 현황(GR 블로커·점검 대상 작업 `tasks`·체크리스트 `checks`) / `t2` 심사 이력(`reviews`, 차수별 점검 항목 `review_checks`,
처리 이력 `gate_hist`) / `t3` 조건(`conds`).

- 조회: 판정 전이고 `심사중`이 아니면 열 때마다 작업 행을 02와 맞추고 참고값·제안값을 다시 읽는다(5.2절 규칙 2, 7.1절).
- 저장: `tasks`·`checks`의 `U` 행은 결과·의견, `checks`의 `A`·`D`는 PM의 항목 더하기·빼기. 머리의 `overall_opinion`(점검 내용)·`checker_user_seq`(점검자, PM만).
  `conds`는 심사 중에 승인자가 조건 초안을 저장한다(조건부통과 판정은 이 초안을 쓴다. 입력 창 하나로 조건 여러 줄을 받을 수 없어 조건 시트를 먼저 저장하고 판정한다).
- 버튼: `request`(심사 요청·재심사 요청)·`withdraw`·`approve`(Gate 승인)·`skip`·`report_upload`/`report_download`·`prefill_conds`·`cond_report`·`cond_confirm`·`cond_return`
  ·`attach_add`/`attach_download`(점검 항목·조건 첨부. 파일 내용은 `file_data` base64).
"""

from __future__ import annotations

import base64
import binascii
from datetime import date

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, Option, ScreenContext, Sheet, Tab, check_updated_at, screen

from ....lookups import fill_help
from ....screenbase import PmsScreen
from ...sy.access import can
from .. import gate as G
from .. import gate_check as C
from .. import gate_review as R
from .. import gate_view as V
from .. import qutil as q
from ..models import DvFile, DvFileVer, GrCheck, GrCondition, GrGate, GrGateHist, GrReview, IsIssue
from ..services import file_get, file_list, file_put

HEAD = [
    F("gate_seq", "게이트", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True),
    F("gate_label", "게이트 명", readonly=True), F("pm_name", "PM", readonly=True),
    F("plan_to", "계획 종료일", "date", readonly=True), F("act_to", "실적 종료일", "date", readonly=True),
    F("status_text", "상태", readonly=True), F("status_cd", "상태 코드", "code", major="4001", readonly=True, hidden=True),
    F("cur_review_no", "차수", "int", readonly=True), F("wait_cnt", "대기", "int", readonly=True), F("done_cnt", "완료", "int", readonly=True),
    F("check_text", "점검 현황", readonly=True), F("progress", "전체 진행률", "int", readonly=True),
    F("deliv_missing_cnt", "필수 산출물 미등록", "int", readonly=True),
    F("report_text", "심사 보고서", readonly=True), F("report_ver", "버전", readonly=True), F("report_by", "등록자", readonly=True),
    F("report_at", "등록일", "datetime", readonly=True),
    F("approver_name", "승인자", readonly=True), F("checker_user_seq", "점검자", "help", help="user"), F("decided_on", "승인일", "date", readonly=True),
    F("overall_opinion", "점검 내용", "textarea"), F("reject_reason", "직전 반려 사유", readonly=True),
    F("warn_text", "경고", "textarea", readonly=True), F("block_text", "통과가 막힌 사유", "textarea", readonly=True),
    F("can_actions", "가능한 처리", hidden=True), F("updated_at", "최종작업일시", "datetime", readonly=True, hidden=True),
]
RESULT = dict(type="code", major="4003")
TASK_COLS = [
    F("check_seq", "점검", "int", hidden=True), F("task_seq", "작업", "int", hidden=True),
    F("task_label", "작업명", readonly=True, width=240), F("unit_label", "호기", readonly=True, width=70),
    F("plan_to", "계획 종료일", "date", readonly=True, width=90), F("assignee_name", "담당자", readonly=True, width=80),
    F("act_to", "실적 종료일", "date", readonly=True, width=90), F("status_text", "상태", readonly=True, width=70),
    F("deliv_kind", "산출물", readonly=True, width=110), F("registered", "등록 산출물", readonly=True, width=80),
    F("criteria", "점검 기준", readonly=True, width=200), F("opinion", "의견", width=200),
    F("suggest_cd", "제안", readonly=True, width=60, **RESULT), F("result_cd", "결과", width=60, **RESULT),
    F("checked", "점검", readonly=True, width=50), F("attach_cnt", "첨부", "int", readonly=True, width=50),
]
CHECK_COLS = [
    F("check_seq", "점검", "int", hidden=True), F("area_cd", "영역", "code", major="4004", width=80, key_edit=True),
    F("item_name", "점검 항목", width=200, key_edit=True), F("criteria", "점검 기준", width=240, key_edit=True),
    F("ref_value", "참고값", readonly=True, width=240), F("is_required", "필수", "check", readonly=True, width=50),
    F("opinion", "의견", width=200), F("suggest_cd", "제안", readonly=True, width=60, **RESULT), F("result_cd", "결과", width=60, **RESULT),
    F("checked", "점검", readonly=True, width=50), F("is_user_added", "추가 항목", "check", readonly=True, width=60),
    F("attach_cnt", "첨부", "int", readonly=True, width=50),
]
REVIEW_COLS = [
    F("review_seq", "차수", "int", hidden=True), F("gate_label", "GR 단계", readonly=True, width=160), F("review_no", "차수", "int", readonly=True, width=50),
    F("status_cd", "진행상태", "code", major="4002", readonly=True, width=70), F("req_at", "승인요청일", "datetime", readonly=True, width=140),
    F("req_name", "요청자", readonly=True, width=80), F("decided_on", "판정일", "date", readonly=True, width=90),
    F("approver_name", "승인자", readonly=True, width=80), F("decision_opinion", "판정 의견", readonly=True, width=240),
    F("report_text", "보고서", readonly=True, width=180), F("check_text", "점검 결과", readonly=True, width=140),
    F("req_opinion", "요청 의견", readonly=True, width=200), F("warn_text", "요청 때 경고", readonly=True, width=200),
]
RCHECK_COLS = [
    F("check_seq", "점검", "int", hidden=True), F("review_no", "차수", "int", readonly=True, width=50), F("area_cd", "영역", "code", major="4004", readonly=True, width=80),
    F("item_name", "점검 항목", readonly=True, width=200), F("ref_value", "참고값", readonly=True, width=200),
    F("result_cd", "결과", readonly=True, width=60, **RESULT), F("opinion", "의견", readonly=True, width=200),
]
HIST_COLS = [
    F("hist_seq", "이력", "int", hidden=True), F("acted_at", "일시", "datetime", readonly=True, width=140), F("acted_by_name", "처리자", readonly=True, width=80),
    F("review_no", "차수", "int", readonly=True, width=50), F("action", "동작", readonly=True, width=90),
    F("from_status_cd", "이전 상태", "code", major="4001", readonly=True, width=70), F("to_status_cd", "이후 상태", "code", major="4001", readonly=True, width=70),
    F("opinion", "의견", readonly=True, width=300),
]
COND_COLS = [
    F("cond_seq", "조건", "int", hidden=True), F("sort_no", "순번", "int", readonly=True, width=50), F("cond_text", "조건 내용", width=260),
    F("owner_user_seq", "담당", "help", help="user", width=100), F("due_date", "기한", "date", width=90),
    F("status_cd", "상태", "code", major="4006", readonly=True, width=70), F("done_text", "이행 내용", readonly=True, width=200),
    F("done_on", "이행일", "date", readonly=True, width=90), F("confirmed_name", "확인자", readonly=True, width=80),
    F("confirmed_on", "확인일", "date", readonly=True, width=90), F("overdue_issue_label", "연결 이슈", readonly=True, width=70),
    F("overdue_issue_seq", "연결 이슈 키", "int", hidden=True), F("is_draft", "초안", "check", readonly=True, width=50),
    F("attach_cnt", "첨부", "int", readonly=True, width=50),
]
BLOCKER_COLS = [
    F("issue_seq", "이슈", "int", hidden=True), F("issue_label", "ID", readonly=True, width=60), F("title", "제목", readonly=True, width=300),
    F("status_cd", "상태", "code", major="4011", readonly=True, width=70), F("action_user_name", "조치자", readonly=True, width=80),
]
FILE_PARAMS = [F("file_name", "파일명", required=True), F("file_data", "파일 내용(base64)", "textarea", required=True)]


def _sheet(sid: str, label: str, key: str, cols: list, **kw) -> Sheet:
    base = dict(editable=False, row_add=False, row_delete=False)
    base.update(kw)
    return Sheet(id=sid, label=label, key=[key], columns=cols, **base)


def _data(params: dict) -> bytes:
    try:
        return base64.b64decode(params.get("file_data") or "", validate=True)
    except (binascii.Error, ValueError):
        raise Invalid("파일 내용이 base64 글이 아닙니다.") from None


@screen("04-02")
class GateDetailScreen(PmsScreen):
    module = "gr"
    menu_cd = ("PIN05", "MFG01")
    in_menu = False
    name = "게이트 상세"
    kind = "입력"
    buttons = ["query", "save"]
    cond = [F("gate_seq", "게이트", "int")]
    head = Head(key=["gate_seq"], fields=HEAD)
    tabs = [Tab(id="t1", label="Gate 점검 현황", blocks=["blockers", "tasks", "checks"]),
            Tab(id="t2", label="심사 이력", blocks=["reviews", "review_checks", "gate_hist"]), Tab(id="t3", label="조건", blocks=["conds"])]
    sheets = [
        _sheet("blockers", "GR 블로커", "issue_seq", BLOCKER_COLS, dblclick_jump="open_issue"),
        _sheet("tasks", "점검 대상 작업", "check_seq", TASK_COLS, editable=True, dblclick_jump="open_task"),
        _sheet("checks", "체크리스트", "check_seq", CHECK_COLS, editable=True, row_add=True, row_delete=True),
        _sheet("reviews", "심사 이력", "review_seq", REVIEW_COLS), _sheet("review_checks", "차수별 점검 항목", "check_seq", RCHECK_COLS),
        _sheet("gate_hist", "처리 이력", "hist_seq", HIST_COLS), _sheet("conds", "조건", "cond_seq", COND_COLS, editable=True, row_add=True, row_delete=True),
    ]
    jumps = [Jump(id="open_issue", label="이슈 보기", target="04-09", from_="blockers"), Jump(id="open_task", label="작업 상세", target="02-07", from_="tasks")]
    actions = [
        Action(id="request", label="심사 요청", need="rw", scope="doc", params=[F("req_opinion", "요청 의견", "textarea", required=True)]),
        Action(id="withdraw", label="회수", need="rw", scope="doc", ask="심사 요청을 회수하시겠습니까?"),
        Action(id="approve", label="Gate 승인", need="rw", scope="doc", params=[
            F("decision", "판정", "select", required=True, options=[Option(value=n, label=n) for n in R.DECISIONS]),
            F("decided_on", "판정일", "date", required=True, default="today"), F("opinion", "종합 의견", "textarea")]),
        Action(id="skip", label="스킵", need="rw", scope="doc", params=[F("reason", "사유", "textarea", required=True)]),
        Action(id="prefill_conds", label="필수 산출물 조건 채우기", need="rw", scope="doc"),
        Action(id="report_upload", label="올리기", need="rw", scope="doc", params=FILE_PARAMS),
        Action(id="report_download", label="보고서 내려받기", need="read", scope="doc"),
        Action(id="cond_report", label="이행 보고", need="rw", scope="rows", params=[F("done_text", "이행 내용", "textarea", required=True)]),
        Action(id="cond_confirm", label="확인", need="rw", scope="rows", ask="이행을 확인하시겠습니까?"),
        Action(id="cond_return", label="되돌림", need="rw", scope="rows", params=[F("opinion", "의견", "textarea", required=True)]),
        Action(id="attach_add", label="첨부 올리기", need="rw", scope="rows", params=FILE_PARAMS),
        Action(id="attach_download", label="첨부 내려받기", need="read", scope="rows"),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        seq = (key or {}).get("gate_seq") or cond.get("gate_seq")
        if not seq:
            return {"head": None, "sheets": {}}
        g = G.get(s, int(seq))
        self.require_project(ctx, g.pjt_seq, "IS_VIEW")
        if self._may_refresh(s, g, ctx.user.user_seq):
            C.refresh(s, g, ctx.user.user_seq)
        return {"head": self._head(s, g, ctx.user.user_seq), "sheets": self._sheets(s, g)}

    @staticmethod
    def _may_refresh(s, g: GrGate, user: int) -> bool:
        """권한 점검 10: 조회가 DB를 고치는 `refresh`(작업 행 맞추기·참고값·제안값)는 점검 결과를 고칠 수 있는 사람(`GR_CHECK` + 행 조건)이 열 때만 돈다.
        설계서 5.2절 규칙 2의 "열 때마다 맞춘다"는 고칠 사람이 여는 경우다. 조회 권한만 있는 사람의 조회는 저장된 값을 그대로 본다."""
        if not can(s, user, g.pjt_seq, "GR_CHECK"):
            return False
        try:
            C.check_right(s, g, user)
        except (Forbidden, Conflict):
            return False
        return True

    def _can_actions(self, s, g: GrGate, user: int) -> list[str]:
        p = q.project(s, g.pjt_seq)
        out = []
        if g.is_void:
            return out
        live = g.status_cd in (G.st(s, "진행"), G.st(s, "반려"))
        rv = R.current_review(s, g) if g.in_review else None
        if user == p.pm_user_seq:
            if live and not g.in_review:
                out.append("request")
            if g.in_review:
                out.append("withdraw")
        if rv is not None and user == rv.approver_user_seq:
            out += ["approve", "prefill_conds"]
        if live and not g.in_review and user == G.approver_of(s, g, p):
            out.append("skip")
        try:
            C.check_right(s, g, user)
            out.append("save")
        except Exception:  # noqa: BLE001  권한·상태가 안 되면 저장 버튼이 없다
            pass
        return out

    def _head(self, s, g: GrGate, user: int) -> dict:
        p = q.project(s, g.pjt_seq)
        rep = R.report_info(s, g)
        prev = s.scalars(select(GrReview).where(GrReview.gate_seq == g.gate_seq, GrReview.status_cd == code("4002", "반려", session=s))
                         .order_by(GrReview.review_no.desc())).first()
        rv = R.current_review(s, g) if g.in_review else None
        blocks = R.pass_blocks(s, g, g.cur_review_no) if g.in_review else {}
        warn = rv.warn_text if rv is not None else "; ".join(R.request_warnings(s, g)) if G.st(s, "진행") == g.status_cd or g.status_cd == G.st(s, "반려") else None
        plan = G.plan_to_of(s, g)
        h = {
            "gate_seq": g.gate_seq, "pjt_seq": g.pjt_seq, "gate_label": f"{q.gate_label(g)} ({p.pjt_name})", "pm_name": q.user_name(s, p.pm_user_seq),
            "plan_to": plan, "act_to": g.decided_on if g.status_cd in G.ended_cds(s) else None, "status_text": V.status_text(s, g), "status_cd": g.status_cd,
            "cur_review_no": g.cur_review_no, "wait_cnt": g.cnt_none, "done_cnt": g.cnt_pass + g.cnt_partial + g.cnt_fail,
            "check_text": f"Pass {g.cnt_pass} · Partial {g.cnt_partial} · Fail {g.cnt_fail} · 미점검 {g.cnt_none} ({G.progress(g)}%)", "progress": G.progress(g),
            "deliv_missing_cnt": len(R.deliv_missing(s, g)),
            "report_text": rep["file_name"] if rep else None, "report_ver": f"v{rep['ver_no']}" if rep else None,
            "report_by": rep["uploaded_by_name"] if rep else None, "report_at": rep["uploaded_at"] if rep else None,
            "approver_name": q.user_name(s, G.approver_of(s, g, p), system_label="미지정"), "checker_user_seq": g.checker_user_seq, "decided_on": g.decided_on,
            "overall_opinion": g.overall_opinion, "reject_reason": prev.decision_opinion if prev else None, "warn_text": warn or None,
            "block_text": "\n".join(blocks[k] for k in sorted(blocks)) or None, "can_actions": ",".join(self._can_actions(s, g, user)),
            "updated_at": g.updated_at,
        }
        fill_help(s, [h], "checker_user_seq", "user")
        return h

    def _attach_counts(self, s, kind: str, keys: list[int]) -> dict[str, int]:
        if not keys:
            return {}
        rows = s.scalars(select(DvFile).where(DvFile.owner_kind_cd == code("4032", kind, session=s), DvFile.owner_key.in_([str(k) for k in keys]),
                                              DvFile.is_deleted == False))  # noqa: E712
        out: dict[str, int] = {}
        for f in rows:
            out[f.owner_key] = out.get(f.owner_key, 0) + 1
        return out

    def _sheets(self, s, g: GrGate) -> dict:
        review = G.active_review_no(s, g)
        rows = list(s.scalars(select(GrCheck).where(GrCheck.gate_seq == g.gate_seq, GrCheck.review_no == review).order_by(GrCheck.sort_no, GrCheck.check_seq)))
        kind_task = code("4005", "점검 대상 작업", session=s)
        ac = self._attach_counts(s, "게이트 점검", [r.check_seq for r in rows])
        info = C.task_info(s, g, [r.task_seq for r in rows if r.task_seq])
        users = V._user_names(s, [i["assignee_seq"] for i in info.values()])
        tasks_out, checks_out = [], []
        for r in rows:
            base = {"check_seq": r.check_seq, "opinion": r.opinion, "result_cd": r.result_cd, "suggest_cd": r.suggest_cd,
                    "checked": "완료" if r.result_cd else "등록", "attach_cnt": ac.get(str(r.check_seq), 0)}
            if r.kind_cd == kind_task:
                i = info.get(r.task_seq)
                t = i["task"] if i else None
                tasks_out.append({**base, "task_seq": r.task_seq, "task_label": q.task_label(t) or r.item_name,
                                  "unit_label": (f"{t.unit_seq}호기" if t is not None and t.unit_seq else "공통"), "plan_to": t.plan_to if t else None,
                                  "assignee_name": users.get(i["assignee_seq"]) if i else None, "act_to": t.act_to if t else None,
                                  "status_text": i["status"] if i else None, "deliv_kind": i["deliv_kind"] if i else None,
                                  "registered": ("O" if i and i["registered"] else "—"), "criteria": i["criteria"] if i else r.criteria})
            else:
                checks_out.append({**base, "area_cd": r.area_cd, "item_name": r.item_name, "criteria": r.criteria, "ref_value": r.ref_value,
                                   "is_required": bool(r.is_required), "is_user_added": bool(r.is_user_added)})
        reviews =list(s.scalars(select(GrReview).where(GrReview.gate_seq == g.gate_seq).order_by(GrReview.review_no)))
        ver_info = {}
        vers = [r.report_file_ver_seq for r in reviews if r.report_file_ver_seq]
        if vers:
            for v, f in s.execute(select(DvFileVer, DvFile).join(DvFile, DvFile.file_seq == DvFileVer.file_seq).where(DvFileVer.file_ver_seq.in_(vers))).all():
                ver_info[v.file_ver_seq] = f"{f.file_name} v{v.ver_no}"
        names = V._user_names(s, [r.req_by for r in reviews] + [r.approver_user_seq for r in reviews])
        review_rows = [{"review_seq": r.review_seq, "gate_label": q.gate_label(g), "review_no": r.review_no, "status_cd": r.status_cd, "req_at": r.req_at,
                        "req_name": names.get(r.req_by), "decided_on": r.decided_on, "approver_name": names.get(r.approver_user_seq),
                        "decision_opinion": r.decision_opinion, "report_text": ver_info.get(r.report_file_ver_seq),
                        "check_text": f"Pass {r.snap_pass} · Partial {r.snap_partial} · Fail {r.snap_fail}", "req_opinion": r.req_opinion,
                        "warn_text": r.warn_text} for r in reviews]
        rc = [{"check_seq": c.check_seq, "review_no": c.review_no, "area_cd": c.area_cd, "item_name": c.item_name, "ref_value": c.ref_value,
               "result_cd": c.result_cd, "opinion": c.opinion}
              for c in s.scalars(select(GrCheck).where(GrCheck.gate_seq == g.gate_seq, GrCheck.review_no >= 1).order_by(GrCheck.review_no, GrCheck.sort_no, GrCheck.check_seq))]
        hn = list(s.scalars(select(GrGateHist).where(GrGateHist.gate_seq == g.gate_seq).order_by(GrGateHist.hist_seq)))
        hu = V._user_names(s, [h.acted_by for h in hn])
        hist_rows = [{"hist_seq": h.hist_seq, "acted_at": h.acted_at, "acted_by_name": hu.get(h.acted_by) or "시스템", "review_no": h.review_no,
                      "action": HIST_LABEL.get(h.action, h.action), "from_status_cd": h.from_status_cd, "to_status_cd": h.to_status_cd, "opinion": h.opinion} for h in hn]
        conds = list(s.scalars(select(GrCondition).where(GrCondition.gate_seq == g.gate_seq).order_by(GrCondition.review_no, GrCondition.sort_no, GrCondition.cond_seq)))
        cu = V._user_names(s, [c.confirmed_by for c in conds])
        issue_no = {i.issue_seq: i.issue_no for i in s.scalars(select(IsIssue).where(IsIssue.issue_seq.in_([c.overdue_issue_seq for c in conds if c.overdue_issue_seq] or [-1])))}
        cac = self._attach_counts(s, "게이트 조건", [c.cond_seq for c in conds])
        draft_ids = {c.cond_seq for c in R.drafts(s, g)}
        cond_rows = [{"cond_seq": c.cond_seq, "sort_no": c.sort_no, "cond_text": c.cond_text, "owner_user_seq": c.owner_user_seq, "due_date": c.due_date,
                      "status_cd": c.status_cd, "done_text": c.done_text, "done_on": c.done_on, "confirmed_name": cu.get(c.confirmed_by),
                      "confirmed_on": c.confirmed_on, "overdue_issue_seq": c.overdue_issue_seq,
                      "overdue_issue_label": q.issue_label(issue_no[c.overdue_issue_seq]) if c.overdue_issue_seq in issue_no else None,
                      "is_draft": c.cond_seq in draft_ids, "attach_cnt": cac.get(str(c.cond_seq), 0)} for c in conds]
        fill_help(s, cond_rows, "owner_user_seq", "user")
        blk = R._unresolved_blockers(s, g)
        bu = V._user_names(s, [i.action_user_seq for i in blk])
        blocker_rows = [{"issue_seq": i.issue_seq, "issue_label": q.issue_label(i.issue_no), "title": i.title, "status_cd": i.status_cd,
                         "action_user_name": bu.get(i.action_user_seq)} for i in blk]
        return {"blockers": {"rows": blocker_rows}, "tasks": {"rows": tasks_out}, "checks": {"rows": checks_out},
                "reviews": {"rows": review_rows}, "review_checks": {"rows": rc}, "gate_hist": {"rows": hist_rows}, "conds": {"rows": cond_rows}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        h = head or {}
        if not h.get("gate_seq"):
            raise Invalid("게이트를 조회한 뒤 저장하십시오.")
        g = G.get(s, int(h["gate_seq"]))
        if h.get("updated_at"):
            check_updated_at(g, h["updated_at"])
        rows, added, removed = [], [], []
        for sid in ("tasks", "checks"):
            for r in sheets.get(sid, []):
                st = r.get("_state")
                if st == "U":
                    rows.append({"check_seq": r.get("check_seq"), "result_cd": r.get("result_cd"), "opinion": r.get("opinion")})
                elif st == "A" and sid == "checks":
                    added.append({"area_cd": r.get("area_cd"), "item_name": r.get("item_name"), "criteria": r.get("criteria")})
                elif st == "D" and sid == "checks":
                    removed.append(int(r["check_seq"]))
        kw: dict = {}
        if "overall_opinion" in h and (h["overall_opinion"] or None) != (g.overall_opinion or None):
            kw["overall_opinion"] = h["overall_opinion"]
        if "checker_user_seq" in h and h["checker_user_seq"] != g.checker_user_seq:
            kw["checker_user_seq"] = h["checker_user_seq"]
        msgs = []
        if rows or added or removed or kw:
            self.require_project(ctx, g.pjt_seq, "GR_CHECK")
            n = C.save_results(s, gate_seq=g.gate_seq, user_seq=ctx.user.user_seq, rows=rows, added=added, removed=removed, **kw)
            msgs.append(f"점검 결과 {n['saved']}건, 항목 더함 {n['added']}건, 뺌 {n['removed']}건")
        crow = [r for r in sheets.get("conds", []) if r.get("_state") in ("A", "U", "D")]
        if crow:
            self.require_project(ctx, g.pjt_seq, "GR_APPROVE")
            n = R.save_conditions(s, gate_seq=g.gate_seq, user_seq=ctx.user.user_seq, rows=crow)
            msgs.append(f"조건 더함 {n['added']}건, 고침 {n['updated']}건, 뺌 {n['removed']}건")
        return {"key": {"gate_seq": g.gate_seq}, "message": ("저장했습니다. " + " / ".join(msgs)) if msgs else "바뀐 내용이 없습니다."}

    # ---------- 버튼 ----------
    def _g(self, ctx, key, need: str | None) -> GrGate:
        g = G.get(ctx.session, (key or {}).get("gate_seq"))
        self.require_project(ctx, g.pjt_seq, need)
        return g

    def action_request(self, ctx, key, rows, params):
        g = self._g(ctx, key, "GR_REQUEST")
        r = R.request_review(ctx.session, gate_seq=g.gate_seq, user_seq=ctx.user.user_seq, opinion=params.get("req_opinion"))
        msg = f"{r['review_no']}차 심사를 요청했습니다." + (f" 경고: {', '.join(r['warnings'])} — 판정에서 통과가 막힐 수 있습니다." if r["warnings"] else "")
        return {"message": msg, "result": r, "key": {"gate_seq": g.gate_seq}}

    def action_withdraw(self, ctx, key, rows, params):
        g = self._g(ctx, key, "GR_REQUEST")
        r = R.withdraw(ctx.session, gate_seq=g.gate_seq, user_seq=ctx.user.user_seq)
        return {"message": "심사 요청을 회수했습니다.", "result": r, "key": {"gate_seq": g.gate_seq}}

    def action_approve(self, ctx, key, rows, params):
        g = self._g(ctx, key, "GR_APPROVE")
        r = R.decide(ctx.session, gate_seq=g.gate_seq, user_seq=ctx.user.user_seq, decision=params.get("decision"), decided_on=params.get("decided_on"),
                     opinion=params.get("opinion"))
        return {"message": f"{params.get('decision')}으로 판정했습니다.", "result": r, "key": {"gate_seq": g.gate_seq}}

    def action_skip(self, ctx, key, rows, params):
        g = self._g(ctx, key, "GR_APPROVE")
        r = R.skip(ctx.session, gate_seq=g.gate_seq, user_seq=ctx.user.user_seq, reason=params.get("reason"))
        return {"message": "게이트를 스킵했습니다.", "result": r, "key": {"gate_seq": g.gate_seq}}

    def action_prefill_conds(self, ctx, key, rows, params):
        g = self._g(ctx, key, "GR_APPROVE")
        n = R.prefill_conditions(ctx.session, gate_seq=g.gate_seq, user_seq=ctx.user.user_seq)
        return {"message": f"산출물 등록 조건 {n}건을 채웠습니다. 기한을 넣어 저장하십시오.", "key": {"gate_seq": g.gate_seq}}

    def action_report_upload(self, ctx, key, rows, params):
        g = self._g(ctx, key, "GR_CHECK")
        r = R.upload_report(ctx.session, gate_seq=g.gate_seq, user_seq=ctx.user.user_seq, file_name=params["file_name"], data=_data(params))
        return {"message": f"심사 보고서 v{r['ver_no']}을 올렸습니다.", "result": {"file_seq": r["file_seq"], "ver_no": r["ver_no"]}, "key": {"gate_seq": g.gate_seq}}

    def action_report_download(self, ctx, key, rows, params):
        g = self._g(ctx, key, "IS_VIEW")
        rep = R.report_info(ctx.session, g)
        if rep is None:
            raise NotFound("올린 심사 보고서가 없습니다.")
        r = file_get(ctx.session, file_seq=rep["file_seq"], user_seq=ctx.user.user_seq)
        return {"message": "파일을 가져왔습니다.", "result": {"file_name": r["file_name"], "content_type": r["content_type"], "size_bytes": r["size_bytes"],
                                                          "data_b64": base64.b64encode(r["data"]).decode("ascii")}}

    def _cond_row(self, ctx, rows) -> GrCondition:
        if not rows or rows[0].get("cond_seq") is None:
            raise Invalid("조건을 고르십시오.")
        c = ctx.session.get(GrCondition, int(rows[0]["cond_seq"]))
        if c is None:
            raise NotFound("조건을 찾을 수 없습니다.")
        return c

    def action_cond_report(self, ctx, key, rows, params):
        c = self._cond_row(ctx, rows)
        g = G.get(ctx.session, c.gate_seq)
        self.require_project(ctx, g.pjt_seq, "IS_VIEW")
        R.cond_report(ctx.session, cond_seq=c.cond_seq, user_seq=ctx.user.user_seq, done_text=params.get("done_text"))
        return {"message": "이행을 보고했습니다.", "key": {"gate_seq": g.gate_seq}}

    def action_cond_confirm(self, ctx, key, rows, params):
        c = self._cond_row(ctx, rows)
        g = G.get(ctx.session, c.gate_seq)
        self.require_project(ctx, g.pjt_seq, "GR_REQUEST" if ctx.user.user_seq == q.project(ctx.session, g.pjt_seq).pm_user_seq else "GR_APPROVE")
        R.cond_confirm(ctx.session, cond_seq=c.cond_seq, user_seq=ctx.user.user_seq)
        return {"message": "조건 이행을 확인했습니다.", "key": {"gate_seq": g.gate_seq}}

    def action_cond_return(self, ctx, key, rows, params):
        c = self._cond_row(ctx, rows)
        g = G.get(ctx.session, c.gate_seq)
        self.require_project(ctx, g.pjt_seq, "GR_REQUEST" if ctx.user.user_seq == q.project(ctx.session, g.pjt_seq).pm_user_seq else "GR_APPROVE")
        R.cond_return(ctx.session, cond_seq=c.cond_seq, user_seq=ctx.user.user_seq, opinion=params.get("opinion"))
        return {"message": "조건을 되돌렸습니다.", "key": {"gate_seq": g.gate_seq}}

    # ---------- 첨부 (점검 항목·조건) ----------
    def _attach_owner(self, ctx, rows) -> tuple[str, int, GrGate]:
        r = rows[0] if rows else {}
        s = ctx.session
        if r.get("check_seq") is not None:
            c = s.get(GrCheck, int(r["check_seq"]))
            if c is not None:
                return "게이트 점검", c.check_seq, G.get(s, c.gate_seq)
        if r.get("cond_seq") is not None:
            c2 = s.get(GrCondition, int(r["cond_seq"]))
            if c2 is not None:
                return "게이트 조건", c2.cond_seq, G.get(s, c2.gate_seq)
        raise Invalid("첨부할 점검 항목이나 조건을 고르십시오.")

    def action_attach_add(self, ctx, key, rows, params):
        kind, owner, g = self._attach_owner(ctx, rows)
        self.require_project(ctx, g.pjt_seq, "GR_CHECK")
        r = file_put(ctx.session, owner_kind=kind, owner_key=owner, file_name=params["file_name"], data=_data(params), pjt_seq=g.pjt_seq,
                     user_seq=ctx.user.user_seq, allow_doc=False)
        return {"message": "파일을 올렸습니다.", "result": {"file_seq": r["file_seq"]}, "key": {"gate_seq": g.gate_seq}}

    def action_attach_download(self, ctx, key, rows, params):
        kind, owner, g = self._attach_owner(ctx, rows)
        self.require_project(ctx, g.pjt_seq, "IS_VIEW")
        files = file_list(ctx.session, owner_kind=kind, owner_key=owner)
        if not files:
            raise NotFound("올린 파일이 없습니다.")
        r = file_get(ctx.session, file_seq=files[-1]["file_seq"], user_seq=ctx.user.user_seq)
        return {"message": "파일을 가져왔습니다.", "result": {"file_name": r["file_name"], "content_type": r["content_type"], "size_bytes": r["size_bytes"],
                                                          "data_b64": base64.b64encode(r["data"]).decode("ascii")}}

    # ---------- Jump ----------
    def jump_open_issue(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("issue_seq") is None:
            raise Invalid("이슈를 고르십시오.")
        return {"program_id": "04-09", "key": {"issue_seq": rows[0]["issue_seq"]}}

    def jump_open_task(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("task_seq") is None:
            raise Invalid("작업을 고르십시오.")
        return {"program_id": "02-07", "key": {"task_seq": rows[0]["task_seq"]}}


HIST_LABEL = {
    "CREATE": "게이트 만듦", "OPEN": "진행", "REQUEST": "심사 요청", "WITHDRAW": "회수", "PASS": "통과", "COND_PASS": "조건부통과", "REJECT": "반려", "SKIP": "스킵",
    "UNDO": "판정 취소", "COND_DONE": "조건 이행 보고", "COND_CONFIRM": "조건 확인", "COND_RETURN": "조건 되돌림", "COND_OVERDUE": "조건 기한경과", "VOID": "무효",
    "REPORT": "보고서 올림",
}
_ = (Forbidden, date, clock, code_name)
