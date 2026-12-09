"""알림함 API (그룹웨어 01 5.5절 01-05, 9.5절, 백엔드-약속.md 3·5절).

| 주소 (`/api/v1/gw/nt/inbox`) | 응답 |
|---|---|
| `GET ?unread_only=&rule_cd=&from=&to=&limit=&offset=` | `{items, unread, total}` — 내 알림 카드(최신순). 항목 `{item_seq, created_at, importance, rule_cd, rule_name, card{title,head,lines,button}, link_url, read_at, remind_round, closed}` |
| `GET unread` | `{unread: n}` — 종 아이콘의 안 읽은 수(백엔드-약속.md 3절) |
| `POST {알림}/read` | 그 알림을 읽음으로. 내 것이 아니면 404 |
| `POST read-all` | 안 읽은 알림을 모두 읽음으로 `{updated, unread}` |

- 로그인한 사원 모두가 부른다(01-05는 `all_staff` 화면). 자기 알림만 보이고 고쳐진다.
- 화면 알림이 꺼진 건(메일만 받는 건)은 보이지 않는다. 읽은 지 `nt.inbox_hide_read_days`(30일)가 지난 알림은 숨긴다(기록은 남는다).
- 카드의 `[자세히 보기]`(`link_url`)는 토큰 없는 경로이고, 누르면 로그인과 열람 판정을 다시 거친다(5.5절).
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import NotFound
from plant_common.web import Principal, SessionAuth

from ..sy.services import code_name, env_int
from . import cards
from .models import NtItem, NtRule


def visible_filter(s: Session, user_seq: int):
    """내 알림함에 보이는 건의 조건: 내 것, 화면 알림, 읽은 지 오래되지 않은 것."""
    hide = clock.now() - timedelta(days=env_int("nt.inbox_hide_read_days", 30, session=s))
    return [NtItem.recipient_user_seq == user_seq, NtItem.card_json.not_like(cards.HIDDEN_MARK),
            or_(NtItem.read_at.is_(None), NtItem.read_at >= hide)]


def unread_count(s: Session, user_seq: int) -> int:
    return s.scalar(select(func.count()).select_from(NtItem).where(*visible_filter(s, user_seq), NtItem.read_at.is_(None))) or 0


def _json(s: Session, it: NtItem, rule: NtRule) -> dict:
    return {"item_seq": it.item_seq, "created_at": it.created_at, "importance": code_name(it.importance, session=s),
            "rule_cd": rule.rule_cd, "rule_name": rule.rule_name, "card": cards.loads(it.card_json), "link_url": it.link_url,
            "read_at": it.read_at, "remind_round": it.remind_round, "closed": it.closed_at is not None}


def build_nt_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(prefix="/api/v1/gw/nt/inbox", tags=["nt"])
    user_dep = sa.dependency()

    @r.get("", summary="내 알림함 (01-05)")
    def inbox(unread_only: bool = Query(False), rule_cd: str | None = Query(None), from_: str | None = Query(None, alias="from"),
              to: str | None = Query(None), limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
              user: Principal = Depends(user_dep)):
        with database.session() as s:
            q = (select(NtItem, NtRule).join(NtRule, NtRule.rule_seq == NtItem.rule_seq)
                 .where(*visible_filter(s, user.user_seq)))
            if unread_only:
                q = q.where(NtItem.read_at.is_(None))
            if rule_cd:
                q = q.where(NtRule.rule_cd == rule_cd)
            if from_:
                q = q.where(NtItem.created_at >= datetime.combine(datetime.fromisoformat(from_).date(), time.min))
            if to:
                q = q.where(NtItem.created_at < datetime.combine(datetime.fromisoformat(to).date(), time.min) + timedelta(days=1))
            total = s.scalar(select(func.count()).select_from(q.subquery())) or 0
            rows = s.execute(q.order_by(NtItem.created_at.desc(), NtItem.item_seq.desc()).limit(limit).offset(offset)).all()
            return {"items": [_json(s, it, rule) for it, rule in rows], "unread": unread_count(s, user.user_seq),
                    "total": total}

    @r.get("/unread", summary="안 읽은 알림 수 (머리 띠의 종 아이콘)")
    def unread(user: Principal = Depends(user_dep)):
        with database.session() as s:
            return {"unread": unread_count(s, user.user_seq)}

    @r.post("/read-all", summary="모두 읽음")
    def read_all(user: Principal = Depends(user_dep)):
        with database.session() as s:
            ids = list(s.scalars(select(NtItem.item_seq).where(*visible_filter(s, user.user_seq), NtItem.read_at.is_(None))))
            if ids:
                s.execute(update(NtItem).where(NtItem.item_seq.in_(ids)).values(read_at=clock.now()))
            return {"updated": len(ids), "unread": 0}

    @r.post("/{item_seq}/read", summary="알림 읽음")
    def read_one(item_seq: int, user: Principal = Depends(user_dep)):
        with database.session() as s:
            it = s.get(NtItem, item_seq)
            if it is None or it.recipient_user_seq != user.user_seq or cards.HIDDEN_MARK.strip("%") in (it.card_json or ""):
                raise NotFound("알림을 찾을 수 없습니다.")
            if it.read_at is None:
                it.read_at = clock.now()
            return {"item_seq": item_seq, "read_at": it.read_at, "unread": unread_count(s, user.user_seq)}

    return r
