"""화면용 읽기 API: 감사 기록(H08). IT-OPS·AUDIT(그리고 관리자 `hubadmin`). 수정·삭제 API는 없다(01 6.2절).

| 주소 | 하는 일 | 감사 사건 |
|---|---|---|
| `GET /api/v1/au/events?event=&actor=&agent_cd=&from=&to=&before_seq=&limit=` | 사건 조회(사건·행위자·에이전트·기간), 최신부터 | — |
| `GET /api/v1/au/events/{seq}` | 세부(JSON), 해시, 모델 호출 본문이 남아 있는지 | — |
| `POST /api/v1/au/events/{seq}/llm-body` | 모델 호출 본문(가림 뒤 프롬프트·응답, 90일 안)을 연다 | `본문열람` |
| `GET /api/v1/au/status` | 마지막 무결성 검사(세부 포함), 마지막 앵커, 백업 서버가 가져간 앵커 | — |

무결성 검사 실행은 기존 `POST /api/v1/au/verify`(ag/admin_api.py)를 그대로 쓴다.
"""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from plant_common.errors import Invalid, NotFound
from plant_common.security import Cipher
from plant_common.system import cfg
from plant_common.web import Principal, SessionAuth

from ..sy.deps import require_groups
from ..sy.services import AUDIT, IT_OPS
from . import services as au
from .models import AuAnchor, AuEvent, AuLlmBody


def _iso(v) -> str | None:
    return v.isoformat(timespec="seconds") if v else None


def _json(raw: str | None) -> Any:
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return raw


def _day(v: str | None, name: str) -> date | None:
    if not v:
        return None
    try:
        return date.fromisoformat(v)
    except ValueError:
        raise Invalid(f"{name}는 YYYY-MM-DD입니다.") from None


def event_row(ev: AuEvent, has_body: bool = False) -> dict:
    return {"seq": ev.seq, "at": ev.at.isoformat(timespec="milliseconds"), "actor_kind": ev.actor_kind,
            "actor_id": ev.actor_id, "on_behalf": ev.on_behalf, "agent_cd": ev.agent_cd, "event": ev.event,
            "target": ev.target, "result": ev.result, "has_body": has_body}


def build_au_screen_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(tags=["au-screen"])
    auditors = require_groups(sa, IT_OPS, AUDIT)

    @r.get("/api/v1/au/events", summary="감사 기록 조회 (H08)")
    def events(event: str | None = Query(default=None), actor: str | None = Query(default=None),
               agent_cd: str | None = Query(default=None), date_from: str | None = Query(default=None, alias="from"),
               date_to: str | None = Query(default=None, alias="to"), before_seq: int | None = Query(default=None),
               limit: int = Query(default=100), p: Principal = Depends(auditors)):
        if not 1 <= limit <= 500:
            raise Invalid("limit은 1~500입니다.")
        if event and event not in au.EVENTS:
            raise Invalid("모르는 사건입니다.")
        d1, d2 = _day(date_from, "from"), _day(date_to, "to")
        with database.session() as s:
            q = select(AuEvent).order_by(AuEvent.seq.desc()).limit(limit)
            if event:
                q = q.where(AuEvent.event == event)
            if actor:
                q = q.where(AuEvent.actor_id == actor)
            if agent_cd:
                q = q.where(AuEvent.agent_cd == agent_cd)
            if d1:
                q = q.where(AuEvent.at >= datetime.combine(d1, time.min))
            if d2:
                q = q.where(AuEvent.at < datetime.combine(d2 + timedelta(days=1), time.min))
            if before_seq:
                q = q.where(AuEvent.seq < before_seq)
            rows = list(s.scalars(q))
            seqs = [e.seq for e in rows if e.event == "LLM호출"]
            bodies = set(s.scalars(select(AuLlmBody.event_seq).where(AuLlmBody.event_seq.in_(seqs)))) if seqs else set()
            return {"events": [event_row(e, e.seq in bodies) for e in rows], "catalog": sorted(au.EVENTS),
                    "next_before_seq": rows[-1].seq if len(rows) == limit else None}

    @r.get("/api/v1/au/events/{seq}", summary="감사 기록 세부 (H08)")
    def event_detail(seq: int, p: Principal = Depends(auditors)):
        with database.session() as s:
            ev = s.get(AuEvent, seq)
            if ev is None:
                raise NotFound("사건이 없습니다.")
            body = s.scalars(select(AuLlmBody).where(AuLlmBody.event_seq == seq)).first()
            return {**event_row(ev, body is not None), "args_hash": ev.args_hash, "detail": _json(ev.detail),
                    "prev_hash": ev.prev_hash, "row_hash": ev.row_hash,
                    "body": None if body is None else {"purpose": body.purpose, "created_at": _iso(body.created_at),
                                                       "body_hash": body.body_hash}}

    @r.post("/api/v1/au/events/{seq}/llm-body", summary="모델 호출 본문 열기 (H08, 본문열람)")
    def llm_body(seq: int, p: Principal = Depends(auditors)):
        with database.session() as s:
            ev = s.get(AuEvent, seq)
            body = s.scalars(select(AuLlmBody).where(AuLlmBody.event_seq == seq)).first() if ev else None
            if ev is None or body is None:
                raise NotFound("본문이 없습니다(90일이 지나 지웠거나 모델 호출 사건이 아닙니다).")
            c = Cipher(cfg().enc_key)
            prompt = _json(c.decrypt(body.prompt_enc.encode("ascii")).decode("utf-8")) if body.prompt_enc else None
            response = _json(c.decrypt(body.response_enc.encode("ascii")).decode("utf-8")) if body.response_enc else None
            out = {"seq": seq, "purpose": body.purpose, "created_at": _iso(body.created_at), "body_hash": body.body_hash,
                   "prompt": prompt, "response": response}
            agent_cd, on_behalf = ev.agent_cd, ev.on_behalf
        au.record("본문열람", actor_kind=au.PERSON, actor_id=p.user_id, agent_cd=agent_cd, on_behalf=on_behalf,
                  target=f"LLM호출 {seq}", detail={"event_seq": seq, "purpose": out["purpose"]})
        return out

    @r.get("/api/v1/au/status", summary="무결성·앵커 상태 (H08)")
    def status(p: Principal = Depends(auditors)):
        with database.session() as s:
            last = s.scalars(select(AuEvent).where(AuEvent.event == "무결성검사").order_by(AuEvent.seq.desc()).limit(1)).first()
            anchor = s.scalars(select(AuAnchor).order_by(AuAnchor.anchor_seq.desc()).limit(1)).first()
            collected, collected_at = au.collected_upto(s)
            total = int(s.scalar(select(func.count()).select_from(AuEvent)) or 0)
            return {"events": total,
                    "last_verify": None if last is None else {"seq": last.seq, "at": _iso(last.at), "result": last.result,
                                                              "actor_id": last.actor_id, "detail": _json(last.detail)},
                    "last_anchor": None if anchor is None else {"anchor_seq": anchor.anchor_seq,
                                                                "last_event_seq": anchor.last_event_seq,
                                                                "anchored_at": _iso(anchor.anchored_at)},
                    "anchor_collected_upto": collected or None, "anchor_collected_at": _iso(collected_at)}

    return r
