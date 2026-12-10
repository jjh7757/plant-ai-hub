"""POP 현장 로그인·PIN·반장 확인 (01 9.4·9.5절, 5.36·5.37절, 7.5절).

| 주소 (`/api/v1/pop/auth`) | 요청 | 응답 |
|---|---|---|
| `POST login` | `{emp_no, pin, confirm_other_crew}` | `{next: "done"·"pin_change", worker}` + 쿠키 `pop_sess`. 다른 작업반이면 200 `{next: "confirm_other_crew", message}`. 실패 401·403 `{code, message, result}`(`result` = 1503 이름) |
| `POST logout` | `{reason: "manual"·"idle"}` | `{message}`. 쿠키를 지운다 |
| `POST pin` | `{current_pin, new_pin}` | `{message}`. 위반은 422 `{code, message}` |
| `POST foreman-confirm` | `{emp_no, pin, func_cd, crew_seq?, rev_seq?, ref?}` | `{ok, worker_seq, reason, confirm_token, expires_at}` |
| `GET pin-locked` | — (`POP.PIN.UNLOCK`) | `{workers: [{worker_seq, emp_no, name, locked_at, fail_count}]}` 자기 작업반 명단의 잠긴 작업자 |
| `POST pin-unlock` | `{emp_no, pin}` (`POP.PIN.UNLOCK`. `pin`은 반장 자신의 PIN) | `{message, worker_seq}` |
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Request, Response

from plant_common import context as ctxmod
from plant_common.system import cfg

from ..pop_services import (
    FUNC_UNLOCK, PopCtx, _check_origin, client_ip, foreman_confirm, pin_locked_list, pin_unlock_by_foreman,
    pop_api, pop_change_pin, pop_login, pop_logout,
)
from ..services import program_by_id

router = APIRouter(prefix="/api/v1/pop/auth", tags=["pop"])


@router.post("/login", summary="작업자 로그인 (P01-02, 7.5절)")
def post_login(request: Request, response: Response, body: dict = Body(default={})):
    _check_origin(request)
    db = cfg().database
    with db.session() as s:
        p = program_by_id(s, "P01-02")
        with ctxmod.use(ctxmod.RunContext(program_id="P01-02", program_seq=p.program_seq if p else None,
                                          client_ip=client_ip(request), actor_kind="system", actor_label="POP 로그인")):
            out, err = pop_login(s, request, response, emp_no=str(body.get("emp_no") or ""), pin=str(body.get("pin") or ""),
                                 confirm_other_crew=bool(body.get("confirm_other_crew")))
    if err is not None:  # 실패 기록·PIN 실패 횟수는 커밋된 뒤다
        raise err
    return out


@router.post("/logout", summary="로그아웃 (사용자·자동)")
@pop_api(need_session=False, allow_pin_change=True, program="P01-02", action="처리")
def post_logout(ctx: PopCtx, body: dict = Body(default={})):
    return pop_logout(ctx, str(body.get("reason") or "manual"))


@router.post("/pin", summary="PIN 변경 (P01-03)")
@pop_api(allow_pin_change=True, program="P01-03", action="저장")
def post_pin(ctx: PopCtx, body: dict = Body(default={})):
    return pop_change_pin(ctx, str(body.get("current_pin") or ""), str(body.get("new_pin") or ""))


@router.post("/foreman-confirm", summary="반장 확인 (9.5절)")
@pop_api(need_session=False, action="처리")
def post_foreman_confirm(ctx: PopCtx, body: dict = Body(default={})):
    crew = body.get("crew_seq")
    try:
        crew = int(crew) if crew not in (None, "") else None
    except (TypeError, ValueError):
        crew = -1
    ref = body.get("ref")
    if ref in (None, "") and body.get("rev_seq") not in (None, ""):
        ref = str(body.get("rev_seq"))  # 발췌본: 개정 키
    return foreman_confirm(ctx, emp_no=str(body.get("emp_no") or ""), pin=str(body.get("pin") or ""),
                           func_cd=str(body.get("func_cd") or ""), crew_seq=crew,
                           ref=str(ref) if ref not in (None, "") else None)


@router.get("/pin-locked", summary="자기 작업반의 PIN 잠긴 작업자 (POP.PIN.UNLOCK)")
@pop_api(FUNC_UNLOCK, program="P01-02")
def get_pin_locked(ctx: PopCtx):
    return {"workers": pin_locked_list(ctx)}


@router.post("/pin-unlock", summary="반장의 PIN 잠금 해제 (7.5절)")
@pop_api(FUNC_UNLOCK, program="P01-02", action="처리")
def post_pin_unlock(ctx: PopCtx, body: dict = Body(default={})):
    return pin_unlock_by_foreman(ctx, emp_no=str(body.get("emp_no") or ""), pin=str(body.get("pin") or ""))
