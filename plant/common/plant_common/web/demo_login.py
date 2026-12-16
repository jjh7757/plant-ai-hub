"""시연 서버의 바로 로그인: 첫 화면(plant/showcase/caddy/site)의 단추를 누르면 정해 둔 시연 계정으로 세션을 연다.

- **기본은 꺼짐.** 환경 변수(`ERP_DEMO_LOGIN` 등)에 사번을 쉼표로 적은 서버에만 `POST {로그인 주소}/demo`가 생긴다. 비어 있으면 404다.
- 적힌 사번만 된다. 사번은 숫자만 받으므로 `admin`·`hubadmin` 같은 관리자 계정은 적을 수 없다(적으면 앱이 뜨지 않는다).
- 비밀번호와 로그인 2단계 인증만 건너뛴다. 잠긴 계정·중지된 계정은 열지 않고, 승인할 때 묻는 인증번호는 그대로다.
- 비밀번호가 공개된 시연 서버 전용이다. 실제 자료가 있는 서버에서는 켜지 않는다.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable
from html import escape

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

log = logging.getLogger("plant.demo_login")

# (사번, 요청, 쿠키를 실을 응답) → 열었으면 None, 못 열었으면 화면에 보일 사유
DemoOpen = Callable[[str, Request, Response], str | None]

NOT_USABLE = "지금은 쓸 수 없는 계정입니다."
LOCKED = "계정이 잠겨 있습니다."


def demo_accounts(env_name: str) -> frozenset[str]:
    ids = [x.strip() for x in (os.environ.get(env_name) or "").split(",") if x.strip()]
    bad = [x for x in ids if not re.fullmatch(r"[0-9]{1,20}", x)]
    if bad:
        raise ValueError(f"{env_name}에는 사번(숫자)만 적을 수 있습니다: {', '.join(bad)}")
    return frozenset(ids)


def safe_path(raw: str) -> str:
    """로그인 뒤 열 주소. 이 시스템 안의 경로만 받고, 아니면 첫 화면."""
    if not raw.startswith("/") or raw.startswith("//") or "\\" in raw or re.search(r"[\x00-\x20\x7f]", raw):
        return "/"
    return raw


def _page(title: str, body: str, status: int) -> HTMLResponse:
    return HTMLResponse(
        "<!DOCTYPE html><html lang=ko><meta charset=utf-8><meta name=viewport content='width=device-width'>"
        f"<title>{title}</title>"
        "<body style=\"margin:20vh auto;max-width:420px;padding:0 20px;font:15px/1.6 Pretendard,'Malgun Gothic',sans-serif;color:#212121\">"
        f"<h1 style='font-size:20px'>{title}</h1>{body}",
        status_code=status, headers={"Cache-Control": "no-store"})


def _refused(reason: str) -> HTMLResponse:
    return _page("바로 들어갈 수 없습니다", f"<p>{escape(reason)} 시연 첫 화면에서 다른 계정을 골라 주십시오.</p>", 403)


def add_demo_login(router: APIRouter, env_name: str, open_demo: DemoOpen) -> None:
    allowed = demo_accounts(env_name)
    if not allowed:
        return
    log.warning("%s: 비밀번호 없이 들어가는 시연 로그인이 켜져 있습니다(%s)", env_name, ", ".join(sorted(allowed)))

    @router.get("/demo", include_in_schema=False)
    def demo_page(user: str = Query("")):
        """주소를 그냥 열었을 때(새로 고침, 복사한 링크). GET은 세션을 열지 않고, 같은 주소로 POST를 보내는 페이지만 준다."""
        if user not in allowed:
            return _refused("시연에 쓰지 않는 계정입니다.")
        return _page("시연 계정으로 들어가는 중입니다",
                     "<form method=post><button style='padding:8px 16px;font:inherit'>들어가기</button></form>"
                     "<script>document.forms[0].submit()</script>", 200)

    @router.post("/demo", include_in_schema=False)
    def demo(request: Request, user: str = Query(""), next: str = Query("/")):
        if user not in allowed:
            return _refused("시연에 쓰지 않는 계정입니다.")
        response = RedirectResponse(safe_path(next), status_code=303, headers={"Cache-Control": "no-store"})
        reason = open_demo(user, request, response)
        return response if reason is None else _refused(reason)
