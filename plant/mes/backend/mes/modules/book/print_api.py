"""06-10 데이터북 목차 출력 PDF와 06-08의 파일 주소 (MES 06 5.10절, 7.14·7.16절, 9.2절 `/api/v1/mes/db/books/…`).

| 주소 | 요청 | 응답 |
|---|---|---|
| `GET /api/v1/mes/db/books/{book_seq}/toc.pdf?rev=` | 사람 계정 세션 | 목차 출력 PDF. `rev`가 있으면 그 발행 Rev(발행 때 고정한 목록), 없으면 마지막 발행 Rev, 발행 전·개정 중이면 "초안" |
| `GET /api/v1/mes/db/books/{book_seq}/items/{bitem_seq}/files/{serl}` | 〃 | 수록 항목의 파일(06-08 [보기]). 01 `attach_get` 판정대로 내려받기·화면 보기(PNG)·거부(403) |
| `GET /api/v1/mes/db/books/{book_seq}/issues/{rev}/files/{line_no}` | 〃 | 발행본의 파일(`db_issue_file`). 해시가 다르거나 삭제 표시면 헤더 `X-Book-Warning`을 싣는다 |
| `GET /api/v1/mes/db/books/{book_seq}/submits/{submit_seq}/export.zip?ticket=` | 〃(06-08 읽고쓰기) | 제출용 반출 zip. [반출](POST 처리 버튼)이 준 한 번만 쓰는 표가 있어야 하고 아무것도 더하지 않는다 |

**서버가 막는 것**(이 프로젝트의 보안 검토가 짚은 유형): ① 화면 권한(06-10 읽기·출력, 06-08 읽기) ② 데이터북의 공장이 읽기(반출은 쓰기) 공장 ③ 출력에 든 것 중 가장 높은 등급이
열람 상한 이하(01 `can_view_doc`) ④ **주소의 키로 찾은 수록 항목·발행 줄·제출 기록이 그 데이터북의 것인지 대조**(아니면 404, 다른 데이터북의 존재를 알리지 않는다) ⑤ 파일은 01 `attach_get`이 등급·경로를 다시 판정하고 열람 기록을 남긴다.
출력을 열면 01 프로그램 사용 기록 `출력`이 남는다. `mes/main.py`가 이 모듈의 `router`를 한 줄로 붙인다.
"""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from plant_common import context as ctxmod
from plant_common.errors import Forbidden, NotFound
from plant_common.web import Principal

from .common import can_read_plant, get_book, grade_over, item_of_book, print_allowed
from .models import DbBook, DbIssue, DbIssueFile

router = APIRouter(prefix="/api/v1/mes/db", tags=["db"])

PRINT_PROGRAM, ASSEMBLE_PROGRAM = "06-10", "06-08"


async def _user(request: Request) -> Principal:
    return await request.app.state.session_auth.dependency()(request)


def _book_for(s: Session, user: Principal, book_seq: int, program_id: str, *, need_print: bool = False) -> DbBook:
    """화면 권한과 공장(읽기)을 보고 데이터북을 준다. 없는 키와 못 보는 공장은 같은 말(404)로 답한다."""
    from ..sy.services import screen_auth

    auth = screen_auth(s, user, program_id)
    if not auth.can_read or (need_print and not auth.can_print):
        raise Forbidden(f"'{program_id}' 화면의 {'출력' if need_print else '읽기'} 권한이 없습니다.")
    b = s.get(DbBook, book_seq)
    if b is None:
        raise NotFound("데이터북이 없습니다.")
    if not can_read_plant(user, b.plant_seq, s):
        raise Forbidden("이 공장을 볼 수 있는 데이터 권한이 없습니다.")
    return b


def _pdf_response(pdf: bytes, name: str) -> Response:
    return Response(content=pdf, media_type="application/pdf", headers={"Cache-Control": "no-store", "Content-Disposition": f"inline; filename*=UTF-8''{quote(name)}"})


@router.get("/books/{book_seq}/toc.pdf", summary="데이터북 목차 출력 PDF (06-10)")
def print_toc(book_seq: int, request: Request, rev: int | None = Query(None), user: Principal = Depends(_user)):
    from ..sy.services import code_name, prog_use_log, program_by_id
    from .print_services import toc_data
    from . import render
    from .common import hist

    database = request.app.state.system.database
    with database.session() as s, ctxmod.use(user_seq=user.user_seq, actor_kind="user"):
        b = _book_for(s, user, book_seq, PRINT_PROGRAM, need_print=True)
        name = user.user_name or user.user_id
        td = toc_data(s, b, rev, printer=name)
        if grade_over(user, td["grade"], s):
            raise Forbidden("이 데이터북의 등급이 열람 상한을 넘어 출력할 수 없습니다.")  # 7.16절: 출력에 든 것 중 가장 높은 등급
        if not print_allowed(user, td["grade"], s):
            raise Forbidden("대외비 이상 데이터북의 목차는 보기 전용입니다(출력 불가). 발행본 목차 PDF는 [발행 이력]의 첨부에서 화면으로 봅니다.")  # 5.10절 규칙 ④
        pdf = render.render_toc(td)
        prog = program_by_id(s, PRINT_PROGRAM)
        if prog is not None:
            prog_use_log(s, program_seq=prog.program_seq, action="출력", user_seq=user.user_seq, worker_seq=user.emp_seq, row_count=len(td["files"]),
                         params_summary=f"book_seq={book_seq} rev={rev if rev is not None else '-'} 등급={code_name(td['grade'], session=s)}")
        s.flush()
        label = f"Rev{td['head']['rev']}" if td["head"]["rev"] is not None else "초안"
        return _pdf_response(pdf, f"데이터북-{b.book_no}-{label}.pdf")


def _send_file(s: Session, user: Principal, group_seq: int, serl: int, ctx: str, page: int | None, headers: dict | None = None) -> Response:
    from ..sy import attach_services as att

    hdr = {"Cache-Control": "no-store", **(headers or {})}
    if page is not None:
        png, total = att.attach_render(group_seq, serl, page, user, att.CH_ADMIN, ctx, session=s)
        return Response(content=png, media_type="image/png", headers={**hdr, "X-Page-Count": str(total), "Content-Disposition": "inline"})
    if att.attach_peek(group_seq, serl, user, att.CH_ADMIN, session=s) == "화면보기":
        png, total = att.attach_render(group_seq, serl, 1, user, att.CH_ADMIN, ctx, session=s)
        return Response(content=png, media_type="image/png", headers={**hdr, "X-Page-Count": str(total), "Content-Disposition": "inline"})
    info = att.attach_get(group_seq, serl, user, att.CH_ADMIN, ctx, session=s)
    if info["mode"] == "거부":
        s.commit()  # 거부 기록은 남긴다(예외는 롤백하므로 먼저 커밋)
        raise Forbidden(info["reason"] or "열람할 수 없는 파일입니다.")
    row, data = att.attach_read(group_seq, serl, session=s)
    return Response(content=data, media_type=row.content_type or "application/octet-stream",
                    headers={**hdr, "Content-Disposition": f"attachment; filename*=UTF-8''{quote(row.file_name)}"})


@router.get("/books/{book_seq}/items/{bitem_seq}/files/{serl}", summary="수록 항목의 파일 보기 (06-08 [보기])")
def item_file(book_seq: int, bitem_seq: int, serl: int, request: Request, page: int | None = Query(None, ge=1), user: Principal = Depends(_user)):
    from ..sy.attach_services import attach_list

    database = request.app.state.system.database
    with database.session() as s, ctxmod.use(user_seq=user.user_seq, actor_kind="user"):
        b = _book_for(s, user, book_seq, ASSEMBLE_PROGRAM)
        it = item_of_book(s, b.book_seq, bitem_seq)  # 이 데이터북의 항목인지 대조
        if serl not in {f["serl"] for f in attach_list(it.attach_group_seq, session=s)}:
            raise NotFound("파일이 없습니다.")
        return _send_file(s, user, it.attach_group_seq, serl, b.book_no, page)


@router.get("/books/{book_seq}/issues/{rev}/files/{line_no}", summary="발행본의 파일 보기 (db_issue_file)")
def issue_file(book_seq: int, rev: int, line_no: int, request: Request, page: int | None = Query(None, ge=1), user: Principal = Depends(_user)):
    from ..sy.models import SyAttachFile

    database = request.app.state.system.database
    with database.session() as s, ctxmod.use(user_seq=user.user_seq, actor_kind="user"):
        b = _book_for(s, user, book_seq, ASSEMBLE_PROGRAM)
        iss = s.query(DbIssue).filter(DbIssue.book_seq == b.book_seq, DbIssue.rev_no == rev).first()
        line = s.get(DbIssueFile, (iss.issue_seq, line_no)) if iss else None
        if line is None:
            raise NotFound("발행본 파일이 없습니다.")
        cur = s.get(SyAttachFile, (line.attach_group_seq, line.serl))
        if cur is None:
            raise NotFound("원본 파일이 없습니다.")
        warn = None
        if cur.is_deleted:  # 01은 삭제 표시된 파일을 내주지 않는다(저장소에는 보존 기한까지 남는다, 01 7.11절) → 경고만 보이고 열리지 않는다
            raise NotFound("원본에 삭제 표시가 있어 열 수 없습니다. 발행 때 고정한 파일은 보존 기한까지 저장소에 남아 있습니다(경고: 발행 뒤 원본 변경).")
        if cur.file_hash != line.file_hash:
            warn = "발행 때와 해시가 다릅니다(원본이 바뀜)."
        return _send_file(s, user, line.attach_group_seq, line.serl, f"{b.book_no} Rev.{rev}", page, {"X-Book-Warning": quote(warn)} if warn else None)


@router.get("/books/{book_seq}/submits/{submit_seq}/export.zip", summary="제출용 반출 내려받기 (06-08 [반출]이 준 표로만)")
def export_zip(book_seq: int, submit_seq: int, request: Request, ticket: str | None = Query(None), user: Principal = Depends(_user)):
    """상태를 바꾸지 않는 GET: 반출 기록·워터마크 사본 만들기는 06-08 [반출](POST `actions/export`, CSRF 검사)이 하고, 여기는 그 사용자에게 묶인 한 번만 쓰는 표로 zip을 내준다."""
    from ..sy.services import screen_auth
    from .issue_services import export_take

    database = request.app.state.system.database
    with database.session() as s, ctxmod.use(user_seq=user.user_seq, actor_kind="user"):
        auth = screen_auth(s, user, ASSEMBLE_PROGRAM)
        if not auth.can_rw:
            raise Forbidden("'06-08' 화면의 읽고쓰기 권한이 없습니다.")
        b = get_book(s, book_seq)
        if not can_read_plant(user, b.plant_seq, s):
            raise Forbidden("이 공장을 볼 수 있는 데이터 권한이 없습니다.")
        data, name = export_take(b, submit_seq, ticket, user, session=s)
        return Response(content=data, media_type="application/zip",
                        headers={"Cache-Control": "no-store", "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})
