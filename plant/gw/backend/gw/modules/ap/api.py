"""03 결재문서와결재함의 화면용 API (그룹웨어 03 9.3절 "화면용 API", 백엔드-약속.md 5절).

주소는 모두 `/api/v1/gw/ap/…`다. 묶음마다 파일이 하나다.

| 파일 | 주소 | 화면 |
|---|---|---|
| `api_boxes.py` | `home`, `boxes/…`, `ref-candidates`, `folders/…` | 03-01·03-02·03-09·03-10 |
| `api_drafts.py` | `forms/…`, `drafts/…` | 03-03·03-05 |
| `api_docs.py` | `docs/{결재 문서 ID}/…` (+ 문서 화면 껍데기 `/approval/docs/{id}`) | 03-04·03-05·03-06·03-07·03-08 |
| `api_admin.py` | `admin/…` | 03-11·03-12 |

공통 규칙(`api_common.py`): 세션 + CSRF(GET이 아닌 요청), 화면 권한, 프로그램 사용 기록, 요청 하나 = 트랜잭션 하나(거부 열람·거부 인쇄 기록만 커밋한 뒤 오류),
처리 요청의 `If-Match` = `row_ver`, 기안자·처리자는 세션의 사원, 문서·첨부·인쇄 응답 `Cache-Control: no-store`.
"""

from __future__ import annotations

from fastapi import APIRouter

from plant_common.web import SessionAuth

from .api_admin import build_admin_router
from .api_boxes import build_boxes_router
from .api_docs import build_docs_router
from .api_drafts import build_drafts_router


def build_ap_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter()
    for build in (build_boxes_router, build_drafts_router, build_docs_router, build_admin_router):
        r.include_router(build(database, sa))
    return r
