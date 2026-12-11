"""연동 수신: `@if_endpoint(if_no, path)` (ERP 01 9.6절, 7.10절).

```python
@if_endpoint("IF-MES-03", "/erp/mes/work-results")        # 주소는 /if/v1 뒤
def receive_work_results(req: InboundRequest) -> InboundResult:
    if month_closed(...):
        return hold_inbound(f"생산실적마감 {yyyymm}")      # 200으로 받고 보류
    ...
    return InboundResult(processed=n, warnings=["출고 없는 투입: ..."])
```

장식자가 하는 일(순서대로):
1. 헤더 네 개 확인 → 연동 계정(방향 받음, 사용, 유효기간) → 시각 차 → 서명 v2(메서드·경로·쿼리·본문, 지금 키와 겹침 안의 옛 키)
   → 허용인터페이스. 서명까지의 실패는 모두 같은 401·같은 문구, 서명이 맞은 뒤 허용되지 않은 인터페이스는 403.
2. 같은 (계정, 요청 ID)를 이미 받았으면 409 `duplicate_request`(연동 계약 6절).
3. 받는 처리를 트랜잭션 하나로 부른다. 업무 거절(`AppError`)은 그 상태로 답한다(4xx).
   `hold_inbound(사유)`면 대기열에 방향 받음·상태 보류로 남기고 200(`held` 1).
4. 결과와 상관없이 `if_log`에 남긴다(Agent = 서명·형식, ERP = 업무 반영, 경고는 `warn_detail`).

순서 거르기(연동 계약 6절 "순서")는 받는 처리가 한다. 순번을 들고 있는 행이 있으면 `accept_seq(현재, 받은 값)`으로 거른다.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock
from .. import context as ctxmod
from ..codes import code
from ..db.engine import bind_session
from ..errors import AppError
from ..settings import logical_env_int
from ..system import cfg
from . import accounts
from .iflog import body_for_log, payload_grade, result_value, unknown_grade, write_if_log
from .signing import H_ACCOUNT, H_REQUEST_ID, SignatureError, verify_request

log = logging.getLogger("plant.inbound")

DEFAULT_MAX_BODY_BYTES = 1_048_576  # 수신 본문 상한 1MB. 환경설정 `if_max_body_bytes`로 바꾼다
AUTH_FAILED_MESSAGE = "인증에 실패했습니다."  # 서명 전 실패는 모두 같은 문구(계정·인터페이스 존재를 알리지 않는다)


@dataclass
class InboundRequest:
    session: Session
    if_no: str
    account_id: str
    request_id: str
    payload: Any
    path_params: dict[str, str] = field(default_factory=dict)
    query: dict[str, str] = field(default_factory=dict)
    client_ip: str | None = None
    reprocessing: bool = False  # 보류됐다가 다시 처리되는 중이면 True(이때 account_id는 처음 보낸 계정)


@dataclass
class InboundResult:
    processed: int = 0
    skipped: int = 0
    held: int = 0
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    if_key: str | None = None
    sec_grade: Any = None
    extra: dict = field(default_factory=dict)
    # 자료를 돌려주는 조회(IF-AI-01·02·03 등, 연동 계약 6절 "응답"의 예외): 주면 응답 본문이 이것 그대로다
    # (`{result, processed, …}`를 붙이지 않는다). 연동 키·등급은 위 칸으로 기록에 남는다.
    data: Any = None

    def body(self) -> Any:
        if self.data is not None:
            return self.data
        return {"result": "ok", "processed": self.processed, "skipped": self.skipped, "held": self.held,
                "errors": self.errors, "warnings": self.warnings, **self.extra}


@dataclass
class HoldInbound(Exception):
    reason: str
    if_key: str | None = None


def hold_inbound(reason: str, if_key: str | None = None) -> HoldInbound:
    return HoldInbound(reason, if_key)


def accept_seq(current: int | None, incoming: int | None) -> bool:
    """이미 처리한 순번보다 작거나 같은 것은 무시한다(연동 계약 6절 "순서")."""
    if incoming is None:
        return True
    return incoming > (current or 0)


@dataclass
class Endpoint:
    if_no: str  # 대표 번호(첫 번째)
    path: str
    method: str
    fn: Callable[[InboundRequest], Any]
    key_of: Callable[[Any], str | None] | None = None
    if_nos: tuple[str, ...] = ()


ENDPOINTS: dict[tuple[str, str], Endpoint] = {}
BY_IF: dict[str, Endpoint] = {}


def if_endpoint(if_no: str | tuple[str, ...], path: str, *, method: str = "POST",
                key_of: Callable[[Any], str | None] | None = None):
    """연동 수신 장식자. `path`는 `/if/v1` 뒤의 경로(예 `/gw/approval-events`).

    `if_no`에 여러 번호를 주면(예 파일 조회 `("IF-GW-02", "IF-MES-09")`) 계정의 허용인터페이스에 든 첫 번호로
    받고 기록한다. 받는 처리는 `req.if_no`로 어느 쪽인지 안다.
    `key_of(payload)`: 기록과 보류에 쓸 연동 키. 받는 처리가 `InboundResult.if_key`로 줘도 된다.
    경로 변수가 있고 키가 없으면 경로 변수 값이 연동 키다.
    """
    nos = (if_no,) if isinstance(if_no, str) else tuple(if_no)

    def deco(fn):
        ep = Endpoint(nos[0], path, method.upper(), fn, key_of, nos)
        ENDPOINTS[(ep.method, path)] = ep
        for n in nos:
            BY_IF.setdefault(n, ep)
        return fn

    return deco


def _err(status: int, code_: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"result": "error", "code": code_, "message": message, "processed": 0, "skipped": 0, "held": 0,
                 "errors": [message], "warnings": []},
    )


def _already_received(s: Session, account_id: str, request_id: str) -> bool:
    b = cfg().b("if_log")
    q = (
        select(b.model)
        .where(b.col("account_id") == account_id)
        .where(b.col("request_id") == request_id)
        .where(b.col("direction") == accounts.direction_code("받음"))
        # 서명이 맞아 받아들인 요청만 센다(서명 오류로 거절한 요청 ID로 다시 보내는 것은 막지 않는다)
        .where(b.col("agent_result") == result_value("성공"))
        .limit(1)
    )
    return s.scalars(q).first() is not None


def build_if_router(prefix: str = "/if/v1") -> APIRouter:
    r = APIRouter(prefix=prefix, tags=["if"])
    for (method, path), ep in sorted(ENDPOINTS.items()):
        r.add_api_route(path, _make_handler(ep), methods=[method], summary=f"{'·'.join(ep.if_nos or (ep.if_no,))} 수신",
                        include_in_schema=True)
    return r


def _max_body_bytes() -> int:
    try:
        v = logical_env_int("if_max_body_bytes", DEFAULT_MAX_BODY_BYTES)
    except Exception:  # 환경설정을 못 읽어도 상한은 지킨다
        return DEFAULT_MAX_BODY_BYTES
    return v if v > 0 else DEFAULT_MAX_BODY_BYTES


def _too_large(ep: Endpoint, request: Request, limit: int) -> JSONResponse:
    msg = f"본문이 너무 큽니다(최대 {limit}바이트)."
    write_if_log(own_session=True, direction=accounts.direction_code("받음"), if_no=ep.if_no,
                 request_id=request.headers.get(H_REQUEST_ID, "")[:36] or None,
                 account_id=request.headers.get(H_ACCOUNT, "")[:50] or None, started_at=clock.now_ms(),
                 client_ip=request.client.host if request.client else None, http_status=413,
                 agent_result=result_value("실패"), agent_detail=msg, body=None, body_is_summary=False)
    return _err(413, "payload_too_large", msg)


async def read_body_limited(request: Request, limit: int) -> bytes | None:
    """본문을 상한까지만 읽는다. 넘으면 `None`(413으로 답한다). Content-Length가 없거나 거짓이어도 읽다가 끊는다.
    MES·그룹웨어의 자체 수신 장치도 같은 상한을 쓴다(연동 계약 6절 "인증")."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        return None
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _make_handler(ep: Endpoint):
    async def handler(request: Request):
        limit = _max_body_bytes()
        raw = await read_body_limited(request, limit)
        if raw is None:
            return _too_large(ep, request, limit)
        return _handle(ep, request, raw)

    return handler


def _handle(ep: Endpoint, request: Request, raw: bytes):
    c = cfg()
    started = clock.now_ms()
    account_id = request.headers.get(H_ACCOUNT, "")
    request_id = request.headers.get(H_REQUEST_ID, "")
    client_ip = request.client.host if request.client else None
    recv = accounts.direction_code("받음")
    base_log = dict(direction=recv, if_no=ep.if_no, request_id=request_id[:36] or None, account_id=account_id[:50] or None,
                    started_at=started, client_ip=client_ip)
    try:
        payload = json.loads(raw.decode("utf-8")) if raw else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        payload = None
    key = ep.key_of(payload) if (ep.key_of and payload is not None) else None
    if key is None and request.path_params:
        key = "|".join(str(v) for v in request.path_params.values())
    if_no = ep.if_no

    with c.database.session() as s:
        acct = accounts.find_account(s, account_id, "받음") if account_id else None
        if acct is not None:
            base_log["peer_system"] = c.b("if_account").get(acct, "peer_system")
        reason = None
        shown = None  # 상대에게 돌려줄 문구(없으면 reason). 서명 전 실패는 모두 같은 문구다
        status = 401
        allowed: list[str] = []
        if acct is None or not accounts.is_usable(acct):
            reason = "연동 계정이 없거나 쓸 수 없습니다."
        else:
            # 서명을 먼저 확인한다: 서명이 맞아야 허용 인터페이스를 따지고, 그 전의 실패는 모두 같은 401이다.
            try:
                verify_request(request, raw, accounts.sign_keys_for_verify(acct),
                               skew_sec=logical_env_int("if_sign_skew_sec", 300, session=s))
            except SignatureError as e:
                reason = e.reason
            except Exception:  # 복호 오류 등: 서버 로그에만 원문을 남기고 서명 실패로 닫는다
                log.exception("연동 서명 키를 읽지 못했습니다: %s", account_id)
                reason = "서명 키를 읽을 수 없습니다."
            else:
                allowed = [n for n in (ep.if_nos or (ep.if_no,)) if n in accounts.allowed_ifs(acct)]
                if not allowed:
                    reason, status = f"이 계정은 {ep.if_no}를 부를 수 없습니다.", 403
        if reason is not None and status == 401:
            shown = AUTH_FAILED_MESSAGE
        if reason is None:
            if_no = allowed[0]
            base_log["if_no"] = if_no
        if reason is None and _already_received(s, account_id, request_id):
            reason, status = "같은 요청 ID를 이미 받았습니다.", 409
        if reason is None and raw and payload is None and ep.method != "GET":
            reason, status = "본문이 JSON이 아닙니다.", 400
        if reason is None:
            c.b("if_account").set(acct, "last_used_at", clock.now())
    if reason is not None:
        # 거절 기록은 위 세션을 닫은 뒤 쓴다: 그 세션은 옛 키 정리(`sign_keys_for_verify`)를 autoflush로 이미 DB에 썼을 수 있고,
        # 그 쓰기가 열린 채로 다른 세션이 쓰면 SQLite 파일 DB에서 `database is locked`가 난다.
        write_if_log(own_session=True, if_key=key, http_status=status, agent_result=result_value("실패"),
                     agent_detail=reason, body=None, body_is_summary=False, **base_log)
        code_ = "duplicate_request" if status == 409 else ("forbidden" if status == 403 else "unauthenticated")
        if status == 400:
            code_ = "invalid"
        return _err(status, code_, shown or reason)

    # 받는 처리: 트랜잭션 하나
    req_ctx = ctxmod.RunContext(user_seq=None, actor_kind="if", actor_label=f"연동:{account_id}", client_ip=client_ip)
    result: InboundResult | None = None
    response: Response | None = None
    erp_result, erp_detail, warn, held_reason = "성공", None, None, None
    http_status = 200
    # 등급은 처리에 들어가기 전에 본문에서 읽어 둔다. 보류·거절·오류로 끝나도 대외비 이상 본문이 기록에 남지 않게.
    pre_grade = payload_grade(payload)
    sec_grade: Any = pre_grade
    try:
        with ctxmod.use(req_ctx), c.database.session() as s:
            req = InboundRequest(session=s, if_no=if_no, account_id=account_id, request_id=request_id,
                                 payload=payload, path_params=dict(request.path_params),
                                 query=dict(request.query_params), client_ip=client_ip)
            try:
                out = ep.fn(req)
            except HoldInbound as h:
                out = h
            if isinstance(out, HoldInbound):
                key = out.if_key or key
                held_reason = out.reason
                from .outbox import enqueue

                held_row = enqueue(if_no, key or request_id, payload, session=s, direction="받음", state="보류",
                                   hold_reason=out.reason[:200],
                                   sec_grade=c.grade_of_level(pre_grade) if pre_grade else None)
                ob = c.b("outbox")
                if ob.has("hold_account"):  # 다시 처리할 때 그 계정이 아직 쓸 수 있는지 보려고 적어 둔다
                    ob.set(held_row, "hold_account", account_id[:50])
                if ob.has("hold_route"):  # 다시 처리할 때 받았던 주소로 돌려보내려고 적어 둔다
                    ob.set(held_row, "hold_route", json.dumps(
                        {"m": ep.method, "p": ep.path, "pp": dict(request.path_params)}, ensure_ascii=False))
                result = InboundResult(held=1, if_key=key)
            elif isinstance(out, Response):
                response = out
                result = InboundResult(processed=1)
            elif isinstance(out, InboundResult):
                result = out
            elif isinstance(out, dict):
                result = InboundResult(processed=out.get("processed", 1), extra=out)
            else:
                result = InboundResult(processed=1)
            key = result.if_key or key
            rg = result.sec_grade
            if isinstance(rg, int) and not isinstance(rg, bool):
                sec_grade = max(pre_grade, rg)  # 처리 결과가 더 높은 등급을 주면 그것을 쓴다
            elif rg is not None and c.is_secret(rg):
                sec_grade = unknown_grade()
            if result.warnings:
                erp_result = "경고"
                warn = "; ".join(result.warnings)
            if held_reason:
                erp_detail = f"보류: {held_reason}"
    except AppError as e:
        http_status = e.status
        erp_result, erp_detail = "실패", e.message
        response = JSONResponse(status_code=e.status, content={"result": "error", **e.body(), "processed": 0,
                                                              "skipped": 0, "held": 0,
                                                              "errors": list(e.details) if e.details else [e.message],
                                                              "warnings": []})
    except Exception as e:  # 받는 처리의 버그: 500으로 답하면 상대가 재시도한다
        http_status = 500
        # 예외 원문(SQL·값이 들어 있을 수 있다)은 서버 로그로만 보내고 기록에는 종류와 일반 문구만 남긴다.
        log.exception("연동 수신 처리 오류: %s %s", if_no, key)
        erp_result, erp_detail = "실패", f"{type(e).__name__}: 처리 중 오류가 났습니다(서버 로그 참고)."
        response = _err(500, "error", "처리 중 오류가 났습니다.")
    body_text, summarized = body_for_log(if_no, key, payload, sec_grade)
    if response is not None and http_status == 200 and not isinstance(response, JSONResponse):
        body_text, summarized = f"(파일 응답) {request.url.path}", False
    write_if_log(own_session=True, if_key=key, http_status=http_status, agent_result=result_value("성공"),
                 agent_detail="서명 확인", erp_result=result_value(erp_result), erp_detail=erp_detail,
                 warn_detail=warn, body=body_text, body_is_summary=summarized, **base_log)
    if response is not None:
        return response
    return JSONResponse(status_code=200, content=result.body() if result else InboundResult().body())


def process_held(s: Session, row: Any) -> str:
    """보류됐다가 대기로 돌아온 받은 건을 다시 처리한다. 'success' | 'held' | 'failed'."""
    from .outbox import state_code

    b = cfg().b("outbox")
    if_no = b.get(row, "if_no")
    ep = BY_IF.get(if_no)
    path_params: dict[str, str] = {}
    if b.has("hold_route") and b.get(row, "hold_route"):
        try:
            route = json.loads(b.get(row, "hold_route"))
            found = ENDPOINTS.get((route["m"], route["p"]))
        except (ValueError, KeyError, TypeError):
            found = None
        if found is not None:
            ep, path_params = found, {k: str(v) for k, v in (route.get("pp") or {}).items()}
    payload = json.loads(b.get(row, "payload") or "null")
    if ep is None:
        b.set(row, "state", state_code("실패"))
        b.set(row, "last_error", f"받는 처리가 등록되지 않았습니다: {if_no}")
        return "failed"
    started = clock.now_ms()
    # 처음 보낸 계정: 그 계정이 아직 쓸 수 있고 이 인터페이스가 허용돼 있어야 반영한다(키 폐기·계정 중지가 보류 건에도 듣는다).
    acct_id: str | None = None
    actor_label = "보류 재처리"
    if b.has("hold_account"):
        acct_id = b.get(row, "hold_account")
        acct = accounts.find_account(s, acct_id, "받음") if acct_id else None
        if acct is None or not accounts.is_usable(acct) or if_no not in accounts.allowed_ifs(acct):
            reason = "계정 사용 불가: 보낸 연동 계정이 없거나 쓸 수 없거나 이 인터페이스가 허용되지 않습니다."
            if acct_id:
                reason += f" ({acct_id})"
            b.set(row, "state", state_code("실패"))
            b.set(row, "last_error", reason[:1000])
            write_if_log(session=s, direction=accounts.direction_code("받음"), if_no=if_no, if_key=b.get(row, "if_key"),
                         outbox_seq=b.get(row, "outbox_seq"), started_at=started, account_id=acct_id,
                         agent_result=result_value("실패"), agent_detail="보류 재처리", erp_result=result_value("실패"),
                         erp_detail=reason)
            return "failed"
        actor_label = f"연동:{acct_id}(재처리)"
    try:
        with s.begin_nested(), bind_session(s), ctxmod.use(user_seq=None, actor_kind="if", actor_label=actor_label):
            out = ep.fn(InboundRequest(session=s, if_no=if_no, account_id=acct_id or "(재처리)", request_id="",
                                       payload=payload, path_params=path_params, reprocessing=True))
            if isinstance(out, HoldInbound):
                raise out
    except HoldInbound as h:
        b.set(row, "state", state_code("보류"))
        b.set(row, "hold_reason", h.reason[:200])
        return "held"
    except AppError as e:
        b.set(row, "state", state_code("실패"))
        b.set(row, "last_error", e.message[:1000])
        write_if_log(session=s, direction=accounts.direction_code("받음"), if_no=if_no, if_key=b.get(row, "if_key"),
                     outbox_seq=b.get(row, "outbox_seq"), started_at=started, account_id=acct_id, agent_result=result_value("성공"),
                     agent_detail="보류 재처리", erp_result=result_value("실패"), erp_detail=e.message)
        return "failed"
    warn = "; ".join(out.warnings) if isinstance(out, InboundResult) and out.warnings else None
    b.set(row, "state", state_code("성공"))
    b.set(row, "done_at", clock.now())
    b.set(row, "hold_reason", None)
    write_if_log(session=s, direction=accounts.direction_code("받음"), if_no=if_no, if_key=b.get(row, "if_key"),
                 outbox_seq=b.get(row, "outbox_seq"), started_at=started, account_id=acct_id, agent_result=result_value("성공"),
                 agent_detail="보류 재처리", erp_result=result_value("경고" if warn else "성공"), warn_detail=warn)
    return "success"


__all__ = [
    "InboundRequest", "InboundResult", "HoldInbound", "hold_inbound", "accept_seq", "if_endpoint",
    "build_if_router", "process_held", "ENDPOINTS", "BY_IF", "code",
]
