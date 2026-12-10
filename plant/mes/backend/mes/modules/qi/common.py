"""05 검사의 계획·흐름(ITP·포인트·요청·입회·이동표)이 함께 쓰는 도우미. 다른 문서는 쓰지 않는다(`services.py`를 쓴다).

- 코드: 이름 → 7자리 코드값(`cd`), 코드값 → 이름(`nm`). 대분류는 05 3.1절·01·ERP 코드 그대로.
- 주체 칸: ITP 활동의 `pt_self`·`pt_ai`·`pt_owner`는 ERP `6032`의 `자체`·`공인검사원`·`발주처`다(6.2절).
- 처리하는 사람 `Actor`: 관리 화면이면 `ctx.user`(사용자 키·작업자 키), POP이면 로그인 작업자와 단말. 행의 `…_by` 칸에는
  사람을 가리키는 칸의 뜻대로 넣는다(`requested_by`·`accepted_by`·`recorded_by`·`waived_by` = 작업자 키, 작업자가 없는 설치 관리자는 0 — 정함).
- 알림은 `nt_put`(같은 트랜잭션). 규칙이 없으면 경고만 남긴다(02 `wo_notify`와 같은 방식).
"""

from __future__ import annotations

import base64
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.db import current_session
from plant_common.errors import Invalid

from ..md.models import MdCrew
from ..sy import services as _sy

log = logging.getLogger("mes.qi")

PARTY_COLS = {"pt_self": "자체", "pt_ai": "공인검사원", "pt_owner": "발주처"}
COL_OF_PARTY = {v: k for k, v in PARTY_COLS.items()}
EXTERNAL = ("공인검사원", "발주처")
RANK = {"H": 4, "W": 3, "SW": 2, "R": 1, "A": 1, None: 0}
RUN_DONE = ("완료", "포기", "면제")  # 끝난 포인트(4.3절)
REQ_OPEN = ("요청", "접수", "통지중", "검사중")


def sess(session: Session | None) -> Session:
    return session if session is not None else current_session()


def cd(major: str, name: str, s: Session) -> str:
    return _sy.code(major, name, session=s)


def nm(code_cd: str | None, s: Session) -> str | None:
    return _sy.code_name(code_cd, session=s) if code_cd else None


def row(obj: Any) -> dict:
    return {c.key: getattr(obj, c.key) for c in obj.__mapper__.column_attrs}


def now() -> datetime:
    return clock.now().replace(microsecond=0)


def to_dt(v: Any, what: str = "일시", *, field: str | None = None, block: str = "head") -> datetime | None:
    """`YYYY-MM-DDTHH:MM[:SS]`·`YYYY-MM-DD HH:MM`·datetime → datetime(초까지). 비면 None, 틀리면 422."""
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.replace(microsecond=0)
    if isinstance(v, date):
        return datetime(v.year, v.month, v.day)
    try:
        return datetime.fromisoformat(str(v).strip().replace(" ", "T")).replace(microsecond=0, tzinfo=None)
    except ValueError:
        from plant_common.errors import FieldError

        raise Invalid(f"{what}의 형식이 틀립니다(YYYY-MM-DDTHH:MM).", [FieldError(block, None, field, "형식이 틀립니다.")] if field else [],
                      code="bad_value") from None


def to_date(v: Any, what: str = "일자", *, field: str | None = None, block: str = "head") -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v).strip()[:10])
    except ValueError:
        from plant_common.errors import FieldError

        raise Invalid(f"{what}의 형식이 틀립니다(YYYY-MM-DD).", [FieldError(block, None, field, "형식이 틀립니다.")] if field else [],
                      code="bad_value") from None


@dataclass
class Actor:
    """처리하는 사람. `who`는 권한 판정(`has_func`)에 넘기는 값(관리 화면 `ctx.user`, POP 작업자 키)."""

    who: Any = None
    user_seq: int | None = None
    worker_seq: int | None = None
    term_seq: int | None = None
    crew_seq: int | None = None
    channel: str = "관리화면"  # 관리화면 | POP

    @property
    def worker_or_zero(self) -> int:
        return self.worker_seq or 0

    def can(self, func_cd: str, s: Session) -> bool:
        if self.who is None:
            return True  # 시스템(배치·시험)이 부른 처리
        return _sy.has_func(self.who, func_cd, session=s)


FREE_WITNESS_KEY = "입회자:"
_LEAD_MARKS = re.compile(r"^(\s*\[[^\]]*\]\s*)+")


def free_witness_text(i: Any) -> str | None:
    """명부 밖 입회자의 "이름 (소속)" 글(6.5절 `qi_insp`에 그 칸이 없어 `remark`에 `입회자: 이름 (소속)`으로 둔다 — 12절). **이 글을 읽는 단 하나의 자리**다.
    `remark`는 " / "로 나뉜 조각이고, 앞에 붙은 `[자체 정정됨 …]` 같은 표시는 건너뛴다. 없으면 None."""
    for part in (getattr(i, "remark", None) or "").split(" / "):
        part = _LEAD_MARKS.sub("", part).strip()
        if part.startswith(FREE_WITNESS_KEY):
            return part[len(FREE_WITNESS_KEY):].strip() or None
    return None


def free_witness_remark(name: str | None, org: str | None) -> str:
    """`free_witness_text`가 읽는 글을 만든다."""
    return f"{FREE_WITNESS_KEY} {name or ''} ({org or ''})"


def actor_of_screen(ctx) -> Actor:
    u = ctx.user
    return Actor(who=u, user_seq=getattr(u, "user_seq", None), worker_seq=getattr(u, "emp_seq", None), channel="관리화면")


def actor_of_pop(ctx) -> Actor:
    return Actor(who=ctx.worker_seq, user_seq=ctx.user_seq, worker_seq=ctx.worker_seq, term_seq=ctx.term_seq, crew_seq=ctx.crew_seq,
                 channel="POP")


def system_actor() -> Actor:
    return Actor(who=None, user_seq=ctxmod.current().user_seq, channel="배치")


def need(actor: Actor | None, func_cd: str, s: Session, what: str) -> None:
    from plant_common.errors import Forbidden

    if actor is not None and not actor.can(func_cd, s):
        raise Forbidden(f"{what} 권한({func_cd})이 없습니다.", func_cd=func_cd)


# ---------------------------------------------------------------- 첨부


def files_in(group_seq: int | None, s: Session) -> int:
    from ..sy.attach_services import attach_list

    return len(attach_list(group_seq, session=s)) if group_seq else 0


def pending_group(s: Session, table: str, user_seq: int | None) -> int | None:
    """관리 화면의 첨부파일관리 탭에서 올렸지만 아직 어느 행에도 붙지 않은 그 사용자의 최근 묶음(파일이 있는 것). 대리 기록 버튼이
    서명본을 찾는 데 쓴다(정함 — 화면 틀의 처리 버튼은 파일을 싣지 못한다)."""
    from ..sy.models import SyAttachGroup

    if not user_seq:
        return None
    for g in s.scalars(select(SyAttachGroup).where(SyAttachGroup.src_table == table, SyAttachGroup.src_seq.is_(None),
                                                   SyAttachGroup.created_by == user_seq)
                       .order_by(SyAttachGroup.attach_group_seq.desc()).limit(5)):
        if files_in(g.attach_group_seq, s):
            return g.attach_group_seq
    return None


def put_files(files: list[dict] | None, *, group: int | None, grade: Any, table: str, seq: int | None, s: Session,
              src_kind: str = "POP촬영") -> int | None:
    """POP 본문의 `files: [{name, data_b64}]`를 01 첨부에 올린다. 파일이 없으면 `group` 그대로."""
    from ..sy.attach_services import attach_put

    parts = []
    for f in files or []:
        try:
            parts.append(((f.get("name") or "photo.jpg")[:200], base64.b64decode(f.get("data_b64") or "", validate=False)))
        except Exception:  # noqa: BLE001
            raise Invalid("첨부 파일을 읽지 못했습니다(base64).", code="bad_value") from None
    if not parts:
        return group
    g, _ = attach_put(group, parts, grade, "자사", "05", table, seq, src_kind, session=s)
    return g


def claim(group_seq: int | None, table: str, seq: int, s: Session) -> None:
    from plant_common import attach as attachmod

    if group_seq:
        attachmod.claim(group_seq, table, seq, session=s)


# ---------------------------------------------------------------- 알림


def notify(rule_cd: str, recipients: list[tuple[str, int]], target: dict, params: dict, dedup_key: str, *, importance: Any = None,
           merge_key: str | None = None, s: Session) -> list[int]:
    from ..nt.services import nt_put

    recips = list(dict.fromkeys(r for r in recipients if r and r[1]))
    if not recips:
        return []
    try:
        return nt_put(rule_cd, recips, target, {k: ("" if v is None else v) for k, v in params.items()}, dedup_key[:100], importance,
                      merge_key[:100] if merge_key else None, session=s)
    except LookupError:
        log.warning("알림 규칙 %s이 없습니다(05 알림 seed 확인)", rule_cd)
        return []


def due_stage(base: date, end: date, warn_days: int) -> tuple[str, str] | None:
    """만료일 `end`를 향한 알림 단계 `(단계 열쇠, 상태 글)` 또는 None(7.19절 `CL-DUE`·`QI-CERT-SOON`). **기준일이 그 구간 안이면** 낸다 —
    매일 작업이 하루 못 돌아도 놓치지 않는다. 구간이 겹치면 가장 높은 단계 하나: 만료(기준일 > 만료일) > 7일 전(만료일 − 7 ≤ 기준일) > 만료임박(만료일 − 경고 일수 ≤ 기준일).
    같은 단계를 다시 내지 않는 것은 부르는 쪽이 `already_alerted`로 본다."""
    if base > end:
        return "exp", "만료"
    if base >= end - timedelta(days=7):
        return "soon7", "만료임박"
    if base >= end - timedelta(days=warn_days):
        return "soon", "만료임박"
    return None


def already_alerted(rule_cd: str, dedup_key: str, s: Session) -> bool:
    """그 규칙에서 그 `dedup_key`로 이미 넣은 알림이 있는가(날짜 상관없이). `nt_put`의 중복 막기는 같은 기준일 안에서만 듣기 때문에,
    '그 건으로 한 번만'인 추출 처리가 이것으로 지난 날의 알림을 본다."""
    from ..nt.models import NtItem, NtRule

    return s.scalar(select(NtItem.item_seq).join(NtRule, NtRule.rule_seq == NtItem.rule_seq)
                    .where(NtRule.rule_cd == rule_cd, NtItem.dedup_key == dedup_key).limit(1)) is not None


def group_users(group_cd: str, plant_seq: int | None, s: Session) -> list[tuple[str, int]]:
    return [("U", u) for u in _sy.group_members(group_cd, plant_seq, session=s)]


def leader_user(crew_seq: int | None, s: Session) -> list[tuple[str, int]]:
    from ..md.services import crew_leader

    ld = crew_leader(crew_seq, session=s) if crew_seq else None
    return [("U", ld["user_seq"])] if ld and ld.get("user_seq") else []


def quality_crews(plant_seq: int, s: Session) -> list[int]:
    """검사실 작업반: 03 품질 호출과 같은 설정 `pp.call_quality_crew`(기본 `WC170-A`)의 작업반(7.19절 `검사실 작업반`)."""
    raw = _sy.env("pp.call_quality_crew", "WC170-A", session=s) or ""
    cds = [x.strip() for x in raw.split(",") if x.strip()]
    if not cds:
        return []
    return list(s.scalars(select(MdCrew.crew_seq).where(MdCrew.plant_seq == plant_seq, MdCrew.crew_cd.in_(cds))))


def worker_name(worker_seq: int | None, s: Session) -> str | None:
    from ..md.models import MdWorker

    w = s.get(MdWorker, worker_seq) if worker_seq else None
    return w.worker_name if w else None


def user_name(user_seq: int | None, s: Session) -> str | None:
    from ..md.models import MdWorker
    from ..sy.models import SyUser

    u = s.get(SyUser, user_seq) if user_seq else None
    if u is None:
        return None
    w = s.get(MdWorker, u.worker_seq) if u.worker_seq else None
    return w.worker_name if w else u.user_id
