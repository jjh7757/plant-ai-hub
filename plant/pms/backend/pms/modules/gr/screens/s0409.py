"""04-09 이슈 등록·상세 (설계서 04 5.8절, 8.3절) — 04-07·04-08의 상세 창. 공용 틀에는 창이 없어 탭으로 열린다(구현 안내 2절).

머리: `이슈 등록 정보`(ID·프로젝트·작업·호기·제기자·제기일자·이슈 구분·심각도·제목·이슈 내용·GR 블로커·원천·등급·출처)와 `이슈 처리 정보`(조치자·조치희망일·
조치계획 및 진행·조치완료일·조치내용·종료일). 탭: 조치(처리 정보 + `이슈 조치` 첨부) / 처리 이력 / 댓글 / 첨부(`이슈`). 새 이슈는 04-07·04-08의 [이슈 등록] Jump가
`{init}`로 채워 연다.

- 새 이슈: `_state`가 `A`거나 `issue_seq`가 없으면 등록(`issue.register`: 프로젝트에서 `IS_CREATE`, 협력업체는 자기 담당 작업만, GR 블로커는 PM·PMO만).
  대상 게이트를 정하지 못하면 블로커를 켜지 않고 메시지로 알린다(7.5절).
- 있는 이슈: [저장]은 `issue.edit`(칸마다 권한: 제기자(오픈일 때)·PM은 전부, 조치자는 처리 정보, GR 블로커는 PM·PMO, 자동 이슈는 구분·제목·내용·작업 잠금).
  낙관적 잠금은 머리의 `updated_at`(409).
- 상태 버튼(actions): 조치 시작·조치완료·종료·재조치 요청·취소·홀드·홀드 해제 — 전이·권한·필수 값은 서버가 판정한다(`issue.act`). 머리의 `can_actions`는 지금 이
  사람이 누를 수 있는 버튼 id 목록(쉼표)이라 화면이 버튼을 보일 때 쓴다. [삭제]는 틀의 삭제 버튼이다.
- 댓글(`comment_add`·`comment_delete`)과 첨부(`attach_add`·`attach_remove`·`attach_download`)는 상세에서 하는 처리다. 첨부는 `file_put`·`file_list`를 쓰고
  파일 내용은 `file_data`에 base64 글로 보낸다. 종료·취소된 이슈에는 첨부를 더할 수 없고 댓글도 취소된 이슈에는 달 수 없다.
- 보이는 이슈는 01 `require_project`(`IS_VIEW`)로 정한다. 협력업체는 이 메뉴가 없다(8.1절).
"""

from __future__ import annotations

import base64
import binascii


from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, Option, ScreenContext, Sheet, Tab, check_updated_at, screen

from ....screenbase import PmsScreen
from .. import comment as comment_mod
from .. import issue as iss
from .. import qutil as q
from ..models import DvComment, DvFile, IsIssue
from ..services import file_get, file_list, file_put, file_remove
from ..uikit import comment_rows, file_rows, hist_rows, issue_head

HEAD_FIELDS = [
    F("issue_seq", "이슈", "int", hidden=True),
    F("issue_label", "ID", readonly=True),
    F("pjt_seq", "프로젝트", "help", help="pjt", required=True, key_edit=True),
    F("task_seq", "작업", "int"),
    F("task_label", "작업명", readonly=True),
    F("unit_seq", "호기", "int"),
    F("module_name", "모듈", readonly=True),
    F("raised_by_name", "제기자", readonly=True),
    F("raised_on", "제기일자", "date", readonly=True),
    F("type_cd", "이슈 구분", "code", major="4012", required=True),
    F("severity_cd", "심각도", "code", major="4013", required=True),
    F("title", "제목", required=True),
    F("content", "이슈 내용", "textarea", required=True),
    F("is_gr_blocker", "GR 블로커", "check"),
    F("blocker_gate_seq", "대상 게이트", "int"),
    F("blocker_gate_label", "대상 게이트 명", readonly=True),
    F("blocker_off_reason", "GR 블로커 해제 사유"),
    F("src_cd", "원천 종류", "code", major="4014", readonly=True),
    F("src_text", "원천", readonly=True),
    F("src_cleared", "원천 해소", "check", readonly=True),
    F("sec_grade", "등급", "code", major="1008"),
    F("data_origin", "출처", "code", major="1009"),
    F("status_cd", "상태", "code", major="4011", readonly=True),
    F("status_text", "현재 상태", readonly=True),
    F("action_user_seq", "조치자", "help", help="user", required=True),
    F("want_date", "조치희망일", "date", required=True),
    F("action_plan", "조치계획 및 진행", "textarea"),
    F("action_done_on", "조치완료일", "date"),
    F("action_text", "조치내용", "textarea"),
    F("closed_on", "종료일", "date", readonly=True),
    F("close_reason", "종료·취소 사유", readonly=True),
    F("delay_days", "지연일수", "int", readonly=True),
    F("can_actions", "가능한 처리", hidden=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
PROC_NAMES = ["action_user_seq", "want_date", "action_plan", "action_done_on", "action_text", "closed_on", "close_reason"]
REG_NAMES = ["issue_label", "pjt_seq", "task_seq", "task_label", "unit_seq", "module_name", "raised_by_name", "raised_on", "type_cd", "severity_cd", "title",
             "content", "is_gr_blocker", "blocker_gate_seq", "blocker_gate_label", "blocker_off_reason", "src_cd", "src_text", "src_cleared", "sec_grade",
             "data_origin", "status_text", "status_cd", "delay_days"]
SAVE_VALUES = ("type_cd", "severity_cd", "title", "content", "task_seq", "unit_seq", "sec_grade", "data_origin", "action_user_seq", "want_date",
               "action_plan", "action_done_on", "action_text", "is_gr_blocker", "blocker_gate_seq")
HIST_COLS = [
    F("hist_seq", "이력", "int", hidden=True), F("acted_at", "일시", "datetime", readonly=True, width=140), F("acted_by_name", "처리자", readonly=True, width=90),
    F("action", "동작", readonly=True, width=110), F("from_status_cd", "이전 상태", "code", major="4011", readonly=True, width=70),
    F("to_status_cd", "이후 상태", "code", major="4011", readonly=True, width=70), F("note", "의견", readonly=True, width=300),
]
COMMENT_COLS = [
    F("comment_seq", "댓글", "int", hidden=True), F("user_name", "작성자", readonly=True, width=90), F("created_at", "일시", "datetime", readonly=True, width=140),
    F("body", "내용", readonly=True, width=420), F("mine", "내 댓글", "check", hidden=True),
]
FILE_COLS = [
    F("file_seq", "파일", "int", hidden=True), F("file_name", "파일명", readonly=True, width=240), F("ver", "버전", readonly=True, width=60),
    F("uploaded_by_name", "등록자", readonly=True, width=90), F("uploaded_at", "등록일", "datetime", readonly=True, width=140),
    F("uploaded_by", "등록자 키", "int", hidden=True),
]
ATTACH_KINDS = ("이슈", "이슈 조치")  # 첨부 구분(4032 주인 종류). 서버가 다시 검사한다
FILE_PARAMS = [
    F("kind", "구분", "select", options=[Option(value=k, label=k) for k in ATTACH_KINDS], default="이슈", required=True),
    F("file_name", "파일명", required=True), F("file_data", "파일 내용(base64)", "textarea", required=True),
]


def _sheet(sid: str, label: str, key: str, cols: list) -> Sheet:
    return Sheet(id=sid, label=label, key=[key], columns=cols, editable=False, row_add=False, row_delete=False)


@screen("04-09")
class IssueDetailScreen(PmsScreen):
    module = "gr"
    menu_cd = ("PRJ06", "PIN09")  # 04-07·04-08에서 열린다. 메뉴에는 잎으로 보이지 않는다
    in_menu = False
    name = "이슈 등록·상세"
    kind = "입력"
    buttons = ["new", "query", "save", "delete"]
    cond = [F("issue_seq", "이슈", "int")]
    head = Head(key=["issue_seq"], fields=HEAD_FIELDS)
    tabs = [
        Tab(id="act", label="조치", blocks=["action_files"], head_fields=PROC_NAMES),
        Tab(id="hist", label="처리 이력", blocks=["hist"]),
        Tab(id="comments", label="댓글", blocks=["comments"]),
        Tab(id="files", label="첨부", blocks=["files"]),
    ]
    sheets = [
        _sheet("hist", "처리 이력", "hist_seq", HIST_COLS), _sheet("comments", "댓글", "comment_seq", COMMENT_COLS),
        _sheet("files", "첨부파일", "file_seq", FILE_COLS), _sheet("action_files", "조치 첨부파일", "file_seq", FILE_COLS),
    ]
    jumps = [Jump(id="open_risk", label="리스크 보기", target="04-11", from_="head")]
    actions = [
        Action(id="start", label="조치 시작", need="rw", scope="doc"),
        Action(id="done", label="조치완료", need="rw", scope="doc",
               params=[F("action_text", "조치내용", "textarea", required=True), F("action_done_on", "조치완료일", "date", required=True, default="today")]),
        Action(id="close", label="종료", need="rw", scope="doc", ask="이슈를 종료하시겠습니까?", params=[F("opinion", "의견", "textarea")]),
        Action(id="redo", label="재조치 요청", need="rw", scope="doc", params=[F("opinion", "의견", "textarea", required=True)]),
        Action(id="cancel", label="취소", need="rw", scope="doc", params=[F("reason", "사유", "textarea", required=True)]),
        Action(id="hold", label="홀드", need="rw", scope="doc", params=[F("reason", "사유", "textarea", required=True)]),
        Action(id="release", label="홀드 해제", need="rw", scope="doc"),
        Action(id="comment_add", label="댓글 저장", need="rw", scope="doc", params=[F("body", "댓글", "textarea", required=True)]),
        Action(id="comment_delete", label="댓글 삭제", need="rw", scope="rows", ask="내 댓글을 삭제하시겠습니까?"),
        Action(id="attach_add", label="첨부 올리기", need="rw", scope="doc", params=FILE_PARAMS),
        Action(id="attach_remove", label="첨부 삭제", need="rw", scope="rows", ask="선택한 파일을 삭제하시겠습니까?"),
        Action(id="attach_download", label="첨부 내려받기", need="read", scope="rows"),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        seq = (key or {}).get("issue_seq") or cond.get("issue_seq")
        if not seq:
            return {"head": None, "sheets": {}}
        i = self._load(s, int(seq))
        self.require_project(ctx, i.pjt_seq, "IS_VIEW")
        head = issue_head(s, i, ctx.user.user_seq, iss.can_actions(s, i, ctx.user.user_seq))
        return {"head": head, "sheets": {
            "hist": {"rows": hist_rows(s, i.issue_seq)}, "comments": {"rows": comment_rows(s, "ISSUE", i.issue_seq, ctx.user.user_seq)},
            "files": {"rows": file_rows(s, "이슈", i.issue_seq)}, "action_files": {"rows": file_rows(s, "이슈 조치", i.issue_seq)}}}

    @staticmethod
    def _load(s, issue_seq: int) -> IsIssue:
        i = s.get(IsIssue, issue_seq)
        if i is None:
            raise NotFound("이슈를 찾을 수 없습니다.")
        return i

    # ---------- 저장·삭제 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        h = head or {}
        values = {f: h.get(f) for f in SAVE_VALUES if f in h}
        if h.get("_state") == "A" or not h.get("issue_seq"):
            pjt = h.get("pjt_seq")
            self.require_project(ctx, pjt, "IS_CREATE")
            res = iss.register(s, user_seq=ctx.user.user_seq, pjt_seq=int(pjt), values=values)
            msg = "이슈를 등록했습니다." + ("".join(f" {w}" for w in res["warnings"]))
            return {"key": {"issue_seq": res["issue_seq"]}, "message": msg}
        i = self._load(s, int(h["issue_seq"]))
        self.require_project(ctx, i.pjt_seq, "IS_ACT")
        if h.get("pjt_seq") not in (None, i.pjt_seq):
            raise Invalid("이슈의 프로젝트는 바꿀 수 없습니다.")
        check_updated_at(i, h.get("updated_at"))
        res = iss.edit(s, issue_seq=i.issue_seq, user_seq=ctx.user.user_seq, values=values, blocker_off_reason=h.get("blocker_off_reason"))
        msg = "저장했습니다." if res["changed"] else "바뀐 내용이 없습니다."
        return {"key": {"issue_seq": i.issue_seq}, "message": msg + "".join(f" {w}" for w in res["warnings"])}

    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        i = self._load(ctx.session, int((key or {}).get("issue_seq") or 0))
        self.require_project(ctx, i.pjt_seq, "IS_CREATE")
        iss.remove(ctx.session, issue_seq=i.issue_seq, user_seq=ctx.user.user_seq)
        return {"message": "이슈를 삭제했습니다."}

    # ---------- 상태 버튼 ----------
    def _state(self, ctx: ScreenContext, key: dict | None, action: str, params: dict, need: str, message: str) -> dict:
        i = self._load(ctx.session, int((key or {}).get("issue_seq") or 0))
        self.require_project(ctx, i.pjt_seq, need)
        iss.act(ctx.session, issue_seq=i.issue_seq, action=action, user_seq=ctx.user.user_seq, params=params)
        return {"message": message, "key": {"issue_seq": i.issue_seq}}

    def action_start(self, ctx, key, rows, params):
        return self._state(ctx, key, "start", params, "IS_ACT", "조치를 시작했습니다.")

    def action_done(self, ctx, key, rows, params):
        return self._state(ctx, key, "done", params, "IS_ACT", "조치완료로 보고했습니다.")

    def action_close(self, ctx, key, rows, params):
        return self._state(ctx, key, "close", params, "IS_CREATE", "이슈를 종료했습니다.")

    def action_redo(self, ctx, key, rows, params):
        return self._state(ctx, key, "redo", params, "IS_CREATE", "재조치를 요청했습니다.")

    def action_cancel(self, ctx, key, rows, params):
        return self._state(ctx, key, "cancel", params, "IS_CREATE", "이슈를 취소했습니다.")

    def action_hold(self, ctx, key, rows, params):
        return self._state(ctx, key, "hold", params, "IS_ACT", "이슈를 홀드했습니다.")

    def action_release(self, ctx, key, rows, params):
        return self._state(ctx, key, "release", params, "IS_ACT", "홀드를 해제했습니다.")

    # ---------- 댓글 ----------
    def action_comment_add(self, ctx, key, rows, params):
        i = self._load(ctx.session, int((key or {}).get("issue_seq") or 0))
        self.require_project(ctx, i.pjt_seq, "IS_VIEW")
        r = comment_mod.add(ctx.session, owner_kind="ISSUE", owner_key=i.issue_seq, pjt_seq=i.pjt_seq, body=params.get("body"), user_seq=ctx.user.user_seq)
        return {"message": "댓글을 저장했습니다.", "result": r, "key": {"issue_seq": i.issue_seq}}

    def action_comment_delete(self, ctx, key, rows, params):
        if not rows or rows[0].get("comment_seq") is None:
            raise Invalid("삭제할 댓글을 고르십시오.")
        c = ctx.session.get(DvComment, int(rows[0]["comment_seq"]))
        if c is None or c.owner_kind != "ISSUE":
            raise NotFound("댓글을 찾을 수 없습니다.")
        self.require_project(ctx, c.pjt_seq, "IS_VIEW")
        comment_mod.remove(ctx.session, comment_seq=c.comment_seq, user_seq=ctx.user.user_seq)
        return {"message": "댓글을 삭제했습니다."}

    # ---------- 첨부 ----------
    def action_attach_add(self, ctx, key, rows, params):
        s = ctx.session
        i = self._load(s, int((key or {}).get("issue_seq") or 0))
        self.require_project(ctx, i.pjt_seq, "IS_ACT")
        # 공용 틀은 select 값을 options와 대조하지 않는다. 주인 종류가 그대로 `file_put`에 가므로 여기서 허용값만 받는다(권한 점검 1)
        kind = params.get("kind") or "이슈"
        if kind not in ATTACH_KINDS:
            raise Invalid("첨부 구분은 이슈 또는 이슈 조치만 고를 수 있습니다.")
        if i.status_cd in {code("4011", "종료", session=s), code("4011", "취소", session=s)}:
            raise Conflict("종료·취소된 이슈에는 파일을 더할 수 없습니다.")
        try:
            data = base64.b64decode(params.get("file_data") or "", validate=True)
        except (binascii.Error, ValueError):
            raise Invalid("파일 내용이 base64 글이 아닙니다.") from None
        # 등급·출처는 이슈의 것을 따른다(첨부 파일의 등급은 주인의 등급 사본, 7.10절)
        r = file_put(s, owner_kind=kind, owner_key=i.issue_seq, file_name=params["file_name"], data=data, pjt_seq=i.pjt_seq,
                     user_seq=ctx.user.user_seq, sec_grade=i.sec_grade, data_origin=i.data_origin, allow_doc=False)
        return {"message": "파일을 올렸습니다.", "result": {"file_seq": r["file_seq"], "ver_no": r["ver_no"]}, "key": {"issue_seq": i.issue_seq}}

    def _file_of(self, ctx: ScreenContext, rows: list[dict]) -> tuple[DvFile, IsIssue]:
        if not rows or rows[0].get("file_seq") is None:
            raise Invalid("파일을 고르십시오.")
        f = ctx.session.get(DvFile, int(rows[0]["file_seq"]))
        kinds = {code("4032", "이슈", session=ctx.session), code("4032", "이슈 조치", session=ctx.session)}
        if f is None or f.owner_kind_cd not in kinds or not f.owner_key.isdigit():
            raise NotFound("파일을 찾을 수 없습니다.")
        return f, self._load(ctx.session, int(f.owner_key))

    def action_attach_remove(self, ctx, key, rows, params):
        f, i = self._file_of(ctx, rows)
        self.require_project(ctx, i.pjt_seq, "IS_ACT")
        uploader = next((x["uploaded_by"] for x in file_list(ctx.session, owner_kind=code_name(f.owner_kind_cd), owner_key=f.owner_key)
                         if x["file_seq"] == f.file_seq), None)
        if ctx.user.user_seq not in (uploader,) and "PM" not in q.roles_of(ctx.session, ctx.user.user_seq, i.pjt_seq):
            raise Forbidden("올린 사람과 PM만 파일을 삭제할 수 있습니다.")
        file_remove(ctx.session, file_seq=f.file_seq, user_seq=ctx.user.user_seq)
        return {"message": "파일을 삭제했습니다."}

    def action_attach_download(self, ctx, key, rows, params):
        f, i = self._file_of(ctx, rows)
        self.require_project(ctx, i.pjt_seq, "IS_VIEW")
        r = file_get(ctx.session, file_seq=f.file_seq, user_seq=ctx.user.user_seq)
        return {"message": "파일을 가져왔습니다.", "result": {"file_name": r["file_name"], "content_type": r["content_type"], "size_bytes": r["size_bytes"],
                                                          "data_b64": base64.b64encode(r["data"]).decode("ascii")}}

    # ---------- Jump ----------
    def jump_open_risk(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        i = self._load(ctx.session, int((rows[0] if rows else {}).get("issue_seq") or 0))
        self.require_project(ctx, i.pjt_seq, "IS_VIEW")  # 권한 점검 6: 연결 키(리스크 번호)를 돌려주기 전에 권한부터
        if q.ext_of(ctx.session, i.src_cd) != "RISK" or not (i.src_key or "").isdigit():
            raise Conflict("리스크에서 전환한 이슈가 아닙니다.")
        return {"program_id": "04-11", "key": {"risk_seq": int(i.src_key)}}
