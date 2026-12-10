"""06-10 데이터북목차출력 (출력, MES 06 5.10절, 7.16절, 8.3절).

- 06-08 [목차 출력]·[발행 이력]의 [그 Rev 목차 출력]이 여는 출력 화면이다(메뉴에는 없다, 2절). **조회조건 + 미리 보기(머리·목차·수록 파일·점검 요약) + [출력] 버튼**이다.
  [출력]은 `open_url`로 PDF 주소(`print_api` `…/toc.pdf?rev=`)를 돌려준다. 인쇄는 브라우저가 한다.
- 조회조건: 공장★, 데이터북번호★, Rev(비우면 마지막 발행 Rev, 발행 전이면 초안). 발행된 Rev는 발행 때 고정한 수록 목록(`db_issue_file`)으로 그리고
  조립중·개정중은 "초안"이다(규칙 ①②).
- 출력의 등급은 출력에 든 것 중 가장 높은 등급이다: 열람 상한을 넘으면 미리 보기도 PDF도 403이다(7.16절, 규칙 ④). 공장은 읽기 공장(403).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.screen import Action, F, Head, Screen, ScreenContext, Sheet, screen

from ..common import grade_over, print_allowed
from ..models import DbBook
from ..print_services import toc_data
from ._common import cond_plant, fe, need_read_plant, plant_cond

PID = "06-10"

HEAD_FIELDS = [
    F("book_seq", "데이터북", "int", hidden=True),
    F("rev", "Rev", "int", hidden=True),
    F("title", "제목", readonly=True, width=3),
    F("company", "회사", readonly=True, width=2),
    F("book_rev", "데이터북번호·Rev", readonly=True, width=2),
    F("pjt_text", "프로젝트", readonly=True, width=3),
    F("cust_name", "매출처명", readonly=True, width=2),
    F("unit_text", "호기", readonly=True, width=3),
    F("issued_text", "발행일·발행한 사람", readonly=True, width=2),
    F("sec_grade", "등급", "code", major="1511", readonly=True),
    F("draft_text", "초안 표시", readonly=True),
]
SEC_COLS = [
    F("sec_no", "순번", readonly=True, width=50), F("sec_name", "목차 항목", readonly=True, width=240), F("guide_text", "안내 글", readonly=True, width=200),
    F("req_name", "요구", readonly=True, width=80), F("fill_name", "수록 상태", readonly=True, width=80), F("item_cnt", "수록 수", "int", readonly=True, width=60),
    F("na_reason", "해당없음 사유", readonly=True, width=160),
]
FILE_COLS = [
    F("sec_no", "목차 순번", readonly=True, width=60), F("title", "항목 제목", readonly=True, width=220), F("src_no", "원천번호", readonly=True, width=110),
    F("file_name", "파일명", readonly=True, width=200), F("page_count", "쪽 수", "int", readonly=True, width=50), F("hash12", "해시 앞 12자", readonly=True, width=100),
    F("grade_name", "등급", readonly=True, width=70),
]
CHK_COLS = [
    F("check_name", "점검항목", readonly=True, width=130), F("result_name", "결과", readonly=True, width=60), F("target_text", "대상", readonly=True, width=240),
    F("detail", "내용", readonly=True, width=300),
]
RO = dict(editable=False, row_add=False, row_delete=False)


@screen(PID)
class BookTocScreen(Screen):
    module = "db"
    name = "데이터북목차출력"
    kind = "조회"
    buttons = ["query"]
    cond = [plant_cond(required=True), F("book_no", "데이터북번호", required=True), F("rev", "Rev", "int")]
    head = Head(key=["book_seq", "rev"], fields=HEAD_FIELDS)
    sheets = [
        Sheet(id="secs", label="목차", key=["sec_no"], columns=SEC_COLS, **RO),
        Sheet(id="files", label="수록 파일 목록", key=["sec_no", "file_name"], columns=FILE_COLS, **RO),
        Sheet(id="check", label="점검 요약", key=["check_name"], columns=CHK_COLS, **RO),
    ]
    actions = [Action(id="print", label="출력", need="read", scope="doc")]

    def _book(self, ctx: ScreenContext, cond: dict, key: dict | None) -> DbBook:
        s = ctx.session
        if key and key.get("book_seq"):
            b = s.get(DbBook, int(key["book_seq"]))
        else:
            plant = cond_plant(ctx, cond)
            no = (cond.get("book_no") or "").strip()
            if not no:
                raise Invalid("데이터북번호를 넣으십시오.", [fe("cond", "book_no", "필수 항목입니다.")])
            b = s.scalars(select(DbBook).where(DbBook.plant_seq == plant, DbBook.book_no == no)).first()
        if b is None:
            raise NotFound("데이터북이 없습니다. 다시 조회하십시오.")
        need_read_plant(ctx, b.plant_seq)
        return b

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        b = self._book(ctx, cond, key)
        rev = cond.get("rev")
        rev = int(rev) if rev not in (None, "") else None
        td = toc_data(s, b, rev, printer=ctx.user.user_name or ctx.user.user_id)
        if grade_over(ctx.user, td["grade"], s):
            raise Forbidden("이 데이터북의 등급이 열람 상한을 넘어 출력할 수 없습니다.")  # 7.16절
        h = td["head"]
        head = {"book_seq": b.book_seq, "rev": rev, "title": f"데이터북 {h['book_no']}" + (f" Rev.{h['rev']}" if h["rev"] is not None else " (초안)"), "company": h["company"],
                "book_rev": f"{h['book_no']}" + (f" Rev.{h['rev']}" if h["rev"] is not None else ""), "pjt_text": f"{h['pjt_no']} {h['pjt_name'] or ''}".strip(),
                "cust_name": h["cust_name"], "unit_text": f"{h['unit_no']} {h['unit_name'] or ''}".strip(),
                "issued_text": (f"{h['issued_at']:%Y-%m-%d} {h['issued_by_name'] or ''}".strip() if h["issued_at"] else None), "sec_grade": td["grade"],
                "draft_text": "초안(워터마크)" if td["draft"] else None}
        files = [{**f, "hash12": (f.get("file_hash") or "")[:12]} for f in td["files"]]
        return {"head": head, "sheets": {"secs": {"rows": td["secs"]}, "files": {"rows": files}, "check": {"rows": td["check"]["items"] if td["check"] else []}}}

    def action_print(self, ctx: ScreenContext, key, rows, params) -> dict:
        b = self._book(ctx, {}, key)
        rev = (key or {}).get("rev")
        td = toc_data(ctx.session, b, int(rev) if rev not in (None, "") else None)
        if grade_over(ctx.user, td["grade"], ctx.session):
            raise Forbidden("이 데이터북의 등급이 열람 상한을 넘어 출력할 수 없습니다.")
        if not print_allowed(ctx.user, td["grade"], ctx.session):
            raise Forbidden("대외비 이상 데이터북의 목차는 보기 전용입니다(출력 불가). 발행본 목차 PDF는 [발행 이력]의 첨부에서 화면으로 봅니다.")
        q = f"?rev={int(rev)}" if rev not in (None, "") else ""
        return {"message": "목차 출력을 엽니다.", "open_url": f"/api/v1/mes/db/books/{b.book_seq}/toc.pdf{q}"}
