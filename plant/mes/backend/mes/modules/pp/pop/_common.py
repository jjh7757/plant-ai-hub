"""03 POP 라우터가 같이 쓰는 도우미(라우터 없음). 거절 → HTTP 오류, POP 문맥 → 처리의 `ctx`, 반장 확인 토큰.

거절 코드와 HTTP 상태(백엔드-약속.md 4절):

| 상태 | 코드 |
|---|---|
| 404 | `not_found` |
| 403 | `forbidden`, `need_foreman`, `foreman_invalid`, `self_verify`, `not_cutter` |
| 422 | `time_invalid`, `bad_qty`, `bad_value`, `need_reason`, `need_src`, `over_qty`, `need_*` |
| 409 | 그 밖(`not_open`, `cannot_start`, `stopped`, `proc_done_blocked`, `linked_records`, `worker_busy`, `confirm_required`, `paused`, …) |

본문은 `{code, message, detail}`(`detail`은 처리의 `PpReject.detail`·`MtReject.detail`).
"""

from __future__ import annotations

import logging
from typing import Any

from plant_common.errors import AppError, Conflict, Forbidden, Invalid, NotFound
from plant_common.screen.values import to_json_value

from ...mt import tag_services as ts
from ...mt.services import MtReject
from ...sy.pop_services import PopCtx, foreman_verify
from ..models import PpResult
from ..result_services import PpReject

log = logging.getLogger("mes.pp")

FORBIDDEN = {"forbidden", "need_foreman", "foreman_invalid", "self_verify", "not_cutter"}
INVALID = {"time_invalid", "bad_qty", "bad_value", "need_reason", "need_src", "over_qty", "need_pieces", "need_method", "need_stock_length",
           "need_values", "need_mark", "over_length"}


def http(code: str, message: str, detail: dict | None = None) -> AppError:
    extra = {"detail": to_json_value(detail or {})}
    if code == "not_found":
        return NotFound(message or code, code=code, **extra)
    if code in FORBIDDEN:
        return Forbidden(message or code, code=code, **extra)
    if code in INVALID or code.startswith("need_"):
        return Invalid(message or code, code=code, **extra)
    return Conflict(message or code, code=code, **extra)


def run(fn, *a, **kw) -> Any:
    """처리를 부르고 `PpReject`·`MtReject`를 HTTP 오류로 바꾼다."""
    try:
        return fn(*a, **kw)
    except PpReject as e:
        raise http(e.code, e.message, e.detail) from None
    except MtReject as e:
        if isinstance(e, ts.MtBad):
            raise Invalid(e.message or e.code, code=e.code, detail=to_json_value(e.detail)) from None
        raise http(e.code, e.message, e.detail) from None


def pctx(ctx: PopCtx, **extra) -> dict:
    """POP 문맥 → 처리의 `ctx`."""
    out = {"src_kind": "POP", "worker_seq": ctx.worker_seq, "term_seq": ctx.term_seq, "crew_seq": ctx.crew_seq, "plant_seq": ctx.plant_seq}
    out.update({k: v for k, v in extra.items() if v is not None})
    return out


def result_of(ctx: PopCtx, result_seq: int, *, write: bool = True) -> PpResult:
    """POP 주소가 다루는 실적. 단말의 공장이 같아야 하고(8.2절), 쓰기(`write=True`)는 단말의 작업반 실적만 된다
    (`PP.WORK` "단말의 작업반에 배분된 작업지시", 7.9절 "그 작업반의 단말 어디서나").

    읽기(`write=False`)는 같은 작업반 단말이거나, 다른 작업반 단말에서 넣어진 작업자가 자기가 든 실적을 보는 것(7.3절)만 허락한다."""
    r = ctx.session.get(PpResult, result_seq)
    if r is None:
        raise NotFound("없는 실적입니다.")
    if r.plant_seq != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    if r.crew_seq != ctx.crew_seq:
        if write:
            raise Forbidden("이 단말의 작업반 실적이 아닙니다.", code="forbidden")
        from ..result_services import rows_of

        if not any(x.worker_seq == ctx.worker_seq for x in rows_of(ctx.session, r.result_seq)):
            raise Forbidden("이 단말의 작업반 실적이 아닙니다.", code="forbidden")
    return r


def foreman_of(ctx: PopCtx, body: dict, func_cd: str, ref: str) -> int | None:
    """본문의 `confirm_token`(01 `/auth/foreman-confirm`으로 받은 것)을 검증한다. 토큰이 없으면 None, 있는데 틀리면 403 `foreman_invalid`."""
    tok = (body or {}).get("confirm_token")
    if not tok:
        return None
    f = foreman_verify(tok, func_cd, ref=ref)
    if f is None:
        raise Forbidden("반장 확인이 맞지 않거나 10분이 지났습니다. 다시 확인하십시오.", code="foreman_invalid")
    return f


def j(v: Any) -> Any:
    return to_json_value(v)


def welder_info(worker_seq: int | None, session=None) -> dict:
    """P03-03 작업자 행에 덧붙일 용접사 표시 값(04 `wd.qual_services`): `{stamp_no, quals: [{process, state_name, expire_date}]}`.

    03이 04를 부르는 자리는 여기 하나다. 04가 없거나 용접사가 아니면 `{}`(행에 키를 붙이지 않는다). 표시용이라 읽기만 하고, 어떤 오류도 작업자 창을 막지 않는다."""
    if not worker_seq:
        return {}
    try:
        from sqlalchemy import select

        from plant_common import clock
        from plant_common.codes import code_name
        from plant_common.db import current_session

        from ...wd import qual_services as qs
        from ...wd.models import WdWpq

        w = qs.welder_of(worker_seq, session=session)
        if w is None:
            return {}
        s = session if session is not None else current_session()
        today = clock.today()
        quals = []
        for p in sorted(set(s.scalars(select(WdWpq.process).where(WdWpq.welder_seq == w.welder_seq)))):
            jd = qs.qual_display(w.welder_seq, p, today, session=s)  # 정지·계약기간 밖이면 `자격없음`(04 4.3절)
            quals.append({"process": code_name(p, session=s), "state_name": jd["state"], "expire_date": jd["expire_date"]})
        return {"stamp_no": w.stamp_no, "quals": quals}
    except Exception:  # noqa: BLE001  04가 없거나 값이 어긋나도 03 화면은 그대로 보인다
        log.warning("용접사 표시 값을 만들지 못했습니다: worker_seq=%s", worker_seq, exc_info=True)
        return {}
