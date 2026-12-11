"""연동 수신 장치 `@if_endpoint` (그룹웨어 01 7.13절, 4.6절, 9.1절, 9.3절).

공용 `plant_common.integration.inbound`는 받음 계정의 서명 키를 `key_enc`에서 읽고 동기 호출·비밀 응답·호출방식·응답 요약을
모른다. 그룹웨어 것을 따로 만든다(공용은 고치지 않는다). 등록한 주소는 `/if/v1` 아래의 한 라우터(`build_gw_if_router`)가
요청 때 찾아 처리하므로 앱을 만든 뒤에 등록한 주소(시험)도 받는다.

```python
@if_endpoint("IF-GW-04", "/gw/approval-results")                      # 대기열 수신
def receive_result(req: InboundRequest) -> InboundResult:
    if not if_seq_ok("IF-GW-04", req.payload["appr_doc_id"], req.payload["reply_serl"]):
        return InboundResult(skipped=1)
    ...
    return InboundResult(processed=1, warnings=["…"])                  # 경고가 있으면 기록에 경고

@if_endpoint("IF-GW-02", "/gw/drafts", sync=True, secret_response=True)  # 동기 + 비밀 응답
def receive_draft(req: InboundRequest) -> dict:                        # 응답 본문 그대로. 업무 거절은 AppError(422·409)
    return {"draft_no": …, "compose_url": …}
```

받는 처리가 부르는 쪽이 주는 값은 `InboundRequest`(공용과 같은 모양)이다. 돌려주는 값:

| | 대기열 수신(`sync=False`) | 동기(`sync=True`) |
|---|---|---|
| `InboundResult` | 응답 `{result: ok, processed, skipped, held, errors, warnings}` | 같다(보통 쓰지 않는다) |
| `dict` | 응답 본문에 합친다 | 응답 본문 그대로 |
| `SyncResult(body, status, sec_grade, if_key, log_detail)` | — | 응답 본문·상태 그대로, 기록 보조 값 |
| `hold_inbound(사유, rows)` | 200으로 받고 대기열에 `받음`·`보류`로 남김 | 못 쓴다(500과 오류 기록) |
| `AppError`(`Invalid` 422, `Conflict` 409 …) | 그 상태로 답하고 롤백, `if_log` 실패 | 같다 |

검사 순서(7.13절 "받는 순서", 연동 계약 6절 "인증" 2026-12-11): 본문 상한(`if.max_body_bytes`, 기본 1MB) 413 → 계정(받음, 사용, 유효기간,
키 상태)·시각 차(`if.sig_skew_sec`)·서명 v2(메서드·경로·쿼리·본문, 지금 키와 겹침 안의 옛 키) 401 → 허용 인터페이스 403 → 같은 (계정, 요청ID)
409 → 본문 JSON 400 → 받는 처리 → `if_log`. 서명까지의 실패는 모두 같은 401·같은 문구이고(계정 존재·허용 인터페이스를 알리지 않는다)
사유는 연동 기록에만 남는다. 같은 요청ID를 대기열 수신이 다시 받으면 처리하지 않고
앞의 응답을 그대로 돌려준다(기록의 처리 건수·경고에서 다시 만든다). 동기 호출은 앞의 응답을 저장하지 않으므로 409
`duplicate_request`다. `secret_response`는 늘 409.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.codes import code
from plant_common.errors import AppError
from plant_common.integration import InboundRequest, InboundResult
from plant_common.integration.iflog import body_for_log
from plant_common.integration.inbound import AUTH_FAILED_MESSAGE, DEFAULT_MAX_BODY_BYTES, read_body_limited
from plant_common.integration.signing import H_ACCOUNT, H_REQUEST_ID, SignatureError, verify_request
from plant_common.system import cfg

from ..sy.services import env_int
from . import keys
from .models import IfAccount, IfLog, IfOutbox

log = logging.getLogger("gw.ifm.inbound")

SECRET_RESP_KEYS = {"compose_url", "token", "auth_key", "password"}


@dataclass
class HoldInbound(Exception):
    """받는 처리가 지금 반영할 수 없을 때(7.5절 부모 대기). `return hold_inbound(…)`로도 `raise`로도 쓴다."""

    reason: str
    rows: int | None = None
    if_key: str | None = None


def hold_inbound(reason: str, rows: int | None = None, *, if_key: str | None = None) -> HoldInbound:
    return HoldInbound(reason, rows, if_key)


@dataclass
class SyncResult:
    """동기 호출 응답. `body`가 응답 본문 그대로이고 나머지는 기록 보조 값이다."""

    body: dict
    status: int = 200
    sec_grade: Any = None
    if_key: str | None = None
    log_detail: str | None = None  # `if_log.gw_detail`에 덧붙인다(예: IF-GW-05의 조회자 사번)


@dataclass
class GwEndpoint:
    if_no: str
    path: str
    method: str
    fn: Callable[[InboundRequest], Any]
    sync: bool
    secret_response: bool
    key_of: Callable[[Any], str | None] | None
    regex: re.Pattern = field(repr=False, default=None)  # type: ignore[assignment]


ENDPOINTS: dict[tuple[str, str], GwEndpoint] = {}
_VAR = re.compile(r"\{(\w+)\}")


def _compile(path: str) -> re.Pattern:
    out, last = "", 0
    for m in _VAR.finditer(path):
        out += re.escape(path[last:m.start()]) + f"(?P<{m.group(1)}>[^/]+)"
        last = m.end()
    return re.compile("^" + out + re.escape(path[last:]) + "$")


def if_endpoint(if_no: str, path: str, method: str = "POST", sync: bool = False, secret_response: bool = False, *,
                key_of: Callable[[Any], str | None] | None = None):
    """연동 수신 장식자. `path`는 `/if/v1` 뒤의 경로(예 `/gw/org/{bundle}`). 경로 변수는 `req.path_params`로 온다.

    `key_of(payload)`: 기록에 남길 연동 키. 받는 처리가 `InboundResult.if_key`·`SyncResult.if_key`로 줘도 되고,
    둘 다 없고 경로 변수가 있으면 경로 변수 값이 연동 키다.
    """
    if secret_response and not sync:
        raise ValueError("secret_response는 sync=True인 동기 호출에서만 씁니다(7.13절).")
    if not path.startswith("/"):
        raise ValueError("path는 /로 시작해야 합니다.")
    meth = method.upper()

    def deco(fn):
        ENDPOINTS[(meth, path)] = GwEndpoint(if_no, path, meth, fn, sync, secret_response, key_of, _compile(path))
        return fn

    return deco


def _match(method: str, path: str) -> tuple[GwEndpoint | None, dict[str, str], bool]:
    """(엔드포인트, 경로 변수, 주소는 있는데 방식이 다른가)."""
    path_hit = False
    for (m, _), ep in ENDPOINTS.items():
        mt = ep.regex.match(path)
        if mt is None:
            continue
        if m == method:
            return ep, mt.groupdict(), False
        path_hit = True
    return None, {}, path_hit


def endpoint_for(if_no: str, path: str | None = None) -> tuple[GwEndpoint | None, dict[str, str]]:
    """보류 재처리용: 저장한 경로로 찾고, 없으면 인터페이스 번호로 찾는다."""
    if path:
        ep, params, _ = _match("POST", path)
        if ep is not None:
            return ep, params
    for ep in ENDPOINTS.values():
        if ep.if_no == if_no:
            return ep, {}
    return None, {}


def build_gw_if_router(prefix: str = "/if/v1") -> APIRouter:
    r = APIRouter(prefix=prefix, tags=["if"])

    async def handler(rest: str, request: Request):
        limit = _max_body_bytes()
        raw = await read_body_limited(request, limit)  # 본문 상한을 넘으면 413(연동 계약 6절 "인증")
        if raw is None:
            return _too_large(request, "/" + rest, limit)
        return _handle(request, "/" + rest, raw)

    r.add_api_route("/{rest:path}", handler, methods=["GET", "POST", "PUT", "DELETE"], include_in_schema=False)
    return r


def _max_body_bytes() -> int:
    """수신 본문 상한(환경설정 `if.max_body_bytes`, 기본 1MB). 설정을 못 읽어도 상한은 지킨다."""
    try:
        with cfg().database.session() as s:
            v = env_int("if.max_body_bytes", DEFAULT_MAX_BODY_BYTES, session=s)
    except Exception:  # noqa: BLE001
        return DEFAULT_MAX_BODY_BYTES
    return v if v > 0 else DEFAULT_MAX_BODY_BYTES


def _too_large(request: Request, path: str, limit: int) -> JSONResponse:
    ep, _, _ = _match(request.method.upper(), path)
    msg = f"본문이 너무 큽니다(최대 {limit}바이트)."
    if ep is not None:
        _write_log(direction=code("1515", "받음"), call_kind=code("1518", "동기" if ep.sync else "대기열"), if_no=ep.if_no,
                   request_id=request.headers.get(H_REQUEST_ID, "")[:36] or None,
                   account_id=request.headers.get(H_ACCOUNT, "")[:50] or None, started_at=clock.now_ms(),
                   client_ip=request.client.host if request.client else None, http_status=413,
                   agent_result=_result("실패"), agent_detail=msg, body=None, body_is_summary=False)
    return _err(413, "payload_too_large", msg)


def _err(status: int, code_: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"result": "error", "code": code_, "message": message, "processed": 0,
                                                     "skipped": 0, "held": 0, "errors": [message], "warnings": []})


def _result(name: str) -> str:
    return code("1517", name)


def _write_log(**f: Any) -> None:
    """연동 기록. 받는 처리가 롤백돼도 남아야 하므로 별도 세션에서 쓴다."""
    ended = clock.now_ms()
    started = f["started_at"]
    f.setdefault("ended_at", ended)
    f.setdefault("elapsed_ms", int((f["ended_at"] - started).total_seconds() * 1000))
    for k in ("agent_detail", "gw_detail", "warn_detail", "resp_summary"):
        if f.get(k):
            f[k] = str(f[k])[:1000]
    row = IfLog(**f)
    row.created_at = clock.now()
    with cfg().database.session() as s:
        s.add(row)


def sync_summary(body: Any, status: int) -> str:
    """동기 응답 요약(7.13절). 작성 화면 주소는 SHA-256 앞 12자와 유효 시각만 남기고 일회용 토큰 같은 값은 뺀다."""
    out: dict[str, Any] = {"status": status}
    if isinstance(body, dict):
        for k, v in body.items():
            if k == "compose_url":
                out["compose_url_sha12"] = hashlib.sha256(str(v).encode("utf-8")).hexdigest()[:12]
            elif k in SECRET_RESP_KEYS:
                continue
            elif isinstance(v, (list, tuple)):
                out[k] = f"[{len(v)}건]"
            elif isinstance(v, dict):
                out[k] = "{…}"
            elif v is None or isinstance(v, (bool, int, float)):
                out[k] = v
            else:
                out[k] = str(v)[:60]
    else:
        out["bytes"] = len(str(body))
    return json.dumps(out, ensure_ascii=False, default=str)[:1000]


def _replay(first: IfLog) -> JSONResponse:
    """같은 요청ID를 대기열 수신이 다시 받았을 때: 처음 응답을 기록에서 다시 만들어 그대로 돌려준다."""
    status = int(first.http_status or 200)
    if status == 200:
        warns = [w for w in (first.warn_detail or "").split("; ") if w]
        return JSONResponse(status_code=200, content={"result": "ok", "processed": first.processed_count,
                                                      "skipped": first.skipped_count, "held": first.held_count,
                                                      "errors": [], "warnings": warns})
    msg = first.gw_detail or "처리하지 못했습니다."
    return _err(status, "conflict" if status == 409 else "invalid", msg)


def _check(s: Session, ep: GwEndpoint, request: Request, raw: bytes, account_id: str, request_id: str):
    """검사. 거절이면 (상태, 코드, 문구), 통과면 (None, 계정)."""
    a = s.scalars(select(IfAccount).where(IfAccount.account_id == account_id,
                                          IfAccount.direction == code("1515", "받음"))).first() if account_id else None
    why = keys.unusable_reason(a)
    if why:
        return (401, "unauthenticated", why), None
    # 서명을 먼저 본다: 서명이 맞아야 허용 인터페이스를 따진다(서명 전 실패는 모두 같은 401, 연동 계약 6절 "인증")
    try:
        verify_request(request, raw, keys.sign_keys_for_verify(a), skew_sec=env_int("if.sig_skew_sec", 300, session=s))
    except SignatureError as e:
        return (401, "unauthenticated", e.reason), None
    if ep.if_no not in {x.strip() for x in (a.allowed_if or "").replace(";", ",").split(",") if x.strip()}:
        return (403, "forbidden", f"이 계정은 {ep.if_no}를 부를 수 없습니다."), None
    return None, a


def _first_received(s: Session, account_id: str, request_id: str) -> IfLog | None:
    """서명이 맞아 받아들인 같은 (계정, 요청ID)의 처음 기록. 서명 오류로 거절한 요청ID로 다시 보내는 것은 막지 않는다."""
    return s.scalars(select(IfLog).where(IfLog.account_id == account_id, IfLog.request_id == request_id,
                                         IfLog.direction == code("1515", "받음"),
                                         IfLog.agent_result == _result("성공")).order_by(IfLog.log_seq).limit(1)).first()


def _handle(request: Request, path: str, raw: bytes):
    started = clock.now_ms()
    ep, path_params, wrong_method = _match(request.method.upper(), path)
    if ep is None:
        return _err(405 if wrong_method else 404, "not_found", "연동 주소가 없습니다.")
    c = cfg()
    account_id = request.headers.get(H_ACCOUNT, "")
    request_id = request.headers.get(H_REQUEST_ID, "")
    client_ip = request.client.host if request.client else None
    base = dict(direction=code("1515", "받음"), call_kind=code("1518", "동기" if ep.sync else "대기열"), if_no=ep.if_no,
                request_id=request_id[:36] or None, account_id=account_id[:50] or None, started_at=started,
                client_ip=client_ip)
    try:
        payload = json.loads(raw.decode("utf-8")) if raw else None
        bad_json = False
    except (UnicodeDecodeError, json.JSONDecodeError):
        payload, bad_json = None, True
    query = dict(request.query_params)
    key = ep.key_of(payload) if (ep.key_of and payload is not None) else None
    if key is None and path_params:
        key = "|".join(str(v) for v in path_params.values())

    replay: JSONResponse | None = None
    rejected = None
    with c.database.session() as s:
        rejected, acct = _check(s, ep, request, raw, account_id, request_id)
        if rejected is None:
            first = _first_received(s, account_id, request_id)
            if first is not None:
                if ep.sync or ep.secret_response:
                    rejected = (409, "duplicate_request", "같은 요청 ID를 이미 받았습니다. 새 요청 ID로 다시 보내십시오.")
                else:
                    replay = _replay(first)
            elif bad_json and ep.method != "GET":
                rejected = (400, "invalid", "본문이 JSON이 아닙니다.")
        if rejected is None:
            acct.last_used_at = clock.now()
    if rejected is not None:
        status, code_, msg = rejected
        _write_log(if_key=key, http_status=status, agent_result=_result("실패"), agent_detail=msg, body=None,
                   body_is_summary=False, **base)
        return _err(status, code_, AUTH_FAILED_MESSAGE if status == 401 else msg)  # 사유는 기록에만
    if replay is not None:
        _write_log(if_key=key, http_status=replay.status_code, agent_result=_result("경고"),
                   agent_detail="같은 요청 ID를 다시 받아 앞의 응답을 그대로 돌려줬습니다.", body=None,
                   body_is_summary=False, **base)
        return replay

    # ---- 받는 처리: 트랜잭션 하나
    run_ctx = ctxmod.RunContext(user_seq=None, actor_kind="if", actor_label=f"연동:{account_id}", client_ip=client_ip)
    http_status, gw_result, gw_detail, warn = 200, "성공", None, None
    counts = {"processed": 0, "skipped": 0, "held": 0, "error": 0}
    resp: Response | None = None
    sec_grade, resp_summary, held_reason = None, None, None
    try:
        with ctxmod.use(run_ctx), c.database.session() as s:
            req = InboundRequest(session=s, if_no=ep.if_no, account_id=account_id, request_id=request_id, payload=payload,
                                 path_params=path_params, query=query, client_ip=client_ip)
            try:
                out = ep.fn(req)
            except HoldInbound as h:
                out = h
            if isinstance(out, HoldInbound):
                if ep.sync:
                    raise RuntimeError("동기 호출은 hold_inbound를 쓸 수 없습니다(지금 답해야 합니다).")
                key = out.if_key or key
                held_reason = out.reason
                store_hold(s, ep, key or request_id, payload, out, request_id, path, account_id=account_id)
                counts["held"] = out.rows if out.rows else 1
                gw_detail = f"보류: {out.reason}"
                resp = JSONResponse(status_code=200, content={"result": "ok", "processed": 0, "skipped": 0,
                                                              "held": counts["held"], "errors": [], "warnings": []})
            elif ep.sync:
                body, http_status, extra = _sync_body(out)
                sec_grade, key = extra.get("sec_grade"), extra.get("if_key") or key
                resp_summary = sync_summary(body, http_status)
                gw_detail = f"응답 {http_status}" + (f" {extra['log_detail']}" if extra.get("log_detail") else "")
                resp = out if isinstance(out, Response) else JSONResponse(status_code=http_status, content=body)
                w = body.get("warnings") if isinstance(body, dict) else None
                if w:
                    gw_result, warn = "경고", "; ".join(str(x) for x in w)
            else:
                if isinstance(out, Response):
                    resp = out
                    counts["processed"] = 1
                else:
                    r = out if isinstance(out, InboundResult) else InboundResult(processed=1, extra=out if isinstance(out, dict) else {})
                    counts.update(processed=r.processed, skipped=r.skipped, held=r.held, error=len(r.errors))
                    key, sec_grade = r.if_key or key, r.sec_grade
                    if r.warnings:
                        gw_result, warn = "경고", "; ".join(r.warnings)
                    resp = JSONResponse(status_code=200, content=r.body())
    except AppError as e:
        http_status, gw_result, gw_detail = e.status, "실패", e.message
        counts["error"] = 1
        resp = JSONResponse(status_code=e.status, content={"result": "error", **e.body(), "processed": 0, "skipped": 0,
                                                           "held": 0, "errors": [e.message], "warnings": []})
    except Exception as e:  # 받는 처리의 버그: 500으로 답하면 상대가 재시도한다
        log.exception("연동 수신 처리 오류: %s", ep.if_no)
        http_status, gw_result, gw_detail = 500, "실패", f"{type(e).__name__}: {e}"
        counts["error"] = 1
        resp = _err(500, "error", "처리 중 오류가 났습니다.")
    log_payload = payload if payload is not None else (query or None)
    body_text, summarized = (None, False) if log_payload is None else body_for_log(ep.if_no, key, log_payload, sec_grade)
    _write_log(if_key=key[:100] if key else None, http_status=http_status, agent_result=_result("성공"),
               agent_detail="서명 확인", gw_result=_result(gw_result), gw_detail=gw_detail, processed_count=counts["processed"],
               skipped_count=counts["skipped"], held_count=counts["held"], error_count=counts["error"], warn_detail=warn,
               body=body_text, body_is_summary=summarized, resp_summary=resp_summary, **base)
    return resp


def _sync_body(out: Any) -> tuple[dict, int, dict]:
    """동기 처리의 돌려준 값 → (응답 본문, 상태, 기록 보조 값)."""
    if isinstance(out, SyncResult):
        return out.body, out.status, {"sec_grade": out.sec_grade, "if_key": out.if_key, "log_detail": out.log_detail}
    if isinstance(out, JSONResponse):
        try:
            body = json.loads(out.body.decode("utf-8"))
        except ValueError:
            body = {}
        return body, out.status_code, {}
    if isinstance(out, InboundResult):
        return out.body(), 200, {"sec_grade": out.sec_grade, "if_key": out.if_key}
    if isinstance(out, tuple) and len(out) == 2 and isinstance(out[0], int):
        return out[1], out[0], {}
    if isinstance(out, dict):
        return out, 200, {}
    if out is None:
        return {"result": "ok"}, 200, {}
    raise TypeError(f"동기 호출이 돌려준 값을 응답으로 바꿀 수 없습니다: {type(out).__name__}")


# ================================================================ 보류와 재처리 (7.13절 "보류")


def store_hold(s: Session, ep: GwEndpoint, if_key: str, payload: Any, hold: HoldInbound, request_id: str, path: str,
               account_id: str | None = None) -> IfOutbox:
    """받는 처리가 보류를 돌려준 건을 대기열에 `받음`·`보류`로 남긴다. 같은 연동 키의 옛 보류·대기 건은 새 건으로 대체한다.
    `account_id`(보낸 연동 계정)는 `hold_account`에 적어 재처리 때 그 계정이 아직 쓸 수 있는지 다시 본다."""
    recv, now = code("1515", "받음"), clock.now()
    for old in s.scalars(select(IfOutbox).where(IfOutbox.direction == recv, IfOutbox.if_no == ep.if_no,
                                                IfOutbox.if_key == str(if_key)[:100],
                                                IfOutbox.state.in_([code("1514", "보류"), code("1514", "대기")]))):
        old.state = code("1514", "취소")
        old.last_error = "같은 연동 키의 새 건으로 대체"
    row = IfOutbox(direction=recv, if_no=ep.if_no, if_key=str(if_key)[:100], method=ep.method, path=path,
                   payload=json.dumps(payload, ensure_ascii=False, default=str), request_id=request_id[:36] or None,
                   state=code("1514", "보류"), hold_reason=hold.reason[:200], held_rows=hold.rows, try_count=0,
                   hold_account=(account_id or None) and account_id[:50],
                   next_try_at=now, created_at=now, wait_prev_yn=False)
    s.add(row)
    s.flush()
    return row


def reprocess_held(oid: int) -> str | None:
    """보류였다가 대기로 돌아온(`release_hold`·[재발송]) 받은 건의 받는 처리를 다시 부른다. 'success'·'held'·'failed'.

    보류할 때 보낸 계정(`hold_account`)이 아직 쓸 수 있고 그 인터페이스가 허용돼 있어야 반영한다(키 폐기·계정 중지가 보류 건에도 듣는다).
    아니면 반영하지 않고 `실패`(계정 사용 불가). 반영하면 `req.account_id`는 그 계정, `req.reprocessing`은 참, 행위자는
    `연동:{계정}(재처리)`다(연동 계약 6절 "재처리", 2026-12-11)."""
    c = cfg()
    started = clock.now_ms()
    with ctxmod.use(actor_kind="system", actor_label="보류 재처리"), c.database.session() as s:
        row = s.get(IfOutbox, oid)
        if row is None or row.state != code("1514", "대기") or row.direction != code("1515", "받음"):
            return None
        row.state = code("1514", "처리중")
        row.last_try_at = clock.now()
        row.try_count = (row.try_count or 0) + 1
        s.flush()
        ep, params = endpoint_for(row.if_no, row.path)
        payload = json.loads(row.payload) if row.payload else None
        base = dict(direction=row.direction, call_kind=code("1518", "대기열"), if_no=row.if_no, if_key=row.if_key,
                    outbox_seq=oid, started_at=started, request_id=row.request_id, http_status=None,
                    agent_result=_result("성공"), agent_detail="보류 재처리", account_id=row.hold_account)
        acct_id = row.hold_account
        acct = s.scalars(select(IfAccount).where(IfAccount.account_id == acct_id,
                                                 IfAccount.direction == code("1515", "받음"))).first() if acct_id else None
        why = keys.unusable_reason(acct)
        if why is None and row.if_no not in {x.strip() for x in (acct.allowed_if or "").replace(";", ",").split(",") if x.strip()}:
            why = f"이 계정은 {row.if_no}를 부를 수 없습니다."
        if ep is not None and why:
            row.state = code("1514", "실패")
            row.last_error = f"계정 사용 불가: {why}" + (f" ({acct_id})" if acct_id else "")
            row.last_error = row.last_error[:1000]
            s.add(IfLog(gw_result=_result("실패"), gw_detail=row.last_error, error_count=1, created_at=clock.now(),
                        ended_at=clock.now_ms(), elapsed_ms=0, **base))
            return "failed"
        if ep is None:
            row.state, row.last_error = code("1514", "실패"), f"받는 처리가 등록되지 않았습니다: {row.if_no}"
            s.add(IfLog(gw_result=_result("실패"), gw_detail=row.last_error, error_count=1, created_at=clock.now(),
                        ended_at=clock.now_ms(), elapsed_ms=0, **base))
            return "failed"
        outcome, err, warn = "success", None, None
        try:
            with s.begin_nested(), ctxmod.use(actor_kind="if", actor_label=f"연동:{acct_id}(재처리)"):
                out = ep.fn(InboundRequest(session=s, if_no=row.if_no, account_id=acct_id, request_id=row.request_id or "",
                                           payload=payload, path_params=params, reprocessing=True))
                if isinstance(out, HoldInbound):
                    raise out
                if isinstance(out, InboundResult) and out.warnings:
                    warn = "; ".join(out.warnings)
        except HoldInbound as h:
            row.state, row.hold_reason, row.held_rows = code("1514", "보류"), h.reason[:200], h.rows
            outcome, err = "held", f"보류: {h.reason}"
        except AppError as e:
            row.state, row.last_error = code("1514", "실패"), e.message[:1000]
            outcome, err = "failed", e.message
        except Exception as e:  # 받는 처리의 버그: 이 건만 실패로 두고 다른 건은 계속 돈다
            log.exception("보류 재처리 오류: %s", row.if_no)
            msg = f"{type(e).__name__}: {e}"
            row.state, row.last_error = code("1514", "실패"), msg[:1000]
            outcome, err = "failed", msg
        if outcome == "success":
            row.state, row.done_at, row.hold_reason, row.last_error = code("1514", "성공"), clock.now(), None, None
        res = {"success": "경고" if warn else "성공", "held": "성공", "failed": "실패"}[outcome]
        s.add(IfLog(gw_result=_result(res), gw_detail=err, warn_detail=warn, held_count=1 if outcome == "held" else 0,
                    error_count=1 if outcome == "failed" else 0, processed_count=1 if outcome == "success" else 0,
                    created_at=clock.now(), ended_at=clock.now_ms(), elapsed_ms=0, **base))
        return outcome
