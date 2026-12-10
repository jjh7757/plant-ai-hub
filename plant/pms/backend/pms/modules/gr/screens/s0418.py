"""04-18 작업 산출물 탭 (설계서 04 5.17절, 4.5절) — 02 작업 상세(02-07)의 `산출물` 탭에 끼우는 부품. 메뉴 `PIN04`·`MYW01`(02-07과 03 내 작업), 메뉴에는 없다.

**여는 키**: `{program_id: "04-18", key: {task_seq}}`(조회 조건 `cond.task_seq`도 같다). 02가 끼우는 쪽에서 02-07의 `task_seq`를 그대로 넘기면 된다.

머리: 작업(`task_label`) · 지정 산출물 종류(`deliv_kind_name`, 02 `wb_task.deliv_kind_seq`) · 한 줄 `required_text`(03 화면과 같은 문구: `필수 산출물: 용접 기록 — 등록됨` /
`필수: 용접 기록 (미등록)`, 필수 대상이 아니면 `산출물 종류: …`, 게이트 작업이면 "게이트 심사로 완료됩니다. 심사 보고서는 게이트 리뷰에서 올립니다"를 덧붙인다).
시트 `files`: 산출물 분류 · 파일명 · 버전 · 등록자 · 등록일 · 평가 · (삭제) — 파일 하나가 한 줄이다. 통제기술 산출물을 열 수 없는 사람에게는 그 글의 파일을 보이지 않는다.

- `upload`(액션, params `kind_seq`·`file_name`·`file_data`(base64)·`as_new_version`): 작업 + 산출물 종류가 같은 글이 있으면 그 글에 파일을 더하고, 없으면 제목·내용이 파일명인
  새 글을 만든다(4.5절). 분류를 비우면 작업의 지정 산출물 종류. 여러 파일은 한 파일씩 부른다. 팀원·협력업체는 담당 작업만(`DV_UPLOAD` + 행 조건, 403).
  같은 이름의 파일이 있으면 409 `same_name`.
- `remove`(액션, rows = 파일): **내가 올린 파일만**, 작업 실적이 승인되기 전에만(403·409).
- Jump `new_doc`(머리): 04-15 새 문서(작업이 채워짐). Jump `open_doc`(파일 줄): 04-15 그 글.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code_name
from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, ScreenContext, Sheet, screen

from ....screenbase import PmsScreen
from .. import deliv
from ..deliv_view import new_init
from ..models import DvDoc, DvFile, DvKind
from .s0415 import decode

FILE_COLS = [
    F("doc_seq", "산출물", "int", hidden=True), F("file_seq", "파일", "int", hidden=True), F("kind_name", "산출물 분류", readonly=True, width=130),
    F("file_name", "파일명", readonly=True, width=260), F("ver", "버전", readonly=True, width=60), F("uploaded_by_name", "등록자", readonly=True, width=90),
    F("uploaded_at", "등록일", "datetime", readonly=True, width=140), F("eval_text", "평가", readonly=True, width=70), F("can_remove", "삭제 가능", "check", hidden=True),
]
GATE_NOTE = "게이트 심사로 완료됩니다. 심사 보고서는 게이트 리뷰에서 올립니다."


def required_text(s, task, info: dict | None, is_gate: bool) -> str:
    """03 화면과 같은 문구(5.17절)."""
    kind = (info or {}).get("kind_name") or "미지정"
    if info and info.get("is_required"):
        text = f"필수 산출물: {kind} — 등록됨" if info.get("registered") else f"필수: {kind} (미등록)"
    elif kind != "미지정":
        text = f"산출물 종류: {kind} (필수 아님)"
    else:
        text = "산출물 종류: 미지정"
    return f"{text} {GATE_NOTE}" if is_gate else text


@screen("04-18")
class TaskDelivScreen(PmsScreen):
    module = "gr"
    menu_cd = ("PIN04", "MYW01")
    in_menu = False
    name = "작업 산출물 탭"
    kind = "입력"
    buttons = ["query"]
    cond = [F("task_seq", "작업", "int", hidden=True)]
    head = Head(key=["task_seq"], fields=[
        F("task_seq", "작업", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True), F("task_label", "작업", readonly=True),
        F("deliv_kind_seq", "지정 산출물 종류 키", "int", hidden=True), F("deliv_kind_name", "산출물 종류", readonly=True), F("required_text", "필수 여부", readonly=True),
        F("is_gate_task", "게이트 작업", "check", hidden=True), F("can_upload", "올리기 가능", "check", hidden=True)])
    sheets = [Sheet(id="files", label="산출물", key=["file_seq"], columns=FILE_COLS, editable=False, row_add=False, row_delete=False, dblclick_jump="open_doc")]
    jumps = [Jump(id="new_doc", label="산출물 등록", target="04-15", from_="head"), Jump(id="open_doc", label="산출물 상세", target="04-15", from_="files")]
    actions = [
        Action(id="upload", label="파일 올리기", need="rw", scope="doc",
               params=[F("kind_seq", "산출물 분류", "help", help="dv_kind"), F("file_name", "파일명", required=True),
                       F("file_data", "파일 내용(base64)", "textarea", required=True), F("as_new_version", "같은 이름이면 새 버전으로", "check")]),
        Action(id="remove", label="삭제", need="rw", scope="rows", ask="선택한 파일을 삭제하시겠습니까?"),
    ]

    def _task(self, ctx: ScreenContext, seq):
        from ...pj.models import WbTask

        t = ctx.session.get(WbTask, int(seq)) if seq not in (None, "") else None
        if t is None:
            raise NotFound("작업을 찾을 수 없습니다.")
        self.require_project(ctx, t.pjt_seq)
        return t

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        from ..services import file_list, gate_of_task

        s = ctx.session
        seq = (key or {}).get("task_seq") or cond.get("task_seq")
        if not seq:
            return {"head": None, "sheets": {}}
        t = self._task(ctx, seq)
        v = deliv.Viewer(s, ctx.user.user_seq)
        info = deliv.required_check(s, task_seqs=[t.task_seq]).get(t.task_seq)
        is_gate = bool(gate_of_task(s, task_seq=t.task_seq).get("is_gate_task"))
        from .. import qutil as q

        head = {"task_seq": t.task_seq, "pjt_seq": t.pjt_seq, "task_label": q.task_label(t), "deliv_kind_seq": t.deliv_kind_seq,
                "deliv_kind_name": (info or {}).get("kind_name") or "미지정", "required_text": required_text(s, t, info, is_gate), "is_gate_task": is_gate,
                "can_upload": deliv.can_upload(s, ctx.user.user_seq, t.pjt_seq, t.task_seq)}
        kinds = {k.kind_seq: k.kind_name for k in s.scalars(select(DvKind))}
        frozen = deliv.actual_approved(t)
        rows = []
        for d in s.scalars(select(DvDoc).where(DvDoc.task_seq == t.task_seq, DvDoc.is_deleted == False).order_by(DvDoc.doc_seq)):  # noqa: E712
            if v.locked(d):  # 통제기술 미지정·협력업체의 남의 작업 글·DV_OPEN 없음: 파일 이름을 내주지 않는다(권한 점검 4)
                continue
            ev = "파일없음" if not d.file_cnt else ("—" if d.eval_cd is None else code_name(d.eval_cd, session=s))
            for f in file_list(s, owner_kind=deliv.OWNER_DOC, owner_key=d.doc_seq):
                first = deliv.uploader_of(s, s.get(DvFile, f["file_seq"]))
                rows.append({"doc_seq": d.doc_seq, "file_seq": f["file_seq"], "kind_name": kinds.get(d.kind_seq), "file_name": f["file_name"], "ver": f"v{f['ver_no']}",
                             "uploaded_by_name": f["uploaded_by_name"], "uploaded_at": f["uploaded_at"], "eval_text": ev,
                             "can_remove": bool(not frozen and first == ctx.user.user_seq)})
        return {"head": head, "sheets": {"files": {"rows": rows}}}

    def action_upload(self, ctx, key, rows, params):
        s = ctx.session
        t = self._task(ctx, (key or {}).get("task_seq"))
        self.require_project(ctx, t.pjt_seq, "DV_UPLOAD")
        kind_seq = params.get("kind_seq") or t.deliv_kind_seq
        if not kind_seq:
            raise Invalid("산출물 분류를 고르십시오. 이 작업에는 지정된 산출물 종류가 없습니다.")
        data = decode(params)
        doc = s.scalars(select(DvDoc).where(DvDoc.task_seq == t.task_seq, DvDoc.kind_seq == int(kind_seq), DvDoc.is_deleted == False)  # noqa: E712
                        .order_by(DvDoc.doc_seq)).first()
        created = False
        if doc is None:
            name = (params["file_name"] or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
            doc = deliv.create_doc(s, user_seq=ctx.user.user_seq, pjt_seq=t.pjt_seq, kind_seq=kind_seq, title=name, content=name, task_seq=t.task_seq)
            created = True
        r = deliv.add_file(s, user_seq=ctx.user.user_seq, doc_seq=doc.doc_seq, file_name=params["file_name"], data=data, as_new_version=bool(params.get("as_new_version")))
        return {"message": "파일을 올렸습니다.", "result": {"doc_seq": doc.doc_seq, "file_seq": r["file_seq"], "ver_no": r["ver_no"], "created_doc": created},
                "key": {"task_seq": t.task_seq}}

    def action_remove(self, ctx, key, rows, params):
        if not rows or rows[0].get("file_seq") is None:
            raise Invalid("파일을 고르십시오.")
        f, d = deliv._file_in_doc(ctx.session, rows[0]["file_seq"])
        self.require_project(ctx, d.pjt_seq, "DV_UPLOAD")
        deliv.remove_file(ctx.session, user_seq=ctx.user.user_seq, file_seq=f.file_seq, own_only=True)
        return {"message": "파일을 삭제했습니다.", "key": {"task_seq": d.task_seq}}

    def jump_new_doc(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """[산출물 등록]: 작업이 채워진 채로 04-15 새 문서. 올릴 수 없는 사람이면 거절한다."""
        t = self._task(ctx, (rows[0] if rows else {}).get("task_seq"))
        if not deliv.can_upload(ctx.session, ctx.user.user_seq, t.pjt_seq, t.task_seq):
            from plant_common.errors import Forbidden

            raise Forbidden("이 작업에는 산출물을 등록할 수 없습니다. 팀원·협력업체는 담당 작업의 산출물만 등록할 수 있습니다.")
        return {"program_id": "04-15", "init": new_init(ctx.session, ctx.user.user_seq, t.pjt_seq, t.task_seq)}

    def jump_open_doc(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("doc_seq") is None:
            raise Invalid("산출물을 고르십시오.")
        return {"program_id": "04-15", "key": {"doc_seq": rows[0]["doc_seq"]}}


