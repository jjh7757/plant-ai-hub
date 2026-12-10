"""04의 화면용 주소 (그룹웨어 04 9.2절 "화면이 쓰는 주소", 백엔드-약속.md).

이번 묶음(04 앞 절반)은 04-03 연동 작성 화면 열기만 만든다. 관리 화면(04-01·04-02·04-04·04-05)의 주소는 뒤 묶음이다.

| 주소 | 하는 일 |
|---|---|
| `GET /approval/compose/erp/{작성 건 번호}` | 화면 껍데기(화면 앱의 `index.html`). 응답 머리 `Referrer-Policy: no-referrer`, `Cache-Control: no-store`, `Content-Security-Policy: frame-ancestors 'none'; script-src 'self'`(5.3절 규칙 ①). 토큰은 조각(`#`)이라 서버에 오지 않는다 |
| `POST /api/v1/gw/ex/compose/{작성 건 번호}/open` `{token}` | 판정(`compose.judge_open`). 01 `@screen`을 쓰지 않는다(로그인 전에도 불린다). 세션이 있으면 CSRF 헤더(`X-CSRF-Token`)가 맞아야 한다(없거나 틀리면 403, 판정하지 않는다) |

`open`의 응답: 성공 200 `{result: "성공", redirect, compose_url, doc_seq, created}`, 그 밖은 `{result, code, message}`(+ 로그인필요면 `login_url`, 사용됨이고 기안자 본인이면
`resume_url`·`compose_url`·`doc_seq`). 상태는 429·404·410·401·403. 모든 응답에 `Referrer-Policy`·`Cache-Control`·`Content-Security-Policy` 머리가 붙는다.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Body, Request
from fastapi.responses import FileResponse, JSONResponse

from plant_common import context as ctxmod
from plant_common.errors import AppError
from plant_common.security.tokens import same as csrf_same
from plant_common.web.session_auth import CSRF_HEADER, SessionAuth

from ...config import BACKEND_DIR
from ..sy.login import auth_current
from .compose import judge_open

SECURITY_HEADERS = {"Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
                    "Content-Security-Policy": "frame-ancestors 'none'; script-src 'self'"}
FRONTEND_INDEX = Path(BACKEND_DIR).parent / "frontend" / "dist" / "index.html"


def build_ex_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(tags=["ex"])

    @r.get("/approval/compose/erp/{draft_no}", include_in_schema=False)
    def compose_page(draft_no: str):
        if FRONTEND_INDEX.is_file():
            return FileResponse(FRONTEND_INDEX, headers=SECURITY_HEADERS)
        return JSONResponse({"code": "not_found", "message": "화면 앱이 빌드되지 않았습니다."}, status_code=404, headers=SECURITY_HEADERS)

    @r.post("/api/v1/gw/ex/compose/{draft_no}/open", summary="연동 작성 화면 열기 (04-03, 04 7.4절)")
    def compose_open(draft_no: str, request: Request, body: dict | None = Body(default=None)):
        token = body.get("token") if isinstance(body, dict) else None
        cookie = request.cookies.get(sa.cookie_name)
        sess = auth_current(request)
        if sess is not None and not csrf_same(request.headers.get(CSRF_HEADER), sa.csrf(cookie)):
            return JSONResponse({"code": "forbidden", "message": "요청을 확인할 수 없습니다(CSRF 토큰이 맞지 않습니다). 화면을 새로 고치십시오."},
                                status_code=403, headers=SECURITY_HEADERS)
        ip = request.client.host if request.client else None
        try:
            with ctxmod.use(user_seq=sess["user_seq"] if sess else None, client_ip=ip, actor_kind="user",
                            actor_label=(sess or {}).get("name") or "작성 화면 열기"), database.session() as s:
                status, payload = judge_open(s, draft_no, token, sess=sess, cookie=cookie, ip=ip, ua=request.headers.get("user-agent"))
        except AppError as e:  # 03이 문서를 만들지 못한 경우 등. 트랜잭션은 되돌려졌다
            return JSONResponse({"result": "오류", **e.body()}, status_code=e.status, headers=SECURITY_HEADERS)
        return JSONResponse(payload, status_code=status, headers=SECURITY_HEADERS)

    return r
