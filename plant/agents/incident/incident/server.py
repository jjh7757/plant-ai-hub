"""에이전트 서버(포트 9530): `/health`, 허브가 부르는 `/run`(AI 01 3.3절).

`/run`은 허브의 서명(`X-Hub-Agent`·`X-Hub-Request-Id`·`X-Hub-Timestamp`·`X-Hub-Signature`)을 검증하고 **먼저 200을 답한 뒤** 처리한다.
서명 키는 에이전트 비밀에서 허브와 같게 만든다(HMAC-SHA256("HUB-AGENT-SIGN-v1", 비밀)). 같은 요청 ID는 한 번만 받는다.
처리 결과는 허브 API(`POST /agent/v1/investigations`)로 올라간다. 처리 중 실패는 로그에만 남는다(허브가 30분 뒤 조사 건을 실패로 닫는다).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from datetime import datetime

from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.responses import JSONResponse


import uuid

from plant_common import clock
from plant_common.integration.signing import request_target, signature

from .config import Settings, load_rules, load_settings
from .hubclient import HubClient
from .run import run

log = logging.getLogger("incident")
SIGN_LABEL = b"HUB-AGENT-SIGN-v1"
SKEW_SEC = 300


class SignatureError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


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


def derive_sign_key(secret: str) -> bytes:
    return hmac.new(SIGN_LABEL, secret.encode("utf-8"), hashlib.sha256).digest()


def create_app(settings: Settings | None = None, client: HubClient | None = None, rules: dict | None = None) -> FastAPI:
    st = settings or load_settings()
    app = FastAPI(title="incident", docs_url=None, redoc_url=None, openapi_url=None)
    seen: dict[str, float] = {}
    app.state.runs = []  # 시험용: 받은 /run 처리 결과

    def hub() -> HubClient:
        return client or HubClient(st.hub_url, st.agent_cd, st.secret, timeout=st.hub_timeout, investigate_timeout=st.investigate_timeout)

    @app.get("/health")
    def health():
        return {"status": "ok", "agent": st.agent_cd}

    def do_run(body: dict) -> None:
        try:
            out = run(hub(), rules or load_rules(st.rules_path), body, card=st.graph_card, table=st.graph_table, prior=st.prior)
            app.state.runs.append(out)
            top = out.findings[0].causes[0].name if out.findings[0].causes else "-"
            log.info("조사 기록 올림: seq=%s 원인=%s 모델=%s 메일=%s", out.inv_seq, top, out.model_used, out.send_result)
        except Exception:  # noqa: BLE001  응답은 이미 200이다. 로그만 남긴다
            log.exception("경보 조사 실패: run_id=%s", body.get("run_id"))

    @app.post("/run")
    async def run_endpoint(request: Request, background: BackgroundTasks):
        raw = await request.body()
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
        seen[rid] = 1.0
        try:
            body = json.loads(raw.decode("utf-8"))
            datetime.fromisoformat(body["first_at"]), datetime.fromisoformat(body["requested_at"])
            if not isinstance(body["run_id"], str) or not body["alert_seqs"]:
                raise ValueError
        except (ValueError, KeyError, TypeError):
            return JSONResponse({"code": "invalid", "message": "본문은 {run_id, alert_seqs[], first_at, requested_at}입니다."}, status_code=422)
        background.add_task(do_run, body)  # 200을 먼저 보낸 뒤 처리한다
        return {"ok": True}

    return app
