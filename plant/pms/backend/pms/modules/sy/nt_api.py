"""종 펼침용 API (설계서 01 5.3절 종 펼침, 9.4절). 로그인한 사람이면 누구나 본인 알림만 본다.

| 주소 | 응답 |
|---|---|
| `GET /api/v1/pms/nt/items?unread=1` | `{unread_count, items: [최근 20건]}`. `unread=1`이면 안 읽은 알림만, 없으면 읽은 것도 함께(종은 안 읽은 줄을 굵게 보인다) |
| `POST /api/v1/pms/nt/items/read` | 본문 `{item_seqs: [...]}` 또는 `{all: true}` → `{marked, unread_count}` |

- `unread_count`는 같은 `merge_key`를 한 건으로 센다(`notify.unread_count`). 화면은 열 때와 60초마다 다시 가져온다.
- 줄: `{item_seq, rule_cd, rule_name, importance_cd, importance, message, pjt_seq, pjt_no, link_url, read, read_at, created_at, merged_count}`.
  `importance`는 `긴급`·`높음`·`보통`(색 띠), `link_url`은 상대 주소(링크를 누르면 7.2절 판정을 다시 거친다). 같은 `merge_key`의 줄은
  가장 높은 것 하나만 싣고 `merged_count`에 합친 수를 둔다. 읽음 표시는 합친 줄 모두에 한꺼번에 한다.
- 시험 발송 알림·화면 알림이 꺼진 알림은 나오지 않는다. 남의 알림을 읽음으로 하려 하면 403.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.codes import code_name
from plant_common.web import Principal, SessionAuth

from .models import NtItem, NtRule
from .notify import _screen_items, mark_read, unread_count

LIMIT = 20


class ReadBody(BaseModel):
    item_seqs: list[int] = []
    all: bool = False


def _project_nos(s: Session, seqs: set[int]) -> dict[int, str]:
    if not seqs:
        return {}
    from ..pj.models import PjProject

    return {p.pjt_seq: p.erp_pjt_no for p in s.scalars(select(PjProject).where(PjProject.pjt_seq.in_(seqs)))}


def bell_items(s: Session, user_seq: int, *, unread_only: bool = False, limit: int = LIMIT) -> list[dict]:
    """종 펼침의 줄: 최근 순, 같은 `merge_key`는 가장 높은 것 하나(같으면 가장 최근)."""
    q = (select(NtItem, NtRule).join(NtRule, NtRule.rule_seq == NtItem.rule_seq).where(*_screen_items(user_seq))
         .order_by(NtItem.created_at.desc(), NtItem.item_seq.desc()).limit(limit * 10))
    if unread_only:
        q = q.where(NtItem.read_at.is_(None))
    seen: dict[str, dict] = {}
    rows: list[dict] = []
    for it, rule in s.execute(q).all():
        if it.merge_key and it.merge_key in seen:
            seen[it.merge_key]["merged_count"] += 1
            continue
        d = {"item_seq": it.item_seq, "rule_cd": rule.rule_cd, "rule_name": rule.rule_name, "importance_cd": it.importance_cd,
             "importance": code_name(it.importance_cd), "message": it.message, "pjt_seq": it.pjt_seq, "link_url": it.link_url,
             "read": it.read_at is not None, "read_at": it.read_at, "created_at": it.created_at, "merged_count": 1}
        if it.merge_key:
            seen[it.merge_key] = d
        rows.append(d)
    rows = rows[:limit]
    nos = _project_nos(s, {r["pjt_seq"] for r in rows if r["pjt_seq"]})
    for r in rows:
        r["pjt_no"] = nos.get(r["pjt_seq"])
    return rows


def build_nt_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(prefix="/api/v1/pms/nt", tags=["nt"])
    user_dep = sa.dependency()

    @r.get("/items", summary="종 펼침: 최근 알림 20건과 안 읽은 수 (01 5.3절)")
    def items(unread: int = 0, user: Principal = Depends(user_dep)):
        with database.session() as s:
            return {"unread_count": unread_count(s, user.user_seq),
                    "items": bell_items(s, user.user_seq, unread_only=bool(unread))}

    @r.post("/items/read", summary="읽음 처리 (선택 또는 모두)")
    def read(body: ReadBody, user: Principal = Depends(user_dep)):
        with database.session() as s:
            n = mark_read(s, user.user_seq, body.item_seqs, all_=body.all)
            return {"marked": n, "unread_count": unread_count(s, user.user_seq)}

    return r
