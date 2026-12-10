"""04-15 산출물 등록·상세 (설계서 04 5.14절, 4.5·7.10·7.13절, 8.2·8.3절) — 04-13·04-14의 상세 창. 공용 틀에는 창이 없어 탭으로 열린다(구현 안내 2절).

머리: 프로젝트 ★ · 작업 · 산출물 종류 ★ · 필수산출물(회) · 제목 ★ · 내용 · 등급 ★ · 출처 ★ · 등록자 · 생성일 · 평가(종류가 평가 대상일 때). 탭: 첨부파일 / 열람 지정(등급이 통제기술이고
등록자·PM일 때) / 평가 / 댓글 / 내려받기 기록(PM·시스템 관리자). 새 산출물은 04-13·04-14·04-18의 Jump가 `{init}`로 채워 연다.
머리의 숨은 `can_*`·`show_acl`·`locked`·`blocked`는 지금 사람이 할 수 있는 일(화면이 버튼을 보일 때 쓴다. 서버는 어느 요청이든 다시 판정한다).

- 저장: `_state`가 `A`거나 `doc_seq`가 없으면 등록(`deliv.create_doc` — `DV_UPLOAD` + 팀원·협력업체는 담당 작업만, 등급·출처 7.10절). 있는 글은 등록자·PM만 고친다
  (낙관적 잠금은 머리의 `updated_at`, 409). 프로젝트는 바꿀 수 없다. 시트 `acl`(열람 지정)의 추가·삭제도 같은 저장에서 처리한다(등록자·PM, 통제기술 글만).
- 통제기술 산출물을 열람 지정자·등록자·PM이 아닌 사람이 열면 제목만 보인다(내용·파일·댓글 비움, 8.2절).
- 파일(액션, 내용은 `file_data`에 base64 글): `file_add`(새 파일 v1. 같은 이름이 있으면 409 `same_name` — `as_new_version`을 켜고 다시 부르면 새 버전), `file_version`(rows = 파일, [새 버전]),
  `file_download`(개별)·`file_view`(열람, `PREVIEW`)는 응답 `result`에 `{file_name, content_type, size_bytes, data_b64}`, `file_remove`. [이력]은 Jump `history`(04-16).
  내려받기·열람은 `file_get`이 권한(01 `DV_OPEN`, 통제기술 열람 지정, 협력업체는 담당 작업만·대외비 이상은 열람만)·SHA-256 대조·기록을 한다.
- 평가(액션 `evaluate`, params `eval_cd`·`opinion`): 평가 대상 종류만, PM·PMO·점검자·그 작업의 승인자. `보완필요`·`부적합`이면 등록자에게 DV-02. 댓글(`comment_add`·`comment_delete`):
  쓰면 등록자에게 DV-01(본인 제외).
"""

from __future__ import annotations

import base64
import binascii

from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, Option, ScreenContext, Sheet, Tab, check_updated_at, screen

from ....screenbase import PmsScreen
from .. import comment as comment_mod
from .. import deliv
from ..deliv_view import comment_rows, doc_head, file_rows, log_rows
from ..models import DvComment, DvFile

EVAL_OPTIONS = [Option(value="적합", label="적합"), Option(value="보완필요", label="보완필요"), Option(value="부적합", label="부적합")]
HEAD_FIELDS = [
    F("doc_seq", "산출물", "int", hidden=True),
    F("pjt_seq", "프로젝트", "help", help="pjt", required=True, key_edit=True),
    F("task_seq", "작업", "help", help="dv_task", help_ctx=["pjt_seq"]),
    F("kind_seq", "산출물 종류", "help", help="dv_kind", required=True),
    F("required_text", "필수산출물", readonly=True),
    F("title", "제목", required=True),
    F("content", "내용", "textarea"),
    F("sec_grade", "등급", "code", major="1008", required=True),
    F("data_origin", "출처", "code", major="1009", required=True),
    F("created_by_name", "등록자", readonly=True),
    F("created_at", "생성일", "datetime", readonly=True),
    F("eval_cd", "평가", "code", major="4031", readonly=True),
    F("eval_opinion", "평가 의견", "textarea", readonly=True),
    F("eval_by_name", "평가자", readonly=True),
    F("eval_at", "평가일", "datetime", readonly=True),
    F("need_eval", "평가 대상", "check", hidden=True),
    F("show_acl", "열람 지정 표시", "check", hidden=True),
    F("can_edit", "수정 가능", "check", hidden=True),
    F("can_upload", "파일 올리기 가능", "check", hidden=True),
    F("can_download", "내려받기 가능", "check", hidden=True),
    F("can_view_only", "열람만 가능", "check", hidden=True),
    F("can_evaluate", "평가 가능", "check", hidden=True),
    F("can_delete", "삭제 가능", "check", hidden=True),
    F("can_log", "내려받기 기록 보기", "check", hidden=True),
    F("locked", "잠김", "check", hidden=True),
    F("blocked", "제목만 보임", "check", hidden=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
EVAL_NAMES = ["eval_cd", "eval_opinion", "eval_by_name", "eval_at"]
SAVE_VALUES = ("title", "content", "kind_seq", "task_seq", "sec_grade", "data_origin")
FILE_COLS = [
    F("file_seq", "파일", "int", hidden=True), F("file_name", "파일명", readonly=True, width=260), F("ver", "버전", readonly=True, width=60),
    F("uploaded_by_name", "등록자", readonly=True, width=90), F("uploaded_at", "등록일", "datetime", readonly=True, width=140),
    F("size_bytes", "크기", "int", readonly=True, width=90), F("uploaded_by", "등록자 키", "int", hidden=True), F("can_remove", "삭제 가능", "check", hidden=True),
]
ACL_COLS = [F("user_seq", "열람 지정", "help", help="user", required=True), F("is_fixed", "기본 포함(등록자·PM)", "check", readonly=True, width=120)]
COMMENT_COLS = [
    F("comment_seq", "댓글", "int", hidden=True), F("user_name", "작성자", readonly=True, width=90), F("created_at", "일시", "datetime", readonly=True, width=140),
    F("body", "내용", readonly=True, width=420), F("mine", "내 댓글", "check", hidden=True),
]
LOG_COLS = [
    F("log_seq", "기록", "int", hidden=True), F("down_at", "일시", "datetime", readonly=True, width=140), F("user_name", "사람", readonly=True, width=90),
    F("file_name", "파일", readonly=True, width=200), F("ver", "버전", readonly=True, width=60), F("via", "방식", readonly=True, width=60),
    F("reason", "사유", readonly=True, width=240), F("client_ip", "접속 주소", readonly=True, width=120),
]
FILE_PARAMS = [F("file_name", "파일명", required=True), F("file_data", "파일 내용(base64)", "textarea", required=True), F("ver_memo", "변경 메모"),
               F("as_new_version", "같은 이름이면 새 버전으로", "check")]
VERSION_PARAMS = [F("file_name", "파일명", required=True), F("file_data", "파일 내용(base64)", "textarea", required=True), F("ver_memo", "변경 메모")]


def _sheet(sid: str, label: str, key: str, cols: list, **kw) -> Sheet:
    return Sheet(id=sid, label=label, key=[key], columns=cols, **{"editable": False, "row_add": False, "row_delete": False, **kw})


def decode(params: dict) -> bytes:
    try:
        return base64.b64decode(params.get("file_data") or "", validate=True)
    except (binascii.Error, ValueError):
        raise Invalid("파일 내용이 base64 글이 아닙니다.") from None


def file_result(r: dict) -> dict:
    return {"file_name": r["file_name"], "content_type": r["content_type"], "size_bytes": r["size_bytes"], "data_b64": base64.b64encode(r["data"]).decode("ascii")}


@screen("04-15")
class DelivDetailScreen(PmsScreen):
    module = "gr"
    menu_cd = ("PRJ03", "PIN11", "PIN04", "MYW01")  # 04-13·04-14와 02-07·03 내 작업의 산출물 탭에서 열린다. 메뉴에는 잎으로 보이지 않는다
    in_menu = False
    name = "산출물 등록·상세"
    kind = "입력"
    buttons = ["new", "query", "save", "delete"]
    cond = [F("doc_seq", "산출물", "int")]
    head = Head(key=["doc_seq"], fields=HEAD_FIELDS)
    tabs = [
        Tab(id="files", label="첨부파일", blocks=["files"]), Tab(id="acl", label="열람 지정", blocks=["acl"]),
        Tab(id="eval", label="평가", blocks=[], head_fields=EVAL_NAMES), Tab(id="comments", label="댓글", blocks=["comments"]),
        Tab(id="log", label="내려받기 기록", blocks=["log"]),
    ]
    sheets = [
        _sheet("files", "첨부파일", "file_seq", FILE_COLS), _sheet("acl", "열람 지정", "user_seq", ACL_COLS, editable=True, row_add=True, row_delete=True),
        _sheet("comments", "댓글", "comment_seq", COMMENT_COLS), _sheet("log", "내려받기 기록", "log_seq", LOG_COLS),
    ]
    jumps = [Jump(id="history", label="이력", target="04-16", from_="files")]
    actions = [
        Action(id="file_add", label="파일 올리기", need="rw", scope="doc", params=FILE_PARAMS),
        Action(id="file_version", label="새 버전", need="rw", scope="rows", params=VERSION_PARAMS),
        Action(id="file_download", label="내려받기", need="read", scope="rows"),
        Action(id="file_view", label="열람", need="read", scope="rows"),
        Action(id="file_remove", label="파일 삭제", need="rw", scope="rows", ask="선택한 파일을 삭제하시겠습니까?"),
        Action(id="evaluate", label="평가 저장", need="rw", scope="doc",
               params=[F("eval_cd", "평가", "select", options=EVAL_OPTIONS, required=True), F("opinion", "평가 의견", "textarea")]),
        Action(id="comment_add", label="댓글 저장", need="rw", scope="doc", params=[F("body", "댓글", "textarea", required=True)]),
        Action(id="comment_delete", label="댓글 삭제", need="rw", scope="rows", ask="내 댓글을 삭제하시겠습니까?"),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        seq = (key or {}).get("doc_seq") or cond.get("doc_seq")
        if not seq:
            return {"head": None, "sheets": {}}
        d = deliv.doc_of(s, seq)
        self.require_project(ctx, d.pjt_seq)
        v = deliv.Viewer(s, ctx.user.user_seq)
        head = doc_head(s, v, d)
        blocked = head["blocked"]
        return {"head": head, "sheets": {
            "files": {"rows": [] if blocked else file_rows(s, v, d)},
            "acl": {"rows": deliv.acl_rows(s, d) if head["show_acl"] else []},
            "comments": {"rows": [] if blocked else comment_rows(s, d, ctx.user.user_seq)},
            "log": {"rows": log_rows(s, d) if head["can_log"] else []}}}

    # ---------- 저장·삭제 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        h = head or {}
        uid = ctx.user.user_seq
        values = {k: h.get(k) for k in SAVE_VALUES if k in h}
        if h.get("_state") == "A" or not h.get("doc_seq"):
            pjt = h.get("pjt_seq")
            if not pjt:
                raise Invalid("프로젝트를 고르십시오.")
            self.require_project(ctx, int(pjt), "DV_UPLOAD")
            d = deliv.create_doc(s, user_seq=uid, pjt_seq=int(pjt), kind_seq=values.get("kind_seq"), title=values.get("title"), content=values.get("content"),
                                 task_seq=values.get("task_seq"), sec_grade=values.get("sec_grade"), data_origin=values.get("data_origin"))
            return {"key": {"doc_seq": d.doc_seq}, "message": "산출물을 등록했습니다. 파일은 저장한 뒤 올립니다."}
        d = deliv.doc_of(s, h["doc_seq"])
        self.require_project(ctx, d.pjt_seq, "DV_UPLOAD")
        if h.get("pjt_seq") not in (None, "", d.pjt_seq):
            raise Invalid("산출물의 프로젝트는 바꿀 수 없습니다.")
        check_updated_at(d, h.get("updated_at"))
        changed = deliv.update_doc(s, user_seq=uid, doc_seq=d.doc_seq, values=values)
        acl = sheets.get("acl") or []
        add = [int(r["user_seq"]) for r in acl if r.get("_state") == "A" and r.get("user_seq")]
        rem = [int(r["user_seq"]) for r in acl if r.get("_state") == "D" and r.get("user_seq")]
        res = deliv.set_acl(s, user_seq=uid, doc_seq=d.doc_seq, add=add, remove=rem) if (add or rem) else {"added": [], "removed": []}
        done = bool(changed or res["added"] or res["removed"])
        return {"key": {"doc_seq": d.doc_seq}, "message": "저장했습니다." if done else "바뀐 내용이 없습니다."}

    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        d = deliv.doc_of(ctx.session, (key or {}).get("doc_seq"))
        self.require_project(ctx, d.pjt_seq, "DV_UPLOAD")
        deliv.delete_doc(ctx.session, user_seq=ctx.user.user_seq, doc_seq=d.doc_seq)
        return {"message": "산출물을 삭제했습니다."}

    # ---------- 파일 ----------
    def _doc(self, ctx: ScreenContext, key: dict | None, action: str | None) -> deliv.DvDoc:
        d = deliv.doc_of(ctx.session, (key or {}).get("doc_seq"))
        self.require_project(ctx, d.pjt_seq, action)
        return d

    def _file(self, ctx: ScreenContext, rows: list[dict], action: str | None) -> tuple[DvFile, deliv.DvDoc]:
        if not rows or rows[0].get("file_seq") is None:
            raise Invalid("파일을 고르십시오.")
        f, d = deliv._file_in_doc(ctx.session, rows[0]["file_seq"])
        self.require_project(ctx, d.pjt_seq, action)
        return f, d

    def action_file_add(self, ctx, key, rows, params):
        d = self._doc(ctx, key, "DV_UPLOAD")
        r = deliv.add_file(ctx.session, user_seq=ctx.user.user_seq, doc_seq=d.doc_seq, file_name=params["file_name"], data=decode(params),
                           ver_memo=params.get("ver_memo"), as_new_version=bool(params.get("as_new_version")))
        return {"message": f"파일을 올렸습니다(v{r['ver_no']}).", "result": {"file_seq": r["file_seq"], "ver_no": r["ver_no"]}, "key": {"doc_seq": d.doc_seq}}

    def action_file_version(self, ctx, key, rows, params):
        f, d = self._file(ctx, rows, "DV_UPLOAD")
        r = deliv.add_file(ctx.session, user_seq=ctx.user.user_seq, doc_seq=d.doc_seq, file_name=params["file_name"], data=decode(params),
                           ver_memo=params.get("ver_memo"), file_seq=f.file_seq)
        return {"message": f"새 버전을 올렸습니다(v{r['ver_no']}).", "result": {"file_seq": r["file_seq"], "ver_no": r["ver_no"]}, "key": {"doc_seq": d.doc_seq}}

    def _get(self, ctx, rows, via: str) -> dict:
        f, d = self._file(ctx, rows, "DV_OPEN")
        r = deliv.download(ctx.session, user_seq=ctx.user.user_seq, file_seq=f.file_seq, via=via)
        return {"message": "파일을 가져왔습니다.", "result": file_result(r)}

    def action_file_download(self, ctx, key, rows, params):
        return self._get(ctx, rows, "SINGLE")

    def action_file_view(self, ctx, key, rows, params):
        return self._get(ctx, rows, "PREVIEW")

    def action_file_remove(self, ctx, key, rows, params):
        f, d = self._file(ctx, rows, "DV_UPLOAD")
        deliv.remove_file(ctx.session, user_seq=ctx.user.user_seq, file_seq=f.file_seq)
        return {"message": "파일을 삭제했습니다.", "key": {"doc_seq": d.doc_seq}}

    # ---------- 평가 ----------
    def action_evaluate(self, ctx, key, rows, params):
        d = self._doc(ctx, key, None)
        if deliv.Viewer(ctx.session, ctx.user.user_seq).controlled_blocked(d):  # 권한 점검 9: 열람 지정이 없는 통제기술 글은 평가도 못 한다
            raise Forbidden("통제기술 산출물은 열람이 지정된 사람만 평가할 수 있습니다.")
        r = deliv.evaluate(ctx.session, doc_seq=d.doc_seq, eval_cd=params["eval_cd"], evaluator_user_seq=ctx.user.user_seq, opinion=params.get("opinion"))
        return {"message": "평가를 저장했습니다.", "result": r, "key": {"doc_seq": d.doc_seq}}

    # ---------- 댓글 ----------
    def action_comment_add(self, ctx, key, rows, params):
        d = self._doc(ctx, key, None)
        v = deliv.Viewer(ctx.session, ctx.user.user_seq)
        if v.controlled_blocked(d):
            raise Forbidden("통제기술 산출물은 열람이 지정된 사람만 댓글을 달 수 있습니다.")
        if v.locked(d):  # 권한 점검 4: 댓글이 보이지 않는 글(자물쇠)에는 댓글을 달 수 없다
            raise Forbidden("이 산출물은 열 수 없어 댓글을 달 수 없습니다.")
        r = comment_mod.add(ctx.session, owner_kind="DVDOC", owner_key=d.doc_seq, pjt_seq=d.pjt_seq, body=params.get("body"), user_seq=ctx.user.user_seq)
        return {"message": "댓글을 저장했습니다.", "result": r, "key": {"doc_seq": d.doc_seq}}

    def action_comment_delete(self, ctx, key, rows, params):
        if not rows or rows[0].get("comment_seq") is None:
            raise Invalid("삭제할 댓글을 고르십시오.")
        c = ctx.session.get(DvComment, int(rows[0]["comment_seq"]))
        if c is None or c.owner_kind != "DVDOC":
            raise NotFound("댓글을 찾을 수 없습니다.")
        self.require_project(ctx, c.pjt_seq, None)
        comment_mod.remove(ctx.session, comment_seq=c.comment_seq, user_seq=ctx.user.user_seq)
        return {"message": "댓글을 삭제했습니다."}

    # ---------- Jump ----------
    def jump_history(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("file_seq") is None:
            raise Invalid("파일을 고르십시오.")
        return {"program_id": "04-16", "key": {"file_seq": rows[0]["file_seq"]}}


