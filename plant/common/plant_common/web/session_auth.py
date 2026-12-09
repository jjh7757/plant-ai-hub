"""서버 쪽 세션 + `HttpOnly` 쿠키 + CSRF 헤더.

- 쿠키(`SameSite=Lax`, `HttpOnly`)에는 무작위 세션 토큰만 있다. DB에는 그 SHA-256만 있다.
- 로그인 응답과 `GET /auth/me`가 `csrf_token`을 준다. 화면 틀은 GET이 아닌 모든 요청에
  `X-CSRF-Token` 헤더로 싣는다. 다르면 403.
- 시스템은 `loader(session, raw_token) -> Principal | None`만 만든다(만료·상태 검사, 마지막 접근 갱신).
"""

from __future__ import annotations

from collections.abc import Callable

from fastapi import Request, Response
from sqlalchemy.orm import Session

from .. import context as ctxmod
from ..errors import Forbidden, Unauthenticated
from ..security.tokens import csrf_for, same
from .principal import Principal

CSRF_HEADER = "X-CSRF-Token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


class SessionAuth:
    def __init__(
        self,
        *,
        database,
        cookie_name: str,
        secret: str,
        loader: Callable[[Session, str], Principal | None],
        secure_cookie: bool = False,
    ):
        self.database = database
        self.cookie_name = cookie_name
        self.secret = secret
        self.loader = loader
        self.secure_cookie = secure_cookie

    # ---- 쿠키 ----
    def set_cookie(self, response: Response, raw_token: str) -> None:
        response.set_cookie(
            self.cookie_name, raw_token, httponly=True, samesite="lax", secure=self.secure_cookie, path="/"
        )

    def clear_cookie(self, response: Response) -> None:
        response.delete_cookie(self.cookie_name, path="/")

    def csrf(self, raw_token: str) -> str:
        return csrf_for(self.secret, raw_token)

    # ---- 의존성 ----
    def principal(self, request: Request, *, allow_password_change: bool = False) -> Principal:
        raw = request.cookies.get(self.cookie_name)
        if not raw:
            raise Unauthenticated("로그인이 필요합니다.")
        with self.database.session() as s:
            p = self.loader(s, raw)
        if p is None:
            raise Unauthenticated("로그인 세션이 끝났습니다. 다시 로그인하십시오.")
        p.csrf_token = self.csrf(raw)
        if request.method not in SAFE_METHODS:
            if not same(request.headers.get(CSRF_HEADER), p.csrf_token):
                raise Forbidden("요청을 확인할 수 없습니다(CSRF 토큰이 맞지 않습니다). 화면을 새로 고치십시오.")
        if p.must_change_password and not allow_password_change:
            raise Forbidden("비밀번호를 변경해야 다른 화면을 쓸 수 있습니다.", code="password_change_required")
        request.state.principal = p
        return p

    def dependency(self, *, allow_password_change: bool = False):
        # async로 둔다: 동기 의존성은 스레드풀의 문맥 사본에서 돌아 실행 문맥이 엔드포인트로 넘어가지 않는다.
        async def dep(request: Request) -> Principal:
            p = self.principal(request, allow_password_change=allow_password_change)
            ctxmod.set_current(
                ctxmod.RunContext(
                    user_seq=p.user_seq,
                    company_seq=p.company_seq,
                    client_ip=request.client.host if request.client else None,
                    actor_kind="user",
                    actor_label=p.user_name or p.user_id,
                )
            )
            return p

        return dep
