"""05 POP 라우터가 같이 쓰는 도우미(라우터 없음). 처리가 낸 오류를 POP 본문 `{code, message, detail}`로 맞추고(백엔드-약속 4.0절과 같은 모양),
작업지시·요청이 이 단말의 공장 것인지 본다."""

from __future__ import annotations

from typing import Any

from plant_common.errors import AppError, Forbidden, NotFound
from plant_common.screen.values import to_json_value

from ...sy.pop_services import PopCtx
from ...wo.services import wo_get

_KEEP = {"code", "message", "errors"}


def run(fn, *a, **kw) -> Any:
    """처리를 부르고 오류의 덧붙는 값(`AppError.extra`)을 `detail`로 모은다."""
    try:
        return fn(*a, **kw)
    except AppError as e:
        if "detail" not in e.extra:
            e.extra = {"detail": to_json_value({k: v for k, v in e.extra.items() if k not in _KEEP})}
        raise


def wo_of(ctx: PopCtx, wo_seq: int) -> dict:
    w = wo_get(int(wo_seq), session=ctx.session) if wo_seq else None
    if w is None:
        raise NotFound("작업지시가 없습니다.", detail={})
    if w["plant_seq"] != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.", detail={})
    return w


def j(v: Any) -> Any:
    return to_json_value(v)
