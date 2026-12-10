"""03 화면용 API ② 작성 (03 9.3절. 03-03 새 결재 작성, 03-05 상신 창).

| 주소 (`/api/v1/gw/ap`) | 서비스 |
|---|---|
| `GET forms` | `form_list_for_draft`·`form_quick_list` (+ 이 화면이 양식을 고르려면 필요해 더한 주소) |
| `GET forms/{form}` | `form_get`·`form_title_default` (본문 틀을 그리려면 필요해 더한 주소) |
| `GET forms/{form}/suggest?pjt_no=&pjt_pm_emp_no=&sec_grade=&amount=` | `line_suggest` — 기안자는 세션의 사원 |
| `POST drafts` | `draft_save` (새 임시저장) |
| `GET/PUT/DELETE drafts/{doc_seq}` | `draft_get`·`draft_save`(`If-Match` 필수)·`draft_delete` — 기안자 본인만 |
| `POST drafts/{doc_seq}/submit` | `ap_submit` (`If-Match`) |
| `POST drafts/{doc_seq}/files` (multipart `files`) | `draft_file_put` |
| `DELETE drafts/{doc_seq}/files/{serl}` | `draft_file_delete` (9.3절에 지우기 주소가 없어 5.3절 "기안자가 더한 파일은 지울 수 있다"대로 더했다) |

- 요청 본문에서 받는 키는 허용 목록뿐이다(`form_seq title body sec_grade data_origin pjt_no pjt_pm_emp_no lines refs`). 기안자·첨부 묶음 번호는 받지 않는다.
  첨부 묶음은 `files` 주소로만 붙는다(남의 묶음 번호를 문서에 붙이는 길을 막는다, 8.4절).
- 임시저장 문서의 키는 내부 키 `doc_seq`다(4.8절). 남의 임시저장과 없는 문서는 같은 404.
- 문서 판 `row_ver`: 응답 본문과 `ETag`로 오고, 고치기·상신은 `If-Match`로 보낸다. 다르면 409.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, File, Query, Request, Response, UploadFile

from plant_common.errors import Invalid, NotFound
from plant_common.web import Principal, SessionAuth

from gw.core import emp_get, emp_of_user
from gw.modules.al.services import line_suggest
from gw.modules.fm.services import form_get, form_list_for_draft, form_quick_list, form_title_default

from . import services as ap
from .api_common import Api, etag, need_if_match, no_store, whitelist
from .draft_files import draft_file_delete, draft_file_put, draft_guard
from .util import comment_defaults, today

DRAFT_KEYS = ("form_seq", "title", "body", "sec_grade", "data_origin", "pjt_no", "pjt_pm_emp_no", "lines", "refs")
FORM_FIELDS = ("form_seq", "form_cd", "form_name", "doc_type", "phase", "default_grade", "default_grade_name", "title_editable",
               "edit_scope", "amount_src", "allow_copy", "guide_text", "tpl")


def _drafter(s, user_seq: int) -> dict:
    emp = emp_of_user(user_seq, session=s)
    e = emp_get(emp, session=s) if emp else None
    if e is None:
        raise Invalid("기안할 수 있는 사원이 아닙니다.")
    return e


def build_drafts_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(prefix="/api/v1/gw/ap", tags=["ap"])
    user_dep = sa.dependency()
    api = Api(database)

    # ------------------------------------------------------------ 양식
    @r.get("/forms", summary="새 결재 작성의 양식 목록 (03-03)")
    def forms(response: Response, user: Principal = Depends(user_dep)):
        no_store(response)
        return api.run(user, "03-03", lambda s: {"forms": form_list_for_draft(user.user_seq, session=s),
                                                 "quick": form_quick_list(user.user_seq, session=s),
                                                 "comment_defaults": comment_defaults(s)}, summary="양식 목록")

    @r.get("/forms/{form}", summary="양식 한 건: 본문 틀·기본 등급·처음 제목 (03-03)")
    def form_one(form: int, response: Response, user: Principal = Depends(user_dep)):
        no_store(response)

        def work(s):
            if form not in {f["form_seq"] for f in form_list_for_draft(user.user_seq, session=s)}:
                raise NotFound("쓸 수 없는 양식입니다.")
            f = form_get(form, session=s)
            e = _drafter(s, user.user_seq)
            out = {k: f[k] for k in FORM_FIELDS if k in f}
            out["title_default"] = form_title_default(form, {"dept_name": e["dept_name"], "d": today()}, session=s)
            return out

        return api.run(user, "03-03", work, summary="양식 열기")

    @r.get("/forms/{form}/suggest", summary="추천 결재선 (03-03). 기안자는 세션의 사원")
    def suggest(form: int, response: Response, pjt_no: str | None = Query(None), pjt_pm_emp_no: str | None = Query(None),
                sec_grade: str | None = Query(None), amount: str | None = Query(None), user: Principal = Depends(user_dep)):
        no_store(response)

        def work(s):
            if form not in {f["form_seq"] for f in form_list_for_draft(user.user_seq, session=s)}:
                raise NotFound("쓸 수 없는 양식입니다.")
            e = _drafter(s, user.user_seq)
            try:
                return line_suggest(form, e["emp_no"], None, amount or None, pjt_no or None,
                                    {"pjt_pm_emp_no": pjt_pm_emp_no or None, "sec_grade": sec_grade or None}, today(), session=s)
            except ArithmeticError:
                raise Invalid("결재 금액이 올바르지 않습니다.") from None

        return api.run(user, "03-03", work, summary="결재선 추천")

    # ------------------------------------------------------------ 임시저장
    @r.post("/drafts", summary="새 임시저장 (03-03)")
    def draft_new(response: Response, body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        data = whitelist(body, DRAFT_KEYS)
        out = api.run(user, "03-03", lambda s: ap.draft_save(user.user_seq, data, None, None, session=s), action="저장", rw=True,
                      summary="임시저장")
        etag(response, out["row_ver"])
        return out

    @r.get("/drafts/{doc_seq}", summary="임시저장 문서 이어 쓰기 (03-03). 기안자 본인만")
    def draft_one(doc_seq: int, response: Response, user: Principal = Depends(user_dep)):
        no_store(response)
        out = api.run(user, "03-03", lambda s: ap.draft_get(doc_seq, user.user_seq, session=s), summary="이어 쓰기")
        etag(response, out["row_ver"])
        return out

    @r.put("/drafts/{doc_seq}", summary="임시저장 문서 저장 (03-03). `If-Match` = 받은 row_ver")
    def draft_put(doc_seq: int, request: Request, response: Response, body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        data = whitelist(body, DRAFT_KEYS)
        ver = need_if_match(request)
        out = api.run(user, "03-03", lambda s: (draft_guard(doc_seq, user.user_seq, session=s),
                                                                         ap.draft_save(user.user_seq, data, doc_seq, ver, session=s))[1], action="저장", rw=True,
                      summary="임시저장")
        etag(response, out["row_ver"])
        return out

    @r.delete("/drafts/{doc_seq}", summary="임시저장 문서 지우기 (03-03)")
    def draft_del(doc_seq: int, user: Principal = Depends(user_dep)):
        def work(s):
            draft_guard(doc_seq, user.user_seq, session=s)
            ap.draft_delete(doc_seq, user.user_seq, session=s)
            return {"deleted": True, "doc_seq": doc_seq}

        return api.run(user, "03-03", work, action="삭제", rw=True, summary="임시저장 삭제")

    @r.post("/drafts/{doc_seq}/submit", summary="상신 (03-05 결재상신 창). `If-Match` = 받은 row_ver")
    def draft_submit(doc_seq: int, request: Request, body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        ver = need_if_match(request)
        comment = body.get("comment") if isinstance(body, dict) else None
        return api.run(user, "03-05", lambda s: (draft_guard(doc_seq, user.user_seq, session=s),
                                                                  ap.ap_submit(doc_seq, user.user_seq, comment, ver, session=s))[1], action="처리", rw=True,
                       summary="상신")

    # ------------------------------------------------------------ 첨부
    @r.post("/drafts/{doc_seq}/files", summary="첨부 올리기 (03-03). multipart 필드 `files`")
    async def draft_files(doc_seq: int, files: list[UploadFile] = File(...), user: Principal = Depends(user_dep)):
        items: list[dict[str, Any]] = []
        for f in files:  # 크기는 01 `attach_put`이 `att.max_file_mb`로 검사한다
            items.append({"file_name": f.filename or "", "data": await f.read(), "content_type": f.content_type})
        return api.run(user, "03-03", lambda s: draft_file_put(doc_seq, user.user_seq, items, session=s), action="저장", rw=True,
                       summary=f"첨부 {len(items)}건")

    @r.delete("/drafts/{doc_seq}/files/{serl}", summary="첨부 지우기 (03-03). 기안자가 더한 파일만")
    def draft_file_del(doc_seq: int, serl: int, user: Principal = Depends(user_dep)):
        return api.run(user, "03-03", lambda s: draft_file_delete(doc_seq, user.user_seq, serl, session=s), action="삭제", rw=True,
                       summary="첨부 삭제")

    return r
