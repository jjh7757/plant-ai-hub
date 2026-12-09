"""작업반 알림 띠 (01 7.12절 "작업반 알림", 9.4절).

| 주소 (`/api/v1/pop`) | 요청 | 응답 |
|---|---|---|
| `GET notices` | — | `{unread, latest, notices: [{item_seq, rule_cd, rule_name, text, importance, created_at, read_at, read_by_name}]}` 단말 작업반의 안 읽은 알림과 최근 하루 안에 읽은 알림 |
| `POST notices/{알림}/ack` | — | `{item_seq, read_at, already, unread}` 작업반 전체에서 읽음 |

처리는 알림 엔진(`nt.services.nt_crew_unread`·`nt_crew_notices`·`nt_crew_ack`)이다.
"""

from __future__ import annotations

from fastapi import APIRouter, Body
from sqlalchemy import select

from ...md.models import MdWorker
from ...nt.services import nt_crew_ack, nt_crew_notices, nt_crew_unread
from ..pop_services import PopCtx, pop_api

router = APIRouter(prefix="/api/v1/pop", tags=["pop"])


@router.get("/notices", summary="작업반 알림 목록")
@pop_api(program="P01-02")
def get_notices(ctx: PopCtx):
    s = ctx.session
    rows = nt_crew_notices(ctx.crew_seq, session=s)
    readers = {r["read_by_worker_seq"] for r in rows if r.get("read_by_worker_seq")}
    names = {w.worker_seq: w.worker_name for w in s.scalars(select(MdWorker).where(MdWorker.worker_seq.in_(readers or [-1])))}
    u = nt_crew_unread(ctx.crew_seq, session=s)
    return {
        "unread": int(u.get("unread_cnt") or 0),
        "latest": (u.get("latest") or {}).get("text"),
        "notices": [{"item_seq": r["item_seq"], "rule_cd": r["rule_cd"], "rule_name": r.get("rule_name"), "text": r["text"],
                     "importance": r.get("importance"), "created_at": r.get("created_at"), "read_at": r.get("read_at"),
                     "read_by_name": names.get(r.get("read_by_worker_seq"))} for r in rows],
    }


@router.post("/notices/{item_seq}/ack", summary="작업반 알림 확인")
@pop_api(program="P01-02", action="처리")
def post_notice_ack(item_seq: int, ctx: PopCtx, body: dict = Body(default={})):
    r = nt_crew_ack(item_seq, ctx.crew_seq, ctx.require_worker(), session=ctx.session)
    return {"item_seq": r["item_seq"], "read_at": r["read_at"], "already": r["already"], "unread": r["unread_cnt"]}
