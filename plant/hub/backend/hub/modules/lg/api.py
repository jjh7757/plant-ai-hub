"""게이트웨이 사람 API (화면 H06이 쓴다, AI 01 4.3절). IT-OPS(그리고 관리자 `hubadmin`)만.

| 주소 | 하는 일 | 감사 사건 |
|---|---|---|
| `GET /api/v1/lg/status` | 차단 스위치(파일·화면), 회로 차단기, 모델 설정(보기), 24시간 호출 집계, 에이전트별 오늘 한도와 사용량 | — |
| `POST /api/v1/lg/switch` | `{enabled, reason?}` 전체 차단 스위치를 켜고 끈다. 파일(`hub.toml`)에서 끈 것은 켤 수 없다(409 `switch_locked_by_file`) | `스위치` |
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends
from sqlalchemy import select

from plant_common.errors import Invalid
from plant_common.web import Principal, SessionAuth

from ..ag.models import AgAgent
from ..au import services as au
from ..sy.deps import require_groups
from ..sy.services import IT_OPS
from . import gateway


def build_lg_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(tags=["lg"])
    itops = require_groups(sa, IT_OPS)

    @r.get("/api/v1/lg/status", summary="게이트웨이 상태 (H06)")
    def status(p: Principal = Depends(itops)):
        with database.session() as s:
            out = gateway.status(s)
            out["agents"] = [{"agent_cd": a.agent_cd, "purpose": a.purpose, "limits": gateway.limits(s, a.agent_cd),
                              "today": gateway.usage_today(s, a.agent_cd)}
                             for a in s.scalars(select(AgAgent).where(AgAgent.purpose.is_not(None)).order_by(AgAgent.agent_cd))]
            return out

    @r.post("/api/v1/lg/switch", summary="전체 차단 스위치 (4.3절)")
    def switch(body: dict = Body(...), p: Principal = Depends(itops)):
        enabled = body.get("enabled")
        if not isinstance(enabled, bool):
            raise Invalid("enabled는 true 또는 false입니다.")
        reason = body.get("reason")
        if reason is not None and (not isinstance(reason, str) or len(reason) > 200):
            raise Invalid("reason은 200자 이하의 글입니다.")
        with database.session() as s:
            before, after = gateway.set_switch(s, enabled, by=p.user_id, reason=reason)
            au.record("스위치", actor_kind=au.PERSON, actor_id=p.user_id, target="LLM 차단 스위치",
                      result="켬" if enabled else "끔",
                      detail={"from": before["screen_enabled"], "to": after["screen_enabled"], "effective": after["enabled"],
                              "file_enabled": after["file_enabled"], "reason": (reason or "")[:200] or None}, session=s)
            return after

    return r
