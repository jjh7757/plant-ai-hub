"""POP 단말 (01 9.4절, 5.35절 P01-01, 7.4절).

| 주소 | 요청 | 응답 |
|---|---|---|
| `GET /api/v1/pop/terminal` | 단말 키만으로 열린다(로그인 전 화면도 부른다) | 머리 띠·명단·최근 로그인·로그인한 작업자(`백엔드-약속.md` 2절) |
| `POST /api/v1/pop/terminal/enroll` | `{code}` | `GET terminal`과 같은 본문 + 쿠키 `pop_term`. 틀리면 422 `enroll_code_wrong`, 5번 틀린 IP는 10분 429 `enroll_blocked` |
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Request, Response

from plant_common import context as ctxmod
from plant_common.system import cfg

from ..pop_services import PopCtx, _check_origin, client_ip, enroll, pop_api, terminal_view
from ..services import program_by_id

router = APIRouter(prefix="/api/v1/pop", tags=["pop"])


@router.get("/terminal", summary="POP 머리 띠·로그인 화면 자료 (단말 키만)")
@pop_api(need_session=False, allow_pin_change=True, program="P01-02")
def get_terminal(ctx: PopCtx):
    return terminal_view(ctx.session, ctx.term_seq, worker_seq=ctx.worker_seq, other_crew=ctx.other_crew)


@router.post("/terminal/enroll", summary="단말 등록 (P01-01)")
def post_enroll(request: Request, response: Response, body: dict = Body(default={})):
    _check_origin(request)
    db = cfg().database
    view = None
    with db.session() as s:
        p = program_by_id(s, "P01-01")
        with ctxmod.use(ctxmod.RunContext(program_id="P01-01", program_seq=p.program_seq if p else None,
                                          client_ip=client_ip(request), actor_kind="system", actor_label="POP 단말 등록")):
            term, err = enroll(s, request, response, str(body.get("code") or ""))
            if term is not None:
                view = terminal_view(s, term.term_seq)
    if err is not None:
        raise err
    return view
