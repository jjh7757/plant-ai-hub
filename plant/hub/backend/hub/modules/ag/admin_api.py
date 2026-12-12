"""사람이 부르는 허브 API (화면은 다음 단계. 화면 H04·H05·H08·H10이 이 API를 쓴다).

IT-OPS(그리고 관리자 `hubadmin`):

| 주소 | 하는 일 | 감사 사건 |
|---|---|---|
| `GET /api/v1/ag/agents` | 에이전트 목록 | — |
| `POST /api/v1/ag/agents` | `{manifest}` 등록(바뀌면 `등록`으로 돌아가 다시 동의) | `등록` |
| `POST /api/v1/ag/agents/{cd}/install` | `{tools[], audience[]}` 설치(동의). 처음이면 비밀을 한 번만 돌려준다 | `설치` |
| `POST /api/v1/ag/agents/{cd}/suspend` · `/resume` · `/retire` | 정지·정지 풀기·폐기 | `정지`·`설치`·`폐기` |
| `POST /api/v1/ag/agents/{cd}/secret` | 비밀 재발급(옛 비밀·토큰 즉시 무효) | `비밀재발급` |
| `POST /api/v1/au/verify` | 무결성 검사(IT-OPS·AUDIT) | `무결성검사` |

직원(EMP·EXT, 헬프데스크 H10):

| 주소 | 하는 일 |
|---|---|
| `POST /api/v1/hd/conversations` | `{agent_cd}` 대화 시작. 그 에이전트가 설치돼 있고 내 그룹이 사용 대상이어야 한다(아니면 403 `agent_not_available`) |
| `POST /api/v1/hd/conversations/{id}/messages` | `{text}` 한 턴. 비밀번호 꼴은 저장 전에 가리고(`민감정보입력`), 위임 토큰(10분)을 발급해 에이전트 `/turn`으로 서명해 보낸다 |
| `GET /api/v1/hd/conversations/{id}` | 내 대화의 턴. 에이전트 턴에 제안이 있으면 허브가 그린 확인 버튼 `button {label, kind, system, turn_id, request}` |
| `POST /api/v1/hd/conversations/{id}/close` | 대화 끝내기(위임 토큰도 끊긴다) |
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.web import Principal, SessionAuth

from ..ap.services import button_for
from ..au import services as au
from ..sy.deps import require_groups
from ..sy.models import SyUser
from ..sy.services import AUDIT, EMP, EXT, IT_OPS
from . import services as ag
from .models import AgAgent, AgConversation, AgTurn


def _agent_json(s, a: AgAgent) -> dict:
    inst = ag.current_install(s, a.agent_seq)
    return {"agent_cd": a.agent_cd, "name": a.agent_name, "version": a.version, "maker": a.maker,
            "status": code_name(a.status), "run_mode": code_name(a.run_mode), "purpose": a.purpose,
            "schedule": a.schedule, "call_url": a.call_url, "requested_tools": ag.split_list(a.requested_tools),
            "audience": ag.split_list(a.audience), "secret_issued_at": a.secret_issued_at.isoformat() if a.secret_issued_at else None,
            "install": None if inst is None else {"version": inst.version, "tools": ag.split_list(inst.granted_tools),
                                                  "audience": ag.split_list(inst.audience),
                                                  "installed_at": inst.installed_at.isoformat() if inst.installed_at else None}}


def build_admin_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(tags=["hub"])
    itops = require_groups(sa, IT_OPS)
    auditors = require_groups(sa, IT_OPS, AUDIT)
    staff = require_groups(sa, EMP, EXT, IT_OPS, allow_admin=False)

    def _audit(p: Principal, ev: str, target: str, detail: dict | None = None, args=None) -> None:
        au.record(ev, actor_kind=au.PERSON, actor_id=p.user_id, agent_cd=target, target=target, args=args, detail=detail)

    # ---------------------------------------------------------------- 에이전트 관리 (H04·H05)

    @r.get("/api/v1/ag/agents", summary="에이전트 목록")
    def agents(p: Principal = Depends(itops)):
        with database.session() as s:
            return {"agents": [_agent_json(s, a) for a in s.scalars(select(AgAgent).order_by(AgAgent.agent_cd))]}

    @r.post("/api/v1/ag/agents", summary="에이전트 등록 (3.1절)")
    def register(body: dict = Body(...), p: Principal = Depends(itops)):
        with database.session() as s:
            a, reconsent = ag.register(s, body.get("manifest"), by_user=p.user_seq)
            out = _agent_json(s, a)
        _audit(p, "등록", out["agent_cd"], {"version": out["version"], "tools": out["requested_tools"],
                                            "reconsent": reconsent}, args=body.get("manifest"))
        return {**out, "reconsent_required": reconsent}

    @r.post("/api/v1/ag/agents/{agent_cd}/install", summary="설치(동의) (3.2절)")
    def install(agent_cd: str, body: dict = Body(...), p: Principal = Depends(itops)):
        with database.session() as s:
            a = ag.get_agent(s, agent_cd)
            inst, secret = ag.install(s, a, granted=body.get("tools"), audience=body.get("audience"), by_user=p.user_seq)
            out = _agent_json(s, a)
        _audit(p, "설치", agent_cd, {"version": inst.version, "tools": ag.split_list(inst.granted_tools),
                                     "audience": ag.split_list(inst.audience), "secret_issued": secret is not None})
        # 비밀은 이 응답에서 한 번만 보인다. 허브는 원문을 저장하지 않는다
        return {**out, "secret": secret}

    def _state_change(agent_cd: str, p: Principal, fn, ev: str, detail: dict | None = None) -> dict:
        with database.session() as s:
            a = ag.get_agent(s, agent_cd)
            fn(s, a)
            out = _agent_json(s, a)
        _audit(p, ev, agent_cd, detail)
        return out

    @r.post("/api/v1/ag/agents/{agent_cd}/suspend", summary="정지(차단 스위치)")
    def suspend(agent_cd: str, p: Principal = Depends(itops)):
        return _state_change(agent_cd, p, ag.suspend, "정지")

    @r.post("/api/v1/ag/agents/{agent_cd}/resume", summary="정지 풀기")
    def resume(agent_cd: str, p: Principal = Depends(itops)):
        return _state_change(agent_cd, p, ag.resume, "설치", {"resume": True})

    @r.post("/api/v1/ag/agents/{agent_cd}/retire", summary="폐기")
    def retire(agent_cd: str, p: Principal = Depends(itops)):
        return _state_change(agent_cd, p, ag.retire, "폐기")

    @r.post("/api/v1/ag/agents/{agent_cd}/secret", summary="비밀 재발급")
    def reissue(agent_cd: str, p: Principal = Depends(itops)):
        with database.session() as s:
            a = ag.get_agent(s, agent_cd)
            if code_name(a.status) == ag.ST_RETIRED:
                raise Invalid("폐기된 에이전트입니다.")
            secret = ag.issue_secret(s, a)
        _audit(p, "비밀재발급", agent_cd)
        return {"agent_cd": agent_cd, "secret": secret}

    # ---------------------------------------------------------------- 감사 (H08)

    @r.post("/api/v1/au/verify", summary="무결성 검사 (6.2절)")
    def verify(p: Principal = Depends(auditors)):
        with database.session() as s:
            res = au.verify_and_record(s, actor_kind=au.PERSON, actor_id=p.user_id)
            return res.as_detail()

    # ---------------------------------------------------------------- 헬프데스크 대화 (H10)

    def _own_conv(s, conv_id: int, p: Principal) -> AgConversation:
        conv = s.get(AgConversation, conv_id)
        if conv is None or conv.user_seq != p.user_seq:
            raise NotFound("대화가 없습니다.")
        return conv

    @r.post("/api/v1/hd/conversations", summary="대화 시작")
    def start(body: dict = Body(...), p: Principal = Depends(staff)):
        with database.session() as s:
            a = ag.get_agent(s, str(body.get("agent_cd") or ""))
            u = s.get(SyUser, p.user_seq)
            conv = ag.open_conversation(s, a, u)
            return {"conversation_id": conv.conversation_seq, "agent_cd": a.agent_cd}

    @r.post("/api/v1/hd/conversations/{conv_id}/messages", summary="한 턴 보내기")
    def message(conv_id: int, body: dict = Body(...), p: Principal = Depends(staff)):
        text = body.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 2000:
            raise Invalid("text는 1~2000자 글입니다.")
        with database.session() as s:
            conv = _own_conv(s, conv_id, p)
            if conv.ended_at is not None:
                raise Forbidden("끝난 대화입니다.", code="conversation_closed")
            a = s.get(AgAgent, conv.agent_seq)
            if not ag.can_use(s, a, p.user_seq):
                raise Forbidden("이 에이전트를 쓸 수 없습니다.", code="agent_not_available")
            turn, masked = ag.add_turn(s, conv, "직원", text)
            deleg = ag.issue_delegation(s, conv, turn.turn_seq)
            payload = {"conversation_id": conv.conversation_seq, "turn_id": turn.turn_seq, "text": ag.turn_text(turn),
                       "delegation": deleg, "delegation_expires_in": ag.DELEGATION_MINUTES * 60}
            agent_cd, emp_no, turn_seq = a.agent_cd, conv.emp_no, turn.turn_seq
        if masked:
            au.record("민감정보입력", actor_kind=au.PERSON, actor_id=p.user_id, on_behalf=emp_no, agent_cd=agent_cd,
                      target=f"대화 {conv_id}", result="가림", detail={"turn_id": turn_seq})
        # 위임 토큰을 커밋한 뒤 보낸다(에이전트가 바로 도구를 불러도 토큰이 있게)
        with database.session() as s:
            status = ag.deliver(s.get(AgAgent, conv.agent_seq), "/turn", payload)
            if status is not None and 200 <= status < 300:
                s.get(AgTurn, turn_seq).delivered_at = clock.now()
        return {"turn_id": turn_seq, "masked": masked, "delivered": status is not None and 200 <= status < 300}

    @r.get("/api/v1/hd/conversations/{conv_id}", summary="내 대화")
    def show(conv_id: int, p: Principal = Depends(staff)):
        with database.session() as s:
            conv = _own_conv(s, conv_id, p)
            turns = s.scalars(select(AgTurn).where(AgTurn.conversation_seq == conv.conversation_seq)
                              .order_by(AgTurn.turn_seq))
            return {"conversation_id": conv.conversation_seq, "ended_at": conv.ended_at.isoformat() if conv.ended_at else None,
                    "turns": [{"turn_id": t.turn_seq, "speaker": t.speaker, "text": ag.turn_text(t), "masked": t.masked,
                               "template_id": t.template_id, "proposal": t.proposal,
                               # 확인 버튼은 허브가 그린다. 누르면 POST /api/v1/hd/turns/{turn_id}/request (ap/api.py)
                               "button": button_for(s, t.turn_seq, t.proposal, conv.emp_no) if t.speaker == "에이전트" else None,
                               "created_at": t.created_at.isoformat()} for t in turns]}

    @r.post("/api/v1/hd/conversations/{conv_id}/close", summary="대화 끝내기")
    def close(conv_id: int, p: Principal = Depends(staff)):
        with database.session() as s:
            conv = _own_conv(s, conv_id, p)
            if conv.ended_at is None:
                ag._end_conversation(s, conv, "사용자")
        return {"message": "대화를 끝냈습니다."}

    return r
