"""05 부적합(`nc`)이 안에서 함께 쓰는 도우미. 다른 문서는 쓰지 않는다(`services.py`를 쓴다).

- 코드: 이름 → 7자리 코드값(`cd`), 코드값 → 이름(`nm`). 대분류는 05 3.1절(5515~5521)·ERP(6035·6036) 그대로.
- 처리하는 사람: 05 검사의 `Actor`(`qi.common`)를 같이 쓴다. 행의 `…_by` 칸(`drafted_by`·`issued_by`·`decided_by`·`closed_by`·`proxy_by`)은
  **작업자 키**다(검사 요청의 `requested_by`와 같은 규칙. 작업자가 없는 설치 관리자·시스템은 0 — 정함). 이력의 `by_user`·`by_worker`는 둘 다 남긴다.
- 거절은 `NcReject(code, message, detail)` — `plant_common.errors.AppError`를 이어받아 잡히지 않으면 화면 틀·POP의 오류 본문
  `{code, message, detail}`이 된다(상태: `no_permission` 403, `not_found` 404, 입력 오류 422, 그 밖 409).
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any

from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.db import current_session
from plant_common.errors import AppError

from ..qi.common import Actor, group_users, leader_user, notify, quality_crews  # noqa: F401  (다시 내보냄)
from ..sy import services as _sy

log = logging.getLogger("mes.nc")

# 4.4절 상태와 세부 진행
DECIDING = ("결정대기", "동의대기", "승인대기")
REPAIRING = ("재작업지시대기", "보수대기", "보수중")
OPEN_STEPS = ("결정대기", "동의대기", "승인대기", "재작업지시대기", "보수대기", "보수중", "폐기처리대기", "재검사대기", "종결대기")
DISP_KINDS = ("재작업", "보수", "특채", "폐기")
TARGET_KINDS = ("이음", "피스", "식별표", "생산Lot", "품목", "PWHT차지")
NO_WO_MSG = "작업지시에 배정·투입되지 않은 자재는 MES 부적합으로 발행하지 않습니다. ERP 수입검사에서 처리하십시오."
VIA = ("검사", "공정중", "자재대조", "공인검사원지적", "발주처지적", "기타")

FUNC_DRAFT, FUNC_ISSUE, FUNC_DECIDE, FUNC_CONSENT = "NC.DRAFT", "NC.ISSUE", "NC.DECIDE", "NC.CONSENT.RECORD"

_STATUS = {"no_permission": 403, "forbidden": 403, "not_found": 404, "no_target": 422, "bad_target": 422, "missing_field": 422,
           "bad_act": 422, "bad_scope": 422, "bad_value": 422, "need_reason": 422, "need_sign": 422, "need_basis": 422}


class NcReject(AppError):
    """부적합 처리의 거절. `code` = 거절 코드, `message` = 사람이 읽을 문장, `detail` = 덧붙는 값. (정함)

    `ncr_rework_linked`의 코드(설계서 7.13절): `not_found`, `bad_state`(`detail["04_code"]`에 04의 거절 코드 `void_joint`·`repair_open`·`wo_mismatch`).
    `ncr_create`의 코드(7.11절 순서에서 정함): `no_permission`(1), `no_target`(2), `bad_target`(2, 무효 이음 등), `split_by_wo`(3, 대상의 작업지시가
    달라 나눠 발행), `missing_field`(5, 불량유형·내용·발견경로), `bad_act`(`act`가 `초안`·`발행`이 아님).
    그 밖의 처리: `bad_state`(지금 상태에서 할 수 없음), `need_reason`·`need_sign`·`need_basis`(사유·서명본·처리 근거), `repair_started`(04),
    `bad_value`. 상태 코드는 머리말.
    """

    def __init__(self, code: str, message: str = "", detail: dict | None = None):
        AppError.__init__(self, message or code, code=code)
        self.status = _STATUS.get(code, 409)
        self.message = message
        self.detail = detail or {}
        self.extra = {"detail": self.detail} if self.detail else {}

    def __str__(self) -> str:
        return f"{self.code}: {self.message}" if self.message else self.code

    def body(self) -> dict:
        return {"code": self.code, "message": self.message or self.code, "detail": self.detail}


def sess(session: Session | None) -> Session:
    return session if session is not None else current_session()


def cd(major: str, name: str, s: Session) -> str:
    return _sy.code(major, name, session=s)


def nm(code_cd: str | None, s: Session) -> str | None:
    return _sy.code_name(code_cd, session=s) if code_cd else None


def code_of(major: str, v: Any, s: Session, *, field: str, allowed: tuple[str, ...] | None = None) -> str | None:
    """이름 또는 7자리 코드값 → 코드값. 비면 None. 그 대분류에 없으면 `bad_value`."""
    if v in (None, ""):
        return None
    t = str(v).strip()
    try:
        c = t if (len(t) == 7 and t.isdigit() and t.startswith(major) and nm(t, s)) else cd(major, t, s)
    except LookupError:
        raise NcReject("bad_value", f"{field}: {major}에 없는 값입니다({t}).", {"field": field}) from None
    if allowed and nm(c, s) not in allowed:
        raise NcReject("bad_value", f"{field}: {', '.join(allowed)} 중 하나여야 합니다({nm(c, s)}).", {"field": field})
    return c


def now() -> datetime:
    return clock.now().replace(microsecond=0)


def today() -> date:
    return now().date()


def who_of(a: Actor | None) -> int:
    """`…_by` 칸에 넣을 작업자 키(없으면 0)."""
    return (a.worker_seq or 0) if a is not None else 0


def need(a: Actor | None, func_cd: str, s: Session, what: str) -> None:
    if a is not None and not a.can(func_cd, s):
        raise NcReject("no_permission", f"{what} 권한({func_cd})이 없습니다.", {"func_cd": func_cd})


def src_of(a: Actor | None) -> str:
    """이력의 `src`(6.6절: POP·관리화면·02·배치)."""
    if a is None:
        return "배치"
    return {"POP": "POP", "관리화면": "관리화면", "02": "02"}.get(a.channel, "배치")


def actor_of_ctx(ctx: dict) -> Actor:
    """`ncr_create`의 `ctx` → 처리하는 사람. `ctx["actor"]`(Actor)가 있으면 그것, `who`(관리 화면 `ctx.user`)가 있으면 그것으로 권한을 본다.
    작업자 키만 있으면 그 작업자, 아무도 없으면 시스템(권한 검사 없음 — 배치·검사 확정의 자동 초안)."""
    a = ctx.get("actor")
    if isinstance(a, Actor):
        return a
    who = ctx.get("who") if ctx.get("who") is not None else ctx.get("worker_seq")
    return Actor(who=who, user_seq=ctx.get("user_seq"), worker_seq=ctx.get("worker_seq"), term_seq=ctx.get("term_seq"),
                 crew_seq=ctx.get("crew_seq"), channel=ctx.get("channel") or "관리화면")


def env_kinds(key: str, default: str, s: Session) -> set[str]:
    raw = _sy.env(key, default, session=s) or ""
    return {x.strip() for x in raw.replace("·", ",").split(",") if x.strip()}
