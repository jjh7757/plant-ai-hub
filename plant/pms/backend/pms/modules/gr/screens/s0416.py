"""04-16 파일 버전 이력 (설계서 04 5.15절, 4.5절) — 04-15의 [이력] 창. 메뉴에는 없다(04-15와 같은 메뉴 코드로 열린다).

조회 키 `file_seq`(조건 `file_seq`로도 받는다). 머리: 산출물 제목·파일명. 시트 `versions`: 버전 · 파일명 · 크기 · 등록자 · 등록일 · 변경 메모 · 현재(✓), 새 것부터.
파일명은 현재 파일의 이름이다(`dv_file_ver`에는 이름 칸이 없다). 통제기술 산출물을 열람 지정자·등록자·PM이 아닌 사람이 열면 403.

- [내려받기] 액션 `download`(rows = 버전 한 줄): 응답 `result`에 `{file_name, content_type, size_bytes, data_b64}`. `file_get`이 권한·SHA-256·기록을 한다.
- [복원] 액션 `restore`(rows = 버전 한 줄): 고른 버전을 복사해 새 버전(v1을 복원하면 v4)으로 올린다. 기존 버전은 지우지 않는다. 등록자·PM만(403).
"""

from __future__ import annotations

import base64

from plant_common.errors import Forbidden, Invalid
from plant_common.screen import Action, F, Head, ScreenContext, Sheet, screen

from ....screenbase import PmsScreen
from .. import deliv
from ..deliv_view import version_rows

COLS = [
    F("file_ver_seq", "버전 키", "int", hidden=True), F("ver_no", "버전 번호", "int", hidden=True), F("ver", "버전", readonly=True, width=60),
    F("file_name", "파일명", readonly=True, width=240), F("size_bytes", "크기", "int", readonly=True, width=90), F("uploaded_by_name", "등록자", readonly=True, width=90),
    F("uploaded_at", "등록일", "datetime", readonly=True, width=140), F("ver_memo", "변경 메모", readonly=True, width=240),
    F("is_current", "현재", "check", readonly=True, width=50), F("restored_from_ver", "복원 원본 버전", "int", hidden=True),
]


@screen("04-16")
class FileVersionScreen(PmsScreen):
    module = "gr"
    menu_cd = ("PRJ03", "PIN11", "PIN04", "MYW01")
    in_menu = False
    name = "파일 버전 이력"
    kind = "조회"
    buttons = ["query"]
    cond = [F("file_seq", "파일", "int", hidden=True)]
    head = Head(key=["file_seq"], fields=[
        F("file_seq", "파일", "int", hidden=True), F("doc_seq", "산출물", "int", hidden=True), F("doc_title", "산출물 제목", readonly=True), F("file_name", "파일명", readonly=True),
        F("can_restore", "복원 가능", "check", hidden=True), F("can_download", "내려받기 가능", "check", hidden=True)])
    sheets = [Sheet(id="versions", label="버전", key=["ver_no"], columns=COLS, editable=False, row_add=False, row_delete=False)]
    actions = [Action(id="download", label="내려받기", need="read", scope="rows"), Action(id="restore", label="복원", need="rw", scope="rows", ask="선택한 버전을 새 버전으로 복원하시겠습니까?")]

    def _file(self, ctx: ScreenContext, seq):
        f, d = deliv._file_in_doc(ctx.session, seq)
        self.require_project(ctx, d.pjt_seq)
        v = deliv.Viewer(ctx.session, ctx.user.user_seq)
        if v.controlled_blocked(d):
            raise Forbidden("통제기술 산출물은 열람이 지정된 사람만 열 수 있습니다.")
        if v.locked(d):  # 권한 점검 4: 목록만 보이는 글(협력업체의 남의 작업, DV_OPEN 없음)은 버전 이력도 열 수 없다
            raise Forbidden("이 산출물의 파일은 열 수 없습니다. 목록만 볼 수 있습니다.")
        return f, d

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        seq = (key or {}).get("file_seq") or cond.get("file_seq")
        if not seq:
            return {"head": None, "sheets": {}}
        s = ctx.session
        f, d = self._file(ctx, seq)
        v = deliv.Viewer(s, ctx.user.user_seq)
        head = {"file_seq": f.file_seq, "doc_seq": d.doc_seq, "doc_title": d.title, "file_name": f.file_name,
                "can_restore": bool(v.is_owner(d) and deliv.can_upload(s, ctx.user.user_seq, d.pjt_seq, d.task_seq)), "can_download": v.can_download(d)}
        return {"head": head, "sheets": {"versions": {"rows": version_rows(s, f)}}}

    def _ver(self, rows: list[dict]) -> int:
        if not rows or rows[0].get("ver_no") is None:
            raise Invalid("버전을 고르십시오.")
        return int(rows[0]["ver_no"])

    def action_download(self, ctx, key, rows, params):
        f, d = self._file(ctx, (key or {}).get("file_seq"))
        self.require_project(ctx, d.pjt_seq, "DV_OPEN")
        r = deliv.download(ctx.session, user_seq=ctx.user.user_seq, file_seq=f.file_seq, ver_no=self._ver(rows), via="SINGLE")
        return {"message": "파일을 가져왔습니다.", "result": {"file_name": r["file_name"], "content_type": r["content_type"], "size_bytes": r["size_bytes"],
                                                            "data_b64": base64.b64encode(r["data"]).decode("ascii")}}

    def action_restore(self, ctx, key, rows, params):
        f, d = self._file(ctx, (key or {}).get("file_seq"))
        self.require_project(ctx, d.pjt_seq, "DV_UPLOAD")
        r = deliv.restore_version(ctx.session, user_seq=ctx.user.user_seq, file_seq=f.file_seq, ver_no=self._ver(rows))
        return {"message": f"v{self._ver(rows)}을 복원해 v{r['ver_no']}로 올렸습니다.", "result": {"ver_no": r["ver_no"]}, "key": {"file_seq": f.file_seq}}
