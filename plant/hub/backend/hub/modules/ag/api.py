"""에이전트 API `/agent/v1/…` (AI 01 3.4절).

모두 `Authorization: Bearer {접근 토큰}`이 필요하다(토큰 발급만 비밀로 인증). 대화 에이전트는 `X-Hub-Delegation`도 싣는다.

| 주소 | 하는 일 |
|---|---|
| `POST /agent/v1/token` | `{agent_cd, secret}` → `{access_token, token_type, expires_in, expires_at, tools}` |
| `GET /agent/v1/tools` | 설치 범위의 도구 목록과 인자 형식(범위 밖 도구는 목록에도 없다) |
| `POST /agent/v1/tools/{tool_cd}` | `{args, run_id?, call_id?}` → `{tool, items[], counts, refs[]}`. `call_id`는 `llm.investigate`가 준 조회를 실행할 때만 단다: 도구와 인자가 모델이 고른 것과 같아야 하고 한 번만 쓴다(아니면 `409 call_mismatch`, AI 06 4절) |
| `POST /agent/v1/llm/converse` | 도구 `llm.converse`와 같다. 본문 `{purpose, template_id?, messages[], data_refs[], max_tokens?, run_id?}`. 처리는 게이트웨이(`lg/gateway.py`, 4.2절) |
| `POST /agent/v1/llm/investigate` | 도구 `llm.investigate`와 같다(경보 에이전트). `{run_id, data_refs?[], note?}` → `{turn, calls[], conclusion, remaining, …}`. 처리는 `lg/investigate.py`(AI 06 4절) |
| `POST /agent/v1/briefings` | `{run_id, sections[], model_note?, refs[]}` (일정 에이전트) |
| `POST /agent/v1/investigations` | `{run_id, sections[], causes[], model_note?, refs[]}` (경보 에이전트. 열린 조사 건마다 한 번, AI 02 9절) |
| `POST /agent/v1/conversations/{id}/reply` | `{text, template_id?, proposal?}` (대화 에이전트, 위임 토큰 필요). `proposal`은 `{kind: 계정잠금해제·비밀번호재설정(unlock·password_reset), system, emp_no?}`. 대상을 넣으면 대화 상대 본인(사번·가명 토큰)이어야 한다(아니면 422 `proposal_target_mismatch`) |

도구 호출마다 허브가 확인하는 것(01 4.1절): ① 토큰과 설치 범위(범위 밖·없는 도구는 `403 tool_not_granted`) ② 에이전트 상태(정지면
`403 agent_suspended`) ③ 위임(필요한데 없으면 `401 delegation_required`. 대화 에이전트는 늘 사람을 대신하므로 늘 필요) ④ 인자 형식 ⑤ 경보 에이전트면 허브가 연
조사 건의 `run_id`인지(아니면 `403 run_not_open`).
통과하든 거절되든 감사 기록 `도구호출`을 남긴다(인자는 해시, 결과는 건수).

실행·대화 단위(`scope`): 위임이 있으면 그 대화(`conv:{번호}`), 없으면 일정 실행의 `run_id`(`run:{에이전트}:{run_id}`).
가명 토큰과 자료 보관함은 이 단위로 묶인다.
"""

from __future__ import annotations

import json
import re

from fastapi import APIRouter, Body, Request
from sqlalchemy import select

from plant_common import clock
from plant_common.errors import AppError, Forbidden, Invalid, NotFound, Unauthenticated

from ..au import services as au
from ..bf.models import BfBriefing
from ..ap.services import normalize_proposal
from ..lg import gateway as lg
from ..lg import investigate as steps
from ..op import investigate
from ..tl.models import TlItem
from ..tl.registry import TOOLS, describe, validate_args
from ..tl.tools import RUNNERS, ToolContext
from . import services as ag
from .models import AgConversation

H_DELEGATION = "X-Hub-Delegation"
RUN_ID_RE = re.compile(r"^[A-Za-z0-9._:\-]{1,64}$")
PROPOSAL_KINDS = ("계정잠금해제", "비밀번호재설정")  # 검사는 ap.services.normalize_proposal
MAX_TEXT = 2000


def _bearer(request: Request) -> str | None:
    h = request.headers.get("authorization") or ""
    return h[7:].strip() if h.lower().startswith("bearer ") else None


def build_agent_router(database) -> APIRouter:
    r = APIRouter(prefix="/agent/v1", tags=["agent"])

    @r.post("/token", summary="접근 토큰 발급 (3.3절)")
    def token(request: Request, body: dict = Body(...)):
        agent_cd = str(body.get("agent_cd") or "")[:40]
        secret = str(body.get("secret") or "")
        refused: ag.TokenRefused | None = None
        out = None
        try:
            with database.session() as s:
                raw, tok, a = ag.issue_token(s, agent_cd, secret)
                out = {"access_token": raw, "token_type": "Bearer", "expires_in": ag.TOKEN_MINUTES * 60,
                       "expires_at": tok.expires_at.isoformat(), "tools": ag.split_list(tok.granted_tools)}
        except ag.TokenRefused as e:
            refused = e
        ip = request.client.host if request.client else None
        if refused is not None:
            au.record("토큰발급", actor_kind=au.AGENT, actor_id=refused.agent_cd, agent_cd=refused.agent_cd,
                      result="실패", detail={"reason": refused.reason, "client_ip": ip})
            raise refused.err
        au.record("토큰발급", actor_kind=au.AGENT, actor_id=agent_cd, agent_cd=agent_cd, result="성공",
                  detail={"expires_at": out["expires_at"], "tools": out["tools"], "client_ip": ip})
        return out

    @r.get("/tools", summary="설치 범위의 도구 목록 (4.1절)")
    def tools(request: Request):
        with database.session() as s:
            auth = ag.authenticate(s, _bearer(request))
        return {"tools": [describe(TOOLS[t]) for t in auth.granted if t in TOOLS]}

    def prepare(s, request: Request, tool_cd: str, body: dict, who: dict):
        """도구 호출마다 허브가 확인하는 것(01 4.1절): 토큰·설치 범위, 에이전트 상태, 위임, 인자 형식. (auth, 위임, 인자, 범위)."""
        auth = ag.authenticate(s, _bearer(request))
        who.update(actor_id=auth.agent_cd, agent_cd=auth.agent_cd)
        tool = TOOLS.get(tool_cd)
        if tool is None or tool_cd not in auth.granted:
            raise Forbidden("설치 때 허용되지 않은 도구입니다.", code="tool_not_granted")
        raw_deleg = request.headers.get(H_DELEGATION)
        deleg = ag.resolve_delegation(s, raw_deleg, auth) if raw_deleg else None
        if deleg is not None:
            who["on_behalf"] = deleg.emp_no
        if deleg is None and (tool.need_delegation or auth.run_mode == ag.MODE_CHAT):
            raise Unauthenticated("사람을 대신하는 호출에는 위임 토큰(X-Hub-Delegation)이 필요합니다.",
                                  code="delegation_required")
        if not isinstance(body, dict):
            raise Invalid("본문은 {args, run_id} 객체입니다.", code="invalid_args")
        args = validate_args(tool, body.get("args"))
        who["args"] = args
        if deleg is not None:
            scope = f"conv:{deleg.conversation_seq}"
        else:
            run_id = str(body.get("run_id") or "")
            if not RUN_ID_RE.match(run_id):
                raise Invalid("일정 실행의 run_id(영문·숫자·._:- 64자 이내)가 필요합니다.", code="invalid_args")
            if auth.run_mode == ag.MODE_ALERT:
                investigate.require_open(s, auth.agent_cd, run_id)
            scope = f"run:{auth.agent_cd}:{run_id}"
        return auth, deleg, args, scope

    def run_converse(request: Request, body: dict) -> dict:
        """`llm.converse`는 게이트웨이(lg)가 처리하고 감사 사건도 `LLM호출`(·`글거름`)로 남긴다(01 6.1절)."""
        who: dict = {}
        try:
            with database.session() as s:
                auth, deleg, args, scope = prepare(s, request, "llm.converse", body, who)
        except AppError as e:
            if who.get("agent_cd"):
                au.record("LLM호출", actor_kind=au.AGENT, actor_id=who["actor_id"], agent_cd=who["agent_cd"],
                          on_behalf=who.get("on_behalf"), target=None, args=who.get("args", body),
                          result=e.code[:30], detail={"refused": e.code, "message": e.message[:200]})
            raise
        return lg.converse(database, lg.Caller(auth=auth, delegation=deleg, scope=scope), args)

    def run_investigate(request: Request, body: dict) -> dict:
        """`llm.investigate`: 단계별 조사의 모델 호출(AI 06 4절). 허브가 연 조사 건에서 경보 에이전트만 쓴다."""
        who: dict = {}
        raw = body.get("args") if isinstance(body, dict) else None
        raw = dict(raw) if isinstance(raw, dict) else raw
        note = raw.pop("note", None) if isinstance(raw, dict) else None  # 1,500자까지라 공통 검사(글 200자)가 아니라 게이트웨이가 본다
        try:
            with database.session() as s:
                auth, deleg, args, scope = prepare(s, request, "llm.investigate", {**body, "args": raw} if isinstance(body, dict) else body, who)
                if auth.run_mode != ag.MODE_ALERT or deleg is not None:
                    raise Forbidden("단계별 조사는 경보 에이전트의 열린 조사 건에서만 씁니다.", code="run_not_open")
        except AppError as e:
            if who.get("agent_cd"):
                au.record("LLM호출", actor_kind=au.AGENT, actor_id=who["actor_id"], agent_cd=who["agent_cd"], on_behalf=who.get("on_behalf"),
                          target=steps.PURPOSE, args=who.get("args", body), result=e.code[:30],
                          detail={"refused": e.code, "message": e.message[:200]})
            raise
        return steps.investigate(database, lg.Caller(auth=auth, delegation=None, scope=scope), str(body.get("run_id")), {**args, "note": note})

    def run_tool(request: Request, tool_cd: str, body: dict) -> dict:
        if tool_cd == "llm.converse":
            return run_converse(request, body)
        if tool_cd == "llm.investigate":
            return run_investigate(request, body)
        who: dict = {}
        args: dict | None = None
        result = None
        call: steps.Claimed | None = None  # 모델이 고른 조회(call_id). 없으면 에이전트가 스스로 한 조회이고 모델에는 가지 않는다
        try:
            with database.session() as s:
                auth, deleg, args, scope = prepare(s, request, tool_cd, body, who)
                who["target"] = tool_cd
                if body.get("call_id") is not None:
                    call = steps.claim(s, scope, body["call_id"], tool_cd, args)
                    s.commit()  # 집은 것은 조회가 실패해도 남는다(한 번만 쓴다)
                result = RUNNERS[tool_cd](ToolContext(s, auth, deleg, scope, tool_cd), args)
                if call is not None:
                    steps.bind_result(s, call, result)
                who["scope"] = scope
        except AppError as e:
            if call is not None:
                steps.bind_error(database, call, e.code, e.message)
            if who.get("agent_cd"):
                au.record("도구호출", actor_kind=au.AGENT, actor_id=who["actor_id"], agent_cd=who["agent_cd"],
                          on_behalf=who.get("on_behalf"), target=tool_cd, args=who.get("args", body),
                          result=e.code[:30], detail={"refused": e.code, "message": e.message[:200]})
            raise
        except Exception:
            if call is not None:
                steps.bind_error(database, call, "internal_error")
            raise
        c = result["counts"]
        au.record("도구호출", actor_kind=au.AGENT, actor_id=who["actor_id"], agent_cd=who["agent_cd"],
                  on_behalf=who.get("on_behalf"), target=tool_cd, args=args, result="성공",
                  detail={"scope": who["scope"], "items": len(result["items"]), "sent": c["sent"],
                          "meta_only": c["meta_only"], "excluded": c["excluded"], "excluded_by": c["excluded_by"],
                          "suspect": c["suspect"], "errors": sorted((c.get("errors") or {}).keys()),
                          **({"graph": c["graph"]["hash"]} if isinstance(c.get("graph"), dict) else {}),  # 시스템 그래프 판의 해시 앞 12자(AI 10 7.3절)
                          **({"call_id": call.call_id} if call is not None else {})})
        return result

    @r.post("/tools/{tool_cd}", summary="도구 호출 (4.1절)")
    def call_tool(tool_cd: str, request: Request, body: dict = Body(default={})):
        return run_tool(request, tool_cd, body)

    @r.post("/llm/converse", summary="모델 호출 (4.2절)")
    def converse(request: Request, body: dict = Body(default={})):
        b = dict(body or {})
        run_id = b.pop("run_id", None)
        return run_tool(request, "llm.converse", {"args": b, "run_id": run_id})

    @r.post("/llm/investigate", summary="단계별 조사의 모델 호출 (AI 06 4절)")
    def llm_investigate(request: Request, body: dict = Body(default={})):
        b = dict(body or {})
        run_id = b.pop("run_id", None)
        return run_investigate(request, {"args": b, "run_id": run_id})

    @r.post("/briefings", summary="아침 점검 결과 올리기 (일정 에이전트)")
    def briefings(request: Request, body: dict = Body(...)):
        with database.session() as s:
            auth = ag.authenticate(s, _bearer(request))
            if auth.run_mode != ag.MODE_SCHEDULE:
                raise Forbidden("브리핑은 일정 에이전트만 올립니다.", code="forbidden")
            run_id = str(body.get("run_id") or "")
            if not RUN_ID_RE.match(run_id):
                raise Invalid("run_id가 없거나 형식이 맞지 않습니다.")
            sections = body.get("sections")
            if not isinstance(sections, list) or not sections:
                raise Invalid("sections는 비지 않은 목록입니다.")
            refs = body.get("refs") or []
            if not isinstance(refs, list) or not all(isinstance(x, str) for x in refs):
                raise Invalid("refs는 참조 ID 목록입니다.")
            scope = f"run:{auth.agent_cd}:{run_id}"
            if refs:
                found = {x.ref for x in s.scalars(select(TlItem).where(TlItem.ref.in_(refs), TlItem.scope == scope,
                                                                         TlItem.route != "제외"))}
                missing = [x for x in refs if x not in found]
                if missing:
                    raise Invalid(f"이 실행의 자료 보관함에 없는 참조 ID: {', '.join(missing[:5])}")
            note = body.get("model_note")
            b = BfBriefing(brief_date=clock.today(), run_id=run_id, agent_cd=auth.agent_cd,
                           body=json.dumps(sections, ensure_ascii=False), model_note=note if isinstance(note, str) else None,
                           refs=json.dumps(refs), model_used=isinstance(note, str) and bool(note), created_at=clock.now())
            s.add(b)
            s.flush()
            seq = b.briefing_seq
        # 저장을 커밋한 뒤 가명 토큰을 되돌려 IT-OPS에게 메일로 보낸다(bf/services.py). 메일이 실패해도 저장은 남는다.
        from ..bf import services as bf

        return {"briefing_seq": seq, **bf.deliver(database, seq)}

    @r.post("/investigations", summary="경보 조사 기록 올리기 (경보 에이전트)")
    def investigations(request: Request, body: dict = Body(...)):
        with database.session() as s:
            auth = ag.authenticate(s, _bearer(request))
            if auth.run_mode != ag.MODE_ALERT:
                raise Forbidden("조사 기록은 경보 에이전트만 올립니다.", code="forbidden")
            seq = investigate.submit(s, auth, body)
        # 저장을 커밋한 뒤 메일을 보낸다. 메일이 실패해도 기록은 남는다
        return {"inv_seq": seq, **investigate.deliver(database, seq)}

    @r.post("/conversations/{conversation_id}/reply", summary="대화 답 올리기 (대화 에이전트)")
    def reply(conversation_id: int, request: Request, body: dict = Body(...)):
        with database.session() as s:
            auth = ag.authenticate(s, _bearer(request))
            raw = request.headers.get(H_DELEGATION)
            if not raw:
                raise Unauthenticated("위임 토큰(X-Hub-Delegation)이 필요합니다.", code="delegation_required")
            d = ag.resolve_delegation(s, raw, auth)
            if d.conversation_seq != conversation_id:
                raise Forbidden("위임 토큰의 대화가 아닙니다.", code="delegation_mismatch")
            text = body.get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
                raise Invalid(f"text는 1~{MAX_TEXT}자 글입니다.")
            tid = body.get("template_id")
            if tid is not None and (not isinstance(tid, str) or len(tid) > 30):
                raise Invalid("template_id 형식이 맞지 않습니다.")
            conv = s.get(AgConversation, conversation_id)
            if conv is None:
                raise NotFound("대화가 없습니다.")
            proposal = body.get("proposal")
            if proposal is not None:
                # 제안은 버튼을 그릴 재료일 뿐이다. 요청은 직원이 버튼과 메일 인증번호로 만든다(01 5.2절, ap/services.py)
                proposal = normalize_proposal(s, proposal, conversation_seq=conv.conversation_seq, emp_no=d.emp_no)
            t, _ = ag.add_turn(s, conv, "에이전트", text, template_id=tid, proposal=proposal)
            return {"turn_id": t.turn_seq}

    return r
