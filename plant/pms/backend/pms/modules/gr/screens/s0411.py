"""04-11 리스크 등록·상세 (설계서 04 5.10절, 4.4절, 8.3절) — 04-10의 상세 창(탭으로 열린다).

머리: ID·프로젝트·분류·리스크·리스크 내용·발생 조건·식별 작업·호기·발생가능성·영향정도·위험도(발생 × 영향, 읽기 전용)·대처·대응 계획·담당·대응 기한·전사 공유·
식별일·식별자·상태·해결일·해결 내용·연결 이슈. 시트: `hist`(재평가 이력) / `files`(첨부 주인 `리스크`).

- 새 리스크는 04-10의 [리스크 등록] Jump가 `{init}`로 채워 연다. `_state`가 `A`거나 `risk_seq`가 없으면 등록(`risk.create`, 프로젝트에서 `RK_EDIT`).
- [저장]은 `risk.edit`(식별자·PM·담당. 발생가능성·영향정도·대처는 관리일 때 PM·담당만, 바뀌면 재평가 이력, 전사 공유는 PM·PMO만). 낙관적 잠금은 `updated_at`(409).
- 버튼: [이슈 전환](관리, PM·담당) · [해결](관리, PM·담당, 해결 내용 필수) · [다시 열기](해결, PM) · [삭제](관리이고 전환 이력 없음, 식별자·PM, 틀의 삭제 버튼).
  머리의 `can_actions`가 지금 사람이 누를 수 있는 버튼 id다. 이슈 전환 창의 기본값(5.10절: 분류가 일정이면 `일정 지연`·품질이면 `품질 문제`, 위험도 9면 H·6이면 M·그 밖은 L,
  제목 = 리스크 제목, 내용 = 리스크 내용 + 발생 조건, 조치자 = 담당, 조치희망일 = 오늘 + `is.want_days`)는 머리의 `dflt_…` 칸으로 주고, 서버도 창에서 비워 온 칸에 같은 값을 쓴다.
  그래서 창의 항목은 틀의 필수 검사를 걸지 않는다(★ 검사는 서버 `risk.to_issue`가 한다: 구분을 정할 수 없으면 422).
- 첨부(`attach_add`·`attach_remove`·`attach_download`)는 이슈 상세(04-09)와 같은 방식이다(`file_data` base64).
"""

from __future__ import annotations

import base64
import binascii
from datetime import timedelta


from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, Option, ScreenContext, Sheet, Tab, check_updated_at, screen

from ....screenbase import PmsScreen
from ....lookups import fill_help
from ...sy.services import config
from .. import qutil as q
from .. import risk as risk_mod
from ..models import DvFile, RkRisk
from ..services import file_get, file_list, file_put, file_remove
from ..uikit import file_rows, level_options, risk_hist_rows
from .s0409 import FILE_COLS

HEAD_FIELDS = [
    F("risk_seq", "리스크", "int", hidden=True),
    F("risk_label", "ID", readonly=True),
    F("pjt_seq", "프로젝트", "help", help="pjt", required=True, key_edit=True),
    F("class_cd", "분류", "code", major="4021", required=True),
    F("title", "리스크", required=True),
    F("content", "리스크 내용", "textarea"),
    F("trigger_text", "발생 조건"),
    F("task_seq", "식별 작업", "int"),
    F("task_label", "식별 작업명", readonly=True),
    F("unit_seq", "호기", "int"),
    F("prob", "발생가능성", "select", options=[Option(**o) for o in level_options()], required=True),
    F("impact", "영향정도", "select", options=[Option(**o) for o in level_options()], required=True),
    F("score", "위험도", "int", readonly=True),
    F("response_cd", "대처", "code", major="4023", required=True),
    F("response_plan", "대응 계획", "textarea"),
    F("owner_user_seq", "담당", "help", help="user", required=True),
    F("due_date", "대응 기한", "date", required=True),
    F("is_shared", "전사 공유", "check"),
    F("identified_on", "식별일", "date", readonly=True),
    F("identified_by_name", "식별자", readonly=True),
    F("status_cd", "상태", "code", major="4024", readonly=True),
    F("status_text", "현재 상태", readonly=True),
    F("resolved_on", "해결일", "date", readonly=True),
    F("resolve_text", "해결 내용", readonly=True),
    F("issue_seq", "연결 이슈", "int", hidden=True),
    F("issue_label", "연결 이슈 ID", readonly=True),
    F("can_actions", "가능한 처리", hidden=True),
    F("dflt_type_cd", "전환 기본 구분", "code", major="4012", hidden=True),
    F("dflt_severity_cd", "전환 기본 심각도", "code", major="4013", hidden=True),
    F("dflt_title", "전환 기본 제목", hidden=True),
    F("dflt_content", "전환 기본 내용", "textarea", hidden=True),
    F("dflt_action_user_seq", "전환 기본 조치자", "int", hidden=True),
    F("dflt_want_date", "전환 기본 조치희망일", "date", hidden=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
SAVE_VALUES = ("class_cd", "title", "content", "trigger_text", "task_seq", "unit_seq", "prob", "impact", "response_cd", "response_plan", "owner_user_seq",
               "due_date", "is_shared")
HIST_COLS = [
    F("hist_seq", "이력", "int", hidden=True), F("acted_at", "일시", "datetime", readonly=True, width=140), F("acted_by_name", "처리자", readonly=True, width=90),
    F("action", "동작", readonly=True, width=100), F("prob", "발생", "int", readonly=True, width=50), F("impact", "영향", "int", readonly=True, width=50),
    F("score", "위험도", "int", readonly=True, width=60), F("response_cd", "대처", "code", major="4023", readonly=True, width=70),
    F("status_cd", "상태", "code", major="4024", readonly=True, width=70), F("note", "의견", readonly=True, width=240),
]
CLASS_TO_TYPE = {"일정": "일정 지연", "품질": "품질 문제"}  # 5.10절 이슈 전환 창의 기본 구분
FILE_PARAMS = [F("file_name", "파일명", required=True), F("file_data", "파일 내용(base64)", "textarea", required=True)]


def severity_default(score: int) -> str:
    """위험도 9면 H(긴급), 6이면 M(중요), 그 밖은 L(일반) (5.10절)."""
    return "긴급" if score >= 9 else "중요" if score >= 6 else "일반"


@screen("04-11")
class RiskDetailScreen(PmsScreen):
    module = "gr"
    menu_cd = "PIN10"
    in_menu = False
    name = "리스크 등록·상세"
    kind = "입력"
    buttons = ["new", "query", "save", "delete"]
    cond = [F("risk_seq", "리스크", "int")]
    head = Head(key=["risk_seq"], fields=HEAD_FIELDS)
    tabs = [Tab(id="hist", label="재평가 이력", blocks=["hist"]), Tab(id="files", label="첨부", blocks=["files"])]
    sheets = [
        Sheet(id="hist", label="재평가 이력", key=["hist_seq"], columns=HIST_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="files", label="첨부파일", key=["file_seq"], columns=FILE_COLS, editable=False, row_add=False, row_delete=False),
    ]
    jumps = [Jump(id="open_issue", label="이슈 보기", target="04-09", from_="head")]
    actions = [
        Action(id="to_issue", label="이슈 전환", need="rw", scope="doc", params=[
            F("type_cd", "이슈 구분", "code", major="4012", default="@head.dflt_type_cd"),
            F("severity_cd", "심각도", "code", major="4013", default="@head.dflt_severity_cd"),
            F("title", "제목", default="@head.dflt_title"),
            F("content", "내용", "textarea", default="@head.dflt_content"),
            F("action_user_seq", "조치자", "help", help="user", default="@head.dflt_action_user_seq"),
            F("want_date", "조치희망일", "date", default="@head.dflt_want_date")]),
        Action(id="resolve", label="해결", need="rw", scope="doc", params=[F("resolve_text", "해결 내용", "textarea", required=True)]),
        Action(id="reopen", label="다시 열기", need="rw", scope="doc", ask="해결된 리스크를 관리 상태로 되돌립니다."),
        Action(id="attach_add", label="첨부 올리기", need="rw", scope="doc", params=FILE_PARAMS),
        Action(id="attach_remove", label="첨부 삭제", need="rw", scope="rows", ask="선택한 파일을 삭제하시겠습니까?"),
        Action(id="attach_download", label="첨부 내려받기", need="read", scope="rows"),
    ]

    @staticmethod
    def _load(s, risk_seq: int) -> RkRisk:
        r = s.get(RkRisk, risk_seq)
        if r is None:
            raise NotFound("리스크를 찾을 수 없습니다.")
        return r

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        seq = (key or {}).get("risk_seq") or cond.get("risk_seq")
        if not seq:
            return {"head": None, "sheets": {}}
        r = self._load(s, int(seq))
        self.require_project(ctx, r.pjt_seq, "IS_VIEW")
        return {"head": self._head(s, r, ctx.user.user_seq), "sheets": {"hist": {"rows": risk_hist_rows(s, r.risk_seq)},
                                                                         "files": {"rows": file_rows(s, "리스크", r.risk_seq)}}}

    def _head(self, s, r: RkRisk, user_seq: int) -> dict:
        from ..models import IsIssue

        t = s.get(q.WbTask, r.task_seq) if r.task_seq else None
        iss = s.get(IsIssue, r.issue_seq) if r.issue_seq else None
        raiser = q.user_name(s, r.created_by) if r.created_by else None
        content = "\n".join(x for x in (r.content, f"발생 조건: {r.trigger_text}" if r.trigger_text else None) if x)
        head = {
            "risk_seq": r.risk_seq, "risk_label": q.risk_label(r.risk_no), "pjt_seq": r.pjt_seq, "class_cd": r.class_cd, "title": r.title, "content": r.content,
            "trigger_text": r.trigger_text, "task_seq": r.task_seq, "task_label": q.task_label(t), "unit_seq": r.unit_seq, "prob": r.prob, "impact": r.impact,
            "score": r.score, "response_cd": r.response_cd, "response_plan": r.response_plan, "owner_user_seq": r.owner_user_seq, "due_date": r.due_date,
            "is_shared": bool(r.is_shared), "identified_on": r.identified_on, "identified_by_name": raiser, "status_cd": r.status_cd,
            "status_text": f"현재 상태는 {code_name(r.status_cd, session=s)} 입니다.", "resolved_on": r.resolved_on, "resolve_text": r.resolve_text,
            "issue_seq": r.issue_seq, "issue_label": q.issue_label(iss.issue_no) if iss else None,
            "can_actions": ",".join(risk_mod.can_actions(s, r, user_seq)), "updated_at": r.updated_at,
            "dflt_type_cd": self._dflt_type(s, r), "dflt_severity_cd": code("4013", severity_default(r.score), session=s), "dflt_title": r.title,
            "dflt_content": content, "dflt_action_user_seq": r.owner_user_seq, "dflt_want_date": clock.today() + timedelta(days=int(config("is.want_days", 7, session=s)))}
        fill_help(s, [head], "pjt_seq", "pjt")
        fill_help(s, [head], "owner_user_seq", "user")
        return head

    @staticmethod
    def _dflt_type(s, r: RkRisk) -> str | None:
        name = CLASS_TO_TYPE.get(code_name(r.class_cd, session=s) or "")
        return code("4012", name, session=s) if name else None

    # ---------- 저장·삭제 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        h = head or {}
        values = {f: h.get(f) for f in SAVE_VALUES if f in h}
        if h.get("_state") == "A" or not h.get("risk_seq"):
            pjt = h.get("pjt_seq")
            self.require_project(ctx, pjt, "RK_EDIT")
            res = risk_mod.create(s, user_seq=ctx.user.user_seq, pjt_seq=int(pjt), values=values)
            return {"key": {"risk_seq": res["risk_seq"]}, "message": f"리스크를 등록했습니다({q.risk_label(res['risk_no'])})."}
        r = self._load(s, int(h["risk_seq"]))
        self.require_project(ctx, r.pjt_seq, "RK_EDIT")
        if h.get("pjt_seq") not in (None, r.pjt_seq):
            raise Invalid("리스크의 프로젝트는 바꿀 수 없습니다.")
        check_updated_at(r, h.get("updated_at"))
        res = risk_mod.edit(s, risk_seq=r.risk_seq, user_seq=ctx.user.user_seq, values=values)
        return {"key": {"risk_seq": r.risk_seq}, "message": "저장했습니다." if res["changed"] else "바뀐 내용이 없습니다."}

    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        r = self._load(ctx.session, int((key or {}).get("risk_seq") or 0))
        self.require_project(ctx, r.pjt_seq, "RK_EDIT")
        risk_mod.remove(ctx.session, risk_seq=r.risk_seq, user_seq=ctx.user.user_seq)
        return {"message": "리스크를 삭제했습니다."}

    # ---------- 버튼 ----------
    def action_to_issue(self, ctx, key, rows, params):
        s = ctx.session
        r = self._load(s, int((key or {}).get("risk_seq") or 0))
        self.require_project(ctx, r.pjt_seq, "RK_EDIT")
        d = {"type_cd": self._dflt_type(s, r), "severity_cd": code("4013", severity_default(r.score), session=s), "title": r.title,
             "content": "\n".join(x for x in (r.content, f"발생 조건: {r.trigger_text}" if r.trigger_text else None) if x), "action_user_seq": r.owner_user_seq,
             "want_date": clock.today() + timedelta(days=int(config("is.want_days", 7, session=s)))}
        values = {k: (params.get(k) if params.get(k) not in (None, "") else v) for k, v in d.items()}  # 창에서 비워 온 칸은 기본값
        res = risk_mod.to_issue(s, risk_seq=r.risk_seq, user_seq=ctx.user.user_seq, values=values)
        return {"message": f"이슈 {q.issue_label(res['issue_no'])}로 전환했습니다.", "result": {"issue_seq": res["issue_seq"]},
                "open": {"program_id": "04-09", "key": {"issue_seq": res["issue_seq"]}}}

    def action_resolve(self, ctx, key, rows, params):
        r = self._load(ctx.session, int((key or {}).get("risk_seq") or 0))
        self.require_project(ctx, r.pjt_seq, "RK_EDIT")
        risk_mod.resolve(ctx.session, risk_seq=r.risk_seq, user_seq=ctx.user.user_seq, resolve_text=params.get("resolve_text") or "")
        return {"message": "리스크를 해결했습니다.", "key": {"risk_seq": r.risk_seq}}

    def action_reopen(self, ctx, key, rows, params):
        r = self._load(ctx.session, int((key or {}).get("risk_seq") or 0))
        self.require_project(ctx, r.pjt_seq, "RK_EDIT")
        risk_mod.reopen(ctx.session, risk_seq=r.risk_seq, user_seq=ctx.user.user_seq)
        return {"message": "리스크를 다시 열었습니다.", "key": {"risk_seq": r.risk_seq}}

    # ---------- 첨부 (주인 `리스크`) ----------
    def action_attach_add(self, ctx, key, rows, params):
        s = ctx.session
        r = self._load(s, int((key or {}).get("risk_seq") or 0))
        self.require_project(ctx, r.pjt_seq, "RK_EDIT")
        try:
            data = base64.b64decode(params.get("file_data") or "", validate=True)
        except (binascii.Error, ValueError):
            raise Invalid("파일 내용이 base64 글이 아닙니다.") from None
        from ...pj.models import PjProject

        p = s.get(PjProject, r.pjt_seq)
        res = file_put(s, owner_kind="리스크", owner_key=r.risk_seq, file_name=params["file_name"], data=data, pjt_seq=r.pjt_seq, user_seq=ctx.user.user_seq,
                       sec_grade=p.sec_grade_cd, data_origin=p.data_origin_cd, allow_doc=False)  # 등급·출처는 프로젝트의 것(이슈와 같은 7.10절 하한)
        return {"message": "파일을 올렸습니다.", "result": {"file_seq": res["file_seq"], "ver_no": res["ver_no"]}, "key": {"risk_seq": r.risk_seq}}

    def _file_of(self, ctx: ScreenContext, rows: list[dict]) -> tuple[DvFile, RkRisk]:
        if not rows or rows[0].get("file_seq") is None:
            raise Invalid("파일을 고르십시오.")
        f = ctx.session.get(DvFile, int(rows[0]["file_seq"]))
        if f is None or f.owner_kind_cd != code("4032", "리스크", session=ctx.session) or not f.owner_key.isdigit():
            raise NotFound("파일을 찾을 수 없습니다.")
        return f, self._load(ctx.session, int(f.owner_key))

    def action_attach_remove(self, ctx, key, rows, params):
        f, r = self._file_of(ctx, rows)
        self.require_project(ctx, r.pjt_seq, "RK_EDIT")
        uploader = next((x["uploaded_by"] for x in file_list(ctx.session, owner_kind="리스크", owner_key=f.owner_key) if x["file_seq"] == f.file_seq), None)
        if ctx.user.user_seq != uploader and "PM" not in q.roles_of(ctx.session, ctx.user.user_seq, r.pjt_seq):
            raise Forbidden("올린 사람과 PM만 파일을 삭제할 수 있습니다.")
        file_remove(ctx.session, file_seq=f.file_seq, user_seq=ctx.user.user_seq)
        return {"message": "파일을 삭제했습니다."}

    def action_attach_download(self, ctx, key, rows, params):
        f, r = self._file_of(ctx, rows)
        self.require_project(ctx, r.pjt_seq, "IS_VIEW")
        res = file_get(ctx.session, file_seq=f.file_seq, user_seq=ctx.user.user_seq)
        return {"message": "파일을 가져왔습니다.", "result": {"file_name": res["file_name"], "content_type": res["content_type"], "size_bytes": res["size_bytes"],
                                                          "data_b64": base64.b64encode(res["data"]).decode("ascii")}}

    # ---------- Jump ----------
    def jump_open_issue(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._load(ctx.session, int((rows[0] if rows else {}).get("risk_seq") or 0))
        self.require_project(ctx, r.pjt_seq, "IS_VIEW")  # 권한 점검 6: 연결 키(이슈 번호)를 돌려주기 전에 권한부터
        if r.issue_seq is None:
            raise Invalid("이 리스크에는 연결된 이슈가 없습니다.")
        return {"program_id": "04-09", "key": {"issue_seq": r.issue_seq}}
