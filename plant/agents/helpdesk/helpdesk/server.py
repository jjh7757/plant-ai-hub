"""에이전트 서버(포트 9520): `/health`, 허브가 부르는 `/turn`(직원 한 턴)·`/event`(승인 결과 통지)(AI 01 3.3절).

두 경로 모두 허브의 서명(`X-Hub-Agent`·`X-Hub-Request-Id`·`X-Hub-Timestamp`·`X-Hub-Signature`)을 검증하고 **먼저 200을 답한 뒤** 처리한다.
서명 키는 에이전트 비밀에서 허브와 같게 만든다(HMAC-SHA256("HUB-AGENT-SIGN-v1", 비밀)). 같은 요청 ID는 한 번만 받는다.

`/turn` 본문 `{conversation_id, turn_id, text, delegation}`: `text`는 직원 원문(허브가 비밀번호 꼴은 이미 가렸다)이다. 의도만 가리고 버린다.
`/event` 본문 `{event, conversation_id, approval_no, kind, system, state, result_code}`(사번 없음): 위임 토큰이 없어 대화에 말할 수 없다.
승인 결과는 허브가 이미 대화에 허브 턴으로 남기므로 여기서는 기록만 한다.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import uuid

from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.responses import JSONResponse

from plant_common import clock
from plant_common.integration.signing import request_target, signature

from .config import Settings, load_rules, load_settings
from .flow import Flow
from .hubclient import HubClient, HubError

log = logging.getLogger("helpdesk")
SIGN_LABEL = b"HUB-AGENT-SIGN-v1"
SKEW_SEC = 300


class SignatureError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def derive_sign_key(secret: str) -> bytes:
    return hmac.new(SIGN_LABEL, secret.encode("utf-8"), hashlib.sha256).digest()


def verify_hub_request(headers, body: bytes, request: Request, key: bytes) -> None:
    """허브 → 에이전트 서명(연동 서명 v2와 같은 서명 문자열, 헤더만 `X-Hub-*`)을 확인한다."""
    ts, rid, sig = (headers.get("x-hub-timestamp"), headers.get("x-hub-request-id"), headers.get("x-hub-signature"))
    if not ts or not rid or not sig:
        raise SignatureError("서명 헤더가 없습니다.")
    try:
        if abs(clock.epoch_seconds() - int(ts)) > SKEW_SEC:
            raise SignatureError("요청 시각이 허용 범위를 벗어났습니다.")
        uuid.UUID(rid)
        method, path, query = request_target(request)
        expect = signature(key, ts, rid, method, path, query, body)
        if not hmac.compare_digest(expect.encode("ascii"), sig.lower().encode("ascii")):
            raise SignatureError("서명이 맞지 않습니다.")
    except (ValueError, UnicodeEncodeError):
        raise SignatureError("서명 헤더 형식이 맞지 않습니다.") from None


def create_app(settings: Settings | None = None, rules: dict | None = None, transport=None) -> FastAPI:
    st = settings or load_settings()
    rl = rules or load_rules(st.rules_path)
    app = FastAPI(title="helpdesk", docs_url=None, redoc_url=None, openapi_url=None)
    seen: set[str] = set()
    app.state.outcomes = []   # 시험용: 처리한 턴의 결과(원문 없음)
    app.state.events = []     # 받은 승인 결과 통지

    @app.get("/health")
    def health():
        return {"status": "ok", "agent": st.agent_cd}

    def do_turn(body: dict) -> None:
        hub = HubClient(st.hub_url, st.agent_cd, st.secret, body["delegation"], transport=transport, timeout=st.hub_timeout)
        try:
            out = Flow(hub, rl).handle(body["conversation_id"], body["text"])
            app.state.outcomes.append(out)
            log.info("답 올림: 대화 %s 의도 %s 문장틀 %s 출처 %s 제안 %s 모델 답 버림 %s", body["conversation_id"], out.intent,
                     out.template_id, out.source, (out.proposal or {}).get("kind", "-"), ",".join(out.dropped) or "-")
        except HubError as e:
            log.error("답을 올리지 못했습니다: 대화 %s %s", body.get("conversation_id"), e)
        except Exception:  # noqa: BLE001  응답은 이미 200이다. 로그만 남긴다
            log.exception("턴 처리 실패: 대화 %s", body.get("conversation_id"))
        finally:
            hub.close()

    def do_event(body: dict) -> None:
        app.state.events.append(body)
        log.info("승인 결과 통지: %s 건 %s %s → %s (%s)", body.get("event"), body.get("approval_no"), body.get("system"),
                 body.get("state"), body.get("result_code"))

    def guard(request: Request, raw: bytes):
        """서명·중복 검사. 막으면 응답을, 통과하면 None."""
        h = request.headers
        if not st.secret:
            return JSONResponse({"code": "not_configured", "message": "에이전트 비밀이 설정되지 않았습니다."}, status_code=503)
        rid = h.get("x-hub-request-id") or ""
        try:
            if h.get("x-hub-agent") != st.agent_cd:
                raise SignatureError("에이전트 코드가 맞지 않습니다.")
            verify_hub_request(h, raw, request, derive_sign_key(st.secret))
        except SignatureError as e:
            return JSONResponse({"code": "unauthenticated", "message": e.reason}, status_code=401)
        if rid in seen:
            return JSONResponse({"code": "duplicate_request", "message": "이미 받은 요청입니다."}, status_code=409)
        seen.add(rid)
        return None

    def parse(raw: bytes):
        try:
            body = json.loads(raw.decode("utf-8"))
            return body if isinstance(body, dict) else None
        except ValueError:
            return None

    @app.post("/turn")
    async def turn(request: Request, background: BackgroundTasks):
        raw = await request.body()
        refused = guard(request, raw)
        if refused is not None:
            return refused
        body = parse(raw)
        if (body is None or not isinstance(body.get("conversation_id"), int) or not isinstance(body.get("text"), str)
                or not isinstance(body.get("delegation"), str) or not body["delegation"]):
            return JSONResponse({"code": "invalid", "message": "본문은 {conversation_id, turn_id, text, delegation}입니다."}, status_code=422)
        background.add_task(do_turn, body)  # 200을 먼저 보낸 뒤 처리한다
        return {"ok": True}

    @app.post("/event")
    async def event(request: Request, background: BackgroundTasks):
        raw = await request.body()
        refused = guard(request, raw)
        if refused is not None:
            return refused
        body = parse(raw)
        if body is None or not isinstance(body.get("event"), str):
            return JSONResponse({"code": "invalid", "message": "본문은 {event, …}입니다."}, status_code=422)
        background.add_task(do_event, body)
        return {"ok": True}

    return app
