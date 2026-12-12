"""화면용 읽기 API: 에이전트 관리(H04·H05)와 헬프데스크(H10)에 필요한데 기존 API에 없던 목록·상세.

| 주소 | 누가 | 하는 일 |
|---|---|---|
| `GET /api/v1/ag/tools` | IT-OPS | 허브 도구 목록(4.1절). 설치 화면에서 도구를 하나씩 확인할 때 설명을 보인다 |
| `GET /api/v1/ag/agents/{cd}` | IT-OPS | 에이전트 상세: 올린 매니페스트(JSON), 설치 기록(설치자·시각·버전·허용 도구·사용 대상) |
| `GET /api/v1/hd/agents` | 직원(EMP·EXT·IT-OPS 본인) | 내가 대화할 수 있는 대화 에이전트(설치됐고 내 그룹이 사용 대상) |
| `GET /api/v1/hd/conversations` | 직원 | 내 대화 목록(최근 50). 글은 싣지 않는다(열면 `GET /api/v1/hd/conversations/{id}`) |

비밀(원문·해시·서명 키)은 어느 응답에도 싣지 않는다.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends
from sqlalchemy import func, select

from plant_common.codes import code_name
from plant_common.errors import Forbidden
from plant_common.web import Principal, SessionAuth

from ..sy.deps import require_groups
from ..sy.models import SyUser
from ..sy.services import EMP, EXT, IT_OPS
from . import services as ag
from .models import AgAgent, AgConversation, AgInstall, AgTurn


def _iso(v) -> str | None:
    return v.isoformat(timespec="seconds") if v else None


def build_ag_screen_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(tags=["ag-screen"])
    itops = require_groups(sa, IT_OPS)
    staff_any = require_groups(sa, EMP, EXT, IT_OPS, allow_admin=False)

    async def staff(p: Principal = Depends(staff_any)) -> Principal:
        # 헬프데스크는 본인 계정만 다룬다: 사번이 없는 계정(IT-OPS 그룹의 `hubadmin`)은 쓰지 않는다(01 2.2절)
        if not p.emp_no:
            raise Forbidden("사원 계정만 헬프데스크를 쓸 수 있습니다.")
        return p

    @r.get("/api/v1/ag/tools", summary="허브 도구 목록 (H05)")
    def tools(p: Principal = Depends(itops)):
        from ..tl.models import TlTool

        with database.session() as s:
            return {"tools": [{"tool_cd": t.tool_cd, "description": t.description, "need_delegation": bool(t.need_delegation),
                               "source": t.source, "result_grade": t.result_grade, "use_yn": bool(t.use_yn)}
                              for t in s.scalars(select(TlTool).order_by(TlTool.tool_cd))]}

    @r.get("/api/v1/ag/agents/{agent_cd}", summary="에이전트 상세 (H04)")
    def agent_detail(agent_cd: str, p: Principal = Depends(itops)):
        from .admin_api import _agent_json

        with database.session() as s:
            a = ag.get_agent(s, agent_cd)
            users = {u.user_seq: u.user_id for u in s.scalars(select(SyUser))}
            try:
                manifest = json.loads(a.manifest) if a.manifest else None
            except ValueError:
                manifest = None
            history = [{"install_seq": i.install_seq, "version": i.version, "tools": ag.split_list(i.granted_tools),
                        "audience": ag.split_list(i.audience), "installed_by": users.get(i.installed_by),
                        "installed_at": _iso(i.installed_at), "current": bool(i.current_yn), "ended_at": _iso(i.ended_at)}
                       for i in s.scalars(select(AgInstall).where(AgInstall.agent_seq == a.agent_seq)
                                          .order_by(AgInstall.install_seq.desc()).limit(50))]
            return {**_agent_json(s, a), "description": a.description, "manifest": manifest,
                    "registered_by": users.get(a.registered_by), "registered_at": _iso(a.registered_at),
                    "install_history": history}

    @r.get("/api/v1/hd/agents", summary="내가 쓸 수 있는 대화 에이전트 (H10)")
    def my_agents(p: Principal = Depends(staff)):
        with database.session() as s:
            out = []
            for a in s.scalars(select(AgAgent).order_by(AgAgent.agent_cd)):
                if code_name(a.run_mode) == ag.MODE_CHAT and ag.can_use(s, a, p.user_seq):
                    out.append({"agent_cd": a.agent_cd, "name": a.agent_name, "description": a.description})
            return {"agents": out}

    @r.get("/api/v1/hd/conversations", summary="내 대화 목록 (H10)")
    def my_conversations(p: Principal = Depends(staff)):
        with database.session() as s:
            rows = list(s.scalars(select(AgConversation).where(AgConversation.user_seq == p.user_seq)
                                  .order_by(AgConversation.conversation_seq.desc()).limit(50)))
            ids = [c.conversation_seq for c in rows]
            stats = {cid: (int(n), last) for cid, n, last in s.execute(
                select(AgTurn.conversation_seq, func.count(), func.max(AgTurn.created_at))
                .where(AgTurn.conversation_seq.in_(ids)).group_by(AgTurn.conversation_seq))} if ids else {}
            agents = {a.agent_seq: a for a in s.scalars(select(AgAgent))}
            return {"conversations": [{"conversation_id": c.conversation_seq,
                                       "agent_cd": agents[c.agent_seq].agent_cd if c.agent_seq in agents else None,
                                       "agent_name": agents[c.agent_seq].agent_name if c.agent_seq in agents else None,
                                       "started_at": _iso(c.started_at), "ended_at": _iso(c.ended_at),
                                       "end_kind": c.end_kind, "turns": stats.get(c.conversation_seq, (0, None))[0],
                                       "last_at": _iso(stats.get(c.conversation_seq, (0, None))[1])} for c in rows]}

    return r
