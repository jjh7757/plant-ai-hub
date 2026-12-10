"""P01-04 문서 뷰어와 POP 첨부 보기 (01 5.38절, 7.10·7.11절, 9.4절).

| 주소 (`/api/v1/pop`) | 요청 | 응답 |
|---|---|---|
| `GET docs?item=&proc=&wc=&kind=&ctx=&routing=` | 품목·공정·워크센터(키 또는 코드), 문서종류, 맥락 | `{docs: [{rev_seq, doc_kind, doc_no, title, rev, effective_date, sec_grade, page_count, sheets?, view_result, reason?, watermark?}]}` |
| `GET docs/{rev_seq}/pages/{쪽}?kind=&sheet=&confirm_token=&ctx=` | `kind`(문서종류)는 필수: 표준류 개정과 도면 개정의 키가 다른 표다 | PNG, `Cache-Control: no-store`, `X-Page-Count`. 거부 403(열람 기록은 남는다) |
| `GET attach/{묶음}/{순번}/pages/{쪽}?ctx=` | `attach_get`의 POP 주소 | PNG, `no-store`. 화면 보기가 아니면 403 |

처리는 `md.doc_services.doc_viewer_list`·`doc_page_image`와 `sy.attach_services.attach_render`가 한다. 발췌본의 반장 확인 토큰은
`doc_services.EXTRACT_TOKEN_VERIFIER`(= `pop_services._extract_verifier`)가 검증한다. 원본 파일 주소는 POP로 나가지 않는다.
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Response

from plant_common.errors import Forbidden, Invalid, NotFound

from ...md import doc_services
from ...md.services import md_item, md_proc, md_wc
from .. import attach_guard as guard
from .. import attach_services as att
from ..models import SyAttachGroup
from ..pop_services import PopCtx, _extract_verifier, pop_api

router = APIRouter(prefix="/api/v1/pop", tags=["pop"])

NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def _key(v: str | None, finder, attr: str) -> int | None:
    """키(숫자) 또는 코드(품번·공정코드·워크센터코드)."""
    if v in (None, ""):
        return None
    v = str(v).strip()
    if v.isdigit():
        return int(v)
    row = finder(v)
    if row is None:
        raise Invalid(f"찾을 수 없는 값입니다: {v}")
    return getattr(row, attr)


def _png(data: bytes, pages: int) -> Response:
    return Response(content=data, media_type="image/png", headers={**NO_STORE, "X-Page-Count": str(pages)})


@router.get("/docs", summary="문서 뷰어 목록 (P01-04)")
@pop_api(program="P01-04")
def get_docs(ctx: PopCtx, item: str | None = None, proc: str | None = None, wc: str | None = None,
             kind: str | None = None, routing: int | None = None, ctx_ref: str | None = Query(None, alias="ctx")):
    docs = doc_services.doc_viewer_list(_key(item, md_item, "item_seq"), _key(proc, md_proc, "proc_seq"),
                                        _key(wc, md_wc, "wc_seq"), kind or None, ctx.worker_seq, routing_seq=routing,
                                        term_seq=ctx.term_seq, ctx=ctx_ref, session=ctx.session)
    if ctx.response is not None:
        ctx.response.headers.update(NO_STORE)
    return {"docs": docs}


@router.get("/docs/{rev_seq}/pages/{page}", summary="문서 쪽 이미지 (P01-04)")
@pop_api(program="P01-04")
def get_doc_page(rev_seq: int, page: int, ctx: PopCtx, kind: str | None = None, sheet: str | None = None,
                 confirm_token: str | None = None, ctx_ref: str | None = Query(None, alias="ctx")):
    if not kind:
        raise Invalid("문서종류(kind)를 넣으십시오.")
    if doc_services.EXTRACT_TOKEN_VERIFIER is None:  # 등록은 pop_services를 불러올 때. 누가 비웠으면 다시 건다
        doc_services.EXTRACT_TOKEN_VERIFIER = _extract_verifier
    try:
        p = doc_services.doc_page_image(kind, rev_seq, page, ctx.worker_seq, sheet=sheet, term_seq=ctx.term_seq,
                                        ctx=ctx_ref, confirm_token=confirm_token, session=ctx.session)
    except Forbidden:
        ctx.keep_writes()  # 거부도 열람 기록에 남긴다(7.10절)
        raise
    return _png(p.png, p.page_count)


@router.get("/attach/{group_seq}/{serl}/pages/{page}", summary="첨부 쪽 이미지 (POP 화면 보기)")
@pop_api(program="P01-04")
def get_attach_page(group_seq: int, serl: int, page: int, ctx: PopCtx,
                    ctx_ref: str | None = Query(None, alias="ctx")):
    g = ctx.session.get(SyAttachGroup, group_seq)
    if g is None:
        raise NotFound("없는 첨부 묶음입니다.")
    guard.assert_pop_scope(ctx.session, group_seq, g.src_table, ctx.worker_seq, ctx.plant_seq)  # 문서 공장·등급(S3)
    try:
        png, total = att.attach_render(group_seq, serl, page, ctx.worker_seq, att.CH_POP, ctx_ref, term_seq=ctx.term_seq,
                                       session=ctx.session)
    except Forbidden:
        ctx.keep_writes()
        raise
    return _png(png, total)
