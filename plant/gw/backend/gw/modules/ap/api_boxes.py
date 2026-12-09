"""03 화면용 API ① 현황·결재함·참조문서 후보·개인문서함 (03 9.3절. 03-01·03-02·03-09·03-10).

| 주소 (`/api/v1/gw/ap`) | 화면 | 서비스 |
|---|---|---|
| `GET home` | 03-01 | `ap_home` |
| `GET boxes/counts` | 03-02 왼쪽 메뉴 | `ap_box_counts` |
| `GET boxes/{box}?page=&size=&period=&q=&folder=&form=` | 03-02 | `ap_box_page` |
| `GET ref-candidates?box=&q=&form=&period=&page=&size=` | 03-09 | `ap_ref_candidates` |
| `GET folders` · `POST folders` · `PUT folders/{folder}` · `DELETE folders/{folder}` | 03-10 | `folder_list`·`folder_save`·`folder_delete` |
| `GET/POST/DELETE folders/{folder}/docs` | 03-10 | `folder_docs`·`folder_add_docs`·`folder_remove_docs` |

라우터는 얇다. 판정과 규칙은 서비스가 한다. 목록·후보의 제목은 통제기술이고 자격이 없으면 서비스가 `***`로 준다.
`period`는 `전체기간`·`1주`·`1개월`·`3개월` 또는 `YYYY-MM-DD~YYYY-MM-DD`(직접 입력). 날짜가 틀리면 422.
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Query, Request, Response

from plant_common.errors import Invalid, NotFound
from plant_common.web import Principal, SessionAuth

from . import services as ap
from .api_common import Api, no_store, whitelist
from .boxes import BOXES

FOLDER_KEYS = ("name", "show_progress_yn", "show_done_yn", "auto_form_seqs", "sort_order")


def _dates(fn):
    """`period`의 날짜가 틀리면 서비스 안에서 `ValueError`가 난다 → 422."""
    try:
        return fn()
    except ValueError:
        raise Invalid("기간의 날짜 형식이 올바르지 않습니다(YYYY-MM-DD~YYYY-MM-DD).") from None


def build_boxes_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(prefix="/api/v1/gw/ap", tags=["ap"])
    user_dep = sa.dependency()
    api = Api(database)

    @r.get("/home", summary="결재 진행 현황 (03-01)")
    def home(response: Response, user: Principal = Depends(user_dep)):
        no_store(response)
        return api.run(user, "03-01", lambda s: ap.ap_home(user.user_seq, session=s), summary="현황")

    @r.get("/boxes/counts", summary="왼쪽 메뉴 건수 (03-02, 60초마다)")
    def counts(response: Response, user: Principal = Depends(user_dep)):
        no_store(response)
        return api.run(user, "03-02", lambda s: ap.ap_box_counts(user.user_seq, session=s), summary="건수")

    @r.get("/boxes/{box}", summary="결재함 목록 (03-02)")
    def box(box: str, response: Response, page: int = Query(1, ge=1), size: int | None = Query(None, ge=1, le=200),
            period: str | None = Query(None), q: str | None = Query(None), folder: int | None = Query(None),
            form: int | None = Query(None), user: Principal = Depends(user_dep)):
        if box not in BOXES:
            raise NotFound("결재함을 찾을 수 없습니다.")
        no_store(response)
        return api.run(user, "03-02", lambda s: _dates(lambda: ap.ap_box_page(user.user_seq, box, page, size, period, q, folder, form, session=s)),
                       summary=f"{box} 목록", count=lambda r_: r_["total"])

    @r.get("/ref-candidates", summary="참조문서 고르기 후보 (03-09)")
    def ref_candidates(response: Response, box: str = Query("완료상신"), q: str | None = Query(None), form: int | None = Query(None),
                       period: str | None = Query(None), page: int = Query(1, ge=1), size: int | None = Query(None, ge=1, le=200),
                       user: Principal = Depends(user_dep)):
        no_store(response)
        return api.run(user, "03-09", lambda s: _dates(lambda: ap.ap_ref_candidates(user.user_seq, box, q, form, period, page, size, session=s)),
                       summary=f"{box} 후보", count=lambda r_: r_["total"])

    # ------------------------------------------------------------ 03-10 개인문서함
    @r.get("/folders", summary="내 개인문서함 묶음 (03-10)")
    def folders(response: Response, user: Principal = Depends(user_dep)):
        no_store(response)
        return {"folders": api.run(user, "03-10", lambda s: ap.folder_list(user.user_seq, session=s), summary="묶음 목록")}

    @r.post("/folders", summary="묶음 만들기 (03-10)")
    def folder_new(body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        data = whitelist(body, FOLDER_KEYS)
        apply_existing = bool(body.get("apply_existing"))
        return api.run(user, "03-10", lambda s: ap.folder_save(user.user_seq, data, apply_existing=apply_existing, session=s),
                       action="저장", rw=True, summary="묶음 만들기")

    @r.put("/folders/{folder}", summary="묶음 고치기 (03-10)")
    def folder_edit(folder: int, body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        data = {**whitelist(body, FOLDER_KEYS), "folder_seq": folder}
        apply_existing = bool(body.get("apply_existing"))
        return api.run(user, "03-10", lambda s: ap.folder_save(user.user_seq, data, apply_existing=apply_existing, session=s),
                       action="저장", rw=True, summary="묶음 고치기")

    @r.delete("/folders/{folder}", summary="묶음 지우기 (담긴 문서는 지워지지 않는다, 03-10)")
    def folder_del(folder: int, user: Principal = Depends(user_dep)):
        return api.run(user, "03-10", lambda s: ap.folder_delete(user.user_seq, folder, session=s), action="삭제", rw=True, summary="묶음 지우기")

    @r.get("/folders/{folder}/docs", summary="묶음에 담긴 문서 (03-10)")
    def folder_docs(folder: int, response: Response, user: Principal = Depends(user_dep)):
        no_store(response)
        return {"docs": api.run(user, "03-10", lambda s: ap.folder_docs(user.user_seq, folder, session=s), summary="담긴 문서")}

    @r.post("/folders/{folder}/docs", summary="[문서 담기] (03-10)")
    def folder_add(folder: int, body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        ids = [str(x) for x in (body.get("doc_ids") or [])]
        return api.run(user, "03-10", lambda s: ap.folder_add_docs(user.user_seq, folder, ids, session=s), action="저장", rw=True, summary="문서 담기")

    @r.delete("/folders/{folder}/docs", summary="[빼기] (03-10). 빼려는 문서는 `doc_id`를 되풀이해 쓴다")
    def folder_remove(folder: int, request: Request, doc_id: list[str] = Query(default=[]), user: Principal = Depends(user_dep)):
        return api.run(user, "03-10", lambda s: ap.folder_remove_docs(user.user_seq, folder, doc_id, session=s), action="저장", rw=True,
                       summary="문서 빼기")

    return r
