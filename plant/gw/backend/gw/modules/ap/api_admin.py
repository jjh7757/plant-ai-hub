"""03 화면용 API ④ 결재관리자 (03 9.3절. 03-11 결재진행조회, 03-12 결재선 변경).

| 주소 (`/api/v1/gw/ap/admin`) | 화면 | 서비스 |
|---|---|---|
| `GET progress?from=&to=&form=&status=&dept=&sub=&doc_id=&stuck=` | 03-11 | `ap_progress_search` |
| `GET docs/{doc_id}/lines` | 03-11 시트 둘째(고른 문서의 결재선. 9.3절에 주소가 없어 더했다) | `ap_progress_lines` |
| `POST docs/{doc_id}/line-change` `{line_no, new_emp_no, reason}` | 03-12 | `ap_line_change` (`If-Match`) |

- 화면 권한은 결재관리자(`APPRADMIN`, 8.1절). 시스템관리자는 화면 권한이 없어 403, 보안감사는 읽기가 있으나 서비스가 처리 안에서 결재관리자만 통과시킨다(5.11절 규칙 ⑤).
- 본문·첨부·의견·댓글을 내지 않고 문서 보기로 가는 길도 없다. 시스템관리자 권한이 겹친 사람에게는 제목 열이 없다(`show_title` 거짓).
- 같은 처리를 공용 화면 틀의 03-11 화면(`screens/p03_11_progress.py`, `/api/v1/gw/ap/03-11/…`)도 잇는다.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Body, Depends, Query, Request, Response

from plant_common.errors import Invalid
from plant_common.web import Principal, SessionAuth

from . import services as ap
from .api_common import Api, client_ip, etag, need_if_match, no_store


def parse_date(v: str | None, label: str) -> date | None:
    if not v:
        return None
    try:
        return date.fromisoformat(v)
    except ValueError:
        raise Invalid(f"{label}은(는) YYYY-MM-DD 형식으로 입력하십시오.") from None


def build_admin_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(prefix="/api/v1/gw/ap/admin", tags=["ap"])
    user_dep = sa.dependency()
    api = Api(database)

    @r.get("/progress", summary="결재진행조회 (03-11). 본문·의견 없음")
    def progress(response: Response, from_: str | None = Query(None, alias="from"), to: str | None = Query(None),
                 form: int | None = Query(None), status: str | None = Query("진행"), dept: str | None = Query(None),
                 sub: bool = Query(False), doc_id: str | None = Query(None), stuck: bool = Query(False),
                 user: Principal = Depends(user_dep)):
        no_store(response)
        lo, hi = parse_date(from_, "상신 기간 시작"), parse_date(to, "상신 기간 끝")

        def work(s):
            return ap.ap_progress_search(user.user_seq, lo, hi, form_seq=form, status=status, dept_cd=dept, include_sub=sub, doc_id=doc_id,
                                         stuck_only=stuck, session=s)

        return api.run(user, "03-11", work, summary="결재진행조회", count=lambda x: len(x["rows"]))

    @r.get("/docs/{doc_id}/lines", summary="고른 문서의 결재선 (03-11). 열람 이력에 `결재진행조회`로 남는다")
    def lines(doc_id: str, request: Request, response: Response, user: Principal = Depends(user_dep)):
        no_store(response)
        return api.run(user, "03-11", lambda s: ap.ap_progress_lines(doc_id, user.user_seq, client_ip=client_ip(request), session=s),
                       summary="결재선 조회")

    @r.post("/docs/{doc_id}/line-change", summary="결재선 사람 바꾸기 (03-12). `If-Match` = 문서 row_ver")
    def line_change(doc_id: str, request: Request, response: Response, body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        ver = need_if_match(request)
        b = body if isinstance(body, dict) else {}
        try:
            line_no = int(b.get("line_no"))
        except (TypeError, ValueError):
            raise Invalid("바꿀 칸을 고르십시오.") from None
        out = api.run(user, "03-12", lambda s: ap.ap_line_change(doc_id, user.user_seq, line_no, str(b.get("new_emp_no") or "").strip(),
                                                                  b.get("reason") or "", ver, session=s),
                      action="처리", rw=True, summary="결재선 변경")
        etag(response, out["row_ver"])
        return out

    return r
