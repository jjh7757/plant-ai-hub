"""03 화면용 API ③ 문서 (03 9.3절. 03-04 문서 보기, 03-05 처리, 03-06 열람이력, 03-07 문서연동맵, 03-08 인쇄).

| 주소 (`/api/v1/gw/ap/docs/{doc_id}`) | 화면 | 서비스 |
|---|---|---|
| `GET ?from=` | 03-04 | `doc_open` — 열람 판정·열람 이력·수신 확인. 거부는 **커밋한 뒤** 404 |
| `GET files/{serl}?page=&group=` | 03-04 | `ap_attach_get` → `attach_response` (문서 주소로만 나간다) |
| `POST actions` `{action, comment, opinion}` | 03-05 | `ap_act` (`If-Match`) |
| `POST recall` `{reason}` | 03-05 | `ap_recall` (`If-Match`) |
| `POST copy` | 03-04 | `draft_copy` → 새 임시저장 `{doc_seq, row_ver}` |
| `GET/POST comments` · `DELETE comments[/{cmt_seq}]` | 03-04 | `ap_comment_*` |
| `GET view-log` | 03-06 | `ap_view_history` |
| `GET map?depth=` | 03-07 | `ap_doc_map` |
| `POST print` | 03-08 | `ap_print` → PDF |

- **없는 문서와 볼 수 없는 문서는 같은 404**(`DENY_MESSAGE`, 8.4절). 처리·복사·인쇄·댓글처럼 문서를 건드리는 주소는 서비스를 부르기 전에 같은 열람 판정(`require_view`)을 거친다
  (서비스가 문서 없음과 권한 없음을 다른 문장으로 답해 문서 ID가 있는지 알려 주는 길을 막는다).
- 응답 머리 `Cache-Control: no-store`(문서·첨부·인쇄), 문서 응답에는 `ETag: "row_ver"`.
- 처리 요청의 처리자는 세션의 사원이다. 본문에 사번을 받는 칸이 없다.
- 인쇄 응답은 `application/pdf`(`Content-Disposition: inline` — 내려받기 이름을 주지 않는다), 머리 `X-Print-Pages`·`X-Print-Watermark`·`X-Print-Seal-No`.
  거부(통제기술·직인 거절)는 기록을 남기고 403 `{code: forbidden, message}`다.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Body, Depends, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse

from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.web import Principal, SessionAuth

from gw.core import attach_response

from . import services as ap
from .api_common import NO_STORE, Api, client_ip, commit_then_raise, etag, need_if_match, no_store, session_hash
from .models import ApDoc
from .printing import ap_print, print_info
from .view import DENY_MESSAGE, require_view

ACTION_NAMES = ("승인", "전결", "반려", "보류", "협조", "협조 확인")
PAGE_HEADERS = {**NO_STORE, "Referrer-Policy": "no-referrer", "Content-Security-Policy": "frame-ancestors 'none'; script-src 'self'"}


def _must_view(s, doc_id: str, user: Principal):
    """문서를 건드리는 처리 앞의 열람 판정. 못 보면 없는 문서와 같은 404."""
    return require_view(s, doc_id, user.user_seq)


def build_docs_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(tags=["ap"])
    user_dep = sa.dependency()
    api = Api(database)
    base = "/api/v1/gw/ap/docs/{doc_id}"

    @r.get("/approval/docs/{doc_id}", include_in_schema=False)
    def doc_page(doc_id: str):
        """문서 화면 껍데기(5.4절 ⑤): 인라인 스크립트를 막는 콘텐츠 보안 정책과 `no-store`. 문서 내용은 이 주소가 아니라 위 JSON 주소가 준다."""
        from gw import main as gw_main  # 화면 앱 폴더는 main이 정한 한 곳을 본다(만들 때가 아니라 요청 때 읽는다)

        index = Path(gw_main.FRONTEND_DIST) / "index.html"
        if index.is_file():
            return FileResponse(index, headers=PAGE_HEADERS)
        return JSONResponse({"code": "not_found", "message": "화면 앱이 빌드되지 않았습니다."}, status_code=404, headers=PAGE_HEADERS)

    @r.get(base, summary="문서 보기 (03-04). 열람 판정과 열람 이력")
    def doc_view(doc_id: str, request: Request, response: Response, from_: str | None = Query(None, alias="from"),
                 user: Principal = Depends(user_dep)):
        no_store(response)

        def work(s):
            res = ap.doc_open(doc_id, user.user_seq, from_, client_ip(request), session=s)
            if not res["ok"]:  # 거부도 기록이다: 커밋한 뒤 404
                api.log(s, user, "03-04", "조회", 0, "문서 열기 거부")
                commit_then_raise(s, NotFound(DENY_MESSAGE))
            doc = s.get(ApDoc, res["doc_seq"])
            res["print"] = print_info(s, doc, user.user_seq, {"ok": True, "can_print": res["tools"]["print"]})
            return res

        out = api.run(user, "03-04", work, summary="문서 열기")
        etag(response, out["row_ver"])
        return out

    @r.get(base + "/files/{serl}", summary="첨부 내려받기·화면 보기 (03-04). 문서 주소로만")
    def doc_file(doc_id: str, serl: int, request: Request, page: int | None = Query(None, ge=1), group: int | None = Query(None),
                 user: Principal = Depends(user_dep)):
        def work(s):
            got = ap.ap_attach_get(doc_id, serl, user.user_seq, group_seq=group, page=page, client_ip=client_ip(request), session=s)
            if got["mode"] == "거부":  # 01이 남긴 거부 열람 기록을 지키려고 커밋한 뒤 403
                api.log(s, user, "03-04", "조회", 0, "첨부 거부")
                commit_then_raise(s, Forbidden(got.get("reason") or "열 수 없는 파일입니다."))
            return attach_response(got)

        return api.run(user, "03-04", work, summary="첨부")

    @r.post(base + "/actions", summary="승인·전결·반려·보류·협조 확인 (03-05). `If-Match` = 문서 row_ver")
    def doc_action(doc_id: str, request: Request, body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        action = (body or {}).get("action")
        if action not in ACTION_NAMES:
            raise Invalid("처리 이름이 올바르지 않습니다(승인·전결·반려·보류·협조).")
        ver = need_if_match(request)

        def work(s):
            _must_view(s, doc_id, user)
            return ap.ap_act(doc_id, action, user.user_seq, body.get("comment"), body.get("opinion"), ver,
                             client_ip=client_ip(request), session_hash=session_hash(user), session=s)

        return api.run(user, "03-05", work, action="처리", rw=True, summary=f"{action}")

    @r.post(base + "/recall", summary="회수 (03-05, 기안자). `If-Match` = 문서 row_ver")
    def doc_recall(doc_id: str, request: Request, body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        ver = need_if_match(request)

        def work(s):
            _must_view(s, doc_id, user)
            return ap.ap_act(doc_id, "회수", user.user_seq, (body or {}).get("reason"), None, ver, client_ip=client_ip(request),
                             session_hash=session_hash(user), session=s)

        return api.run(user, "03-05", work, action="처리", rw=True, summary="회수")

    @r.post(base + "/copy", summary="복사하여 작성 (03-04). 새 임시저장 문서를 만든다")
    def doc_copy(doc_id: str, user: Principal = Depends(user_dep)):
        def work(s):
            _must_view(s, doc_id, user)
            return ap.draft_copy(doc_id, user.user_seq, session=s)

        return api.run(user, "03-04", work, action="저장", rw=True, summary="복사하여 작성")

    # ------------------------------------------------------------ 댓글
    @r.get(base + "/comments", summary="결재 댓글 목록 (03-04)")
    def comments(doc_id: str, response: Response, user: Principal = Depends(user_dep)):
        no_store(response)
        return {"comments": api.run(user, "03-04", lambda s: ap.ap_comment_list(doc_id, user.user_seq, session=s), summary="댓글")}

    @r.post(base + "/comments", summary="댓글 쓰기 (03-04). JSON `{body}` 또는 multipart(`body`, `files`)")
    async def comment_add(doc_id: str, request: Request, user: Principal = Depends(user_dep)):
        files: list[dict] = []
        if (request.headers.get("content-type") or "").startswith("application/json"):
            try:
                raw = await request.json()
            except ValueError:
                raw = {}
            text = raw.get("body") if isinstance(raw, dict) else None
        else:
            form = await request.form()
            text = form.get("body")
            for f in form.getlist("files"):
                if hasattr(f, "read"):
                    files.append({"file_name": f.filename or "", "data": await f.read(), "content_type": f.content_type})
        return api.run(user, "03-04", lambda s: ap.ap_comment_add(doc_id, user.user_seq, text or "", files or None, session=s), action="저장",
                       rw=True, summary="댓글")

    def _comment_del(doc_id: str, cmt_seq: int, user: Principal):
        return api.run(user, "03-04", lambda s: ap.ap_comment_delete(doc_id, cmt_seq, user.user_seq, session=s), action="삭제", rw=True,
                       summary="댓글 삭제")

    @r.delete(base + "/comments", summary="내 댓글 지우기 (03-04). `?cmt_seq=`")
    def comment_del_q(doc_id: str, cmt_seq: int = Query(...), user: Principal = Depends(user_dep)):
        return _comment_del(doc_id, cmt_seq, user)

    @r.delete(base + "/comments/{cmt_seq}", summary="내 댓글 지우기 (03-04)")
    def comment_del(doc_id: str, cmt_seq: int, user: Principal = Depends(user_dep)):
        return _comment_del(doc_id, cmt_seq, user)

    # ------------------------------------------------------------ 열람이력·연동맵
    @r.get(base + "/view-log", summary="열람이력 창 (03-06)")
    def view_log(doc_id: str, response: Response, user: Principal = Depends(user_dep)):
        no_store(response)
        return api.run(user, "03-06", lambda s: ap.ap_view_history(doc_id, user.user_seq, session=s), summary="열람이력")

    @r.get(base + "/map", summary="문서연동맵 창 (03-07)")
    def doc_map(doc_id: str, response: Response, depth: int | None = Query(None, ge=1, le=5), user: Principal = Depends(user_dep)):
        no_store(response)
        return api.run(user, "03-07", lambda s: ap.ap_doc_map(doc_id, user.user_seq, depth, session=s), summary="연동맵")

    # ------------------------------------------------------------ 인쇄
    @r.post(base + "/print", summary="인쇄 (03-08). 서버가 만든 PDF를 화면 보기로만 준다")
    def doc_print(doc_id: str, request: Request, body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        b = body if isinstance(body, dict) else {}

        def work(s):
            res = ap_print(doc_id, user.user_seq, opinions=bool(b.get("opinions", True)), comments=bool(b.get("comments", False)),
                           attachments=bool(b.get("attachments", False)), seal=bool(b.get("seal", False)),
                           seal_reason=(b.get("seal_reason") or None), client_ip=client_ip(request), session=s)
            if not res["ok"]:  # 거부 인쇄 기록(과 02의 직인 거부 기록)을 남기고 403
                api.log(s, user, "03-08", "출력", 0, "인쇄 거부")
                commit_then_raise(s, Forbidden(res["reason"]))
            return res

        res = api.run(user, "03-08", work, action="출력", rw=False, summary="인쇄", count=lambda x: 1)
        headers = {**NO_STORE, "Content-Disposition": "inline", "X-Content-Type-Options": "nosniff", "X-Print-Pages": str(res["pages"]),
                   "X-Print-Watermark": "1" if res["watermark_yn"] else "0"}
        if res["seal_use_no"]:
            headers["X-Print-Seal-No"] = res["seal_use_no"]
        return Response(content=res["pdf"], media_type="application/pdf", headers=headers)

    return r
