"""연동 장치 — MES 01 4.7절(대기열), 7.13절(송신·수신·서명·재처리), 9.3절(주소), 9.5절 "알림·연동·예약·기록".

02~06은 `from mes.core import …`로 가져온다. 이 파일은 `mes.core`를 import하지 않는다.

공용 `plant_common.integration`의 부품(서명 `signing`, 계정·인증키 `accounts`, 송신 클라이언트 `client.IfClient`,
기록 `iflog.write_if_log`)은 그대로 쓰고, MES 설계와 다른 곳(통지 순번, 행 일부 보류, 응답 본문과 422, 기록의 건수와
본문 요약 방식, 송신 순서, 30초 시간 초과, 보류 재처리의 원 요청ID)은 여기서 다시 짠다. 공용 `@if_endpoint`·`enqueue`·
`dispatch_due`는 MES가 쓰지 않는다(받는 주소는 `build_mes_if_router()`가 만든다).

## 받는 쪽 (02 IF-MES-02·08, 03 IF-MES-09, md IF-MES-01)

```python
from mes.core import if_endpoint, InboundRequest, InboundResult, IfReject, if_seq_ok, hold_inbound

@if_endpoint("IF-MES-09", "/mes/material-issues", key_of=lambda b: b.get("issue_no"))   # 주소는 /if/v1 뒤
def mt_receive_issue(req: InboundRequest) -> InboundResult:
    res = req.result                                  # 행별 결과를 쌓는 곳(응답 본문과 if_log 건수가 여기서 나온다)
    body = req.body                                   # 받은 JSON(dict 또는 list). req.request_id = 요청ID
    if body.get("biz_unit_cd") is None:
        raise IfReject(422, "invalid_body", "사업단위코드가 없습니다.")     # 요청 전체 거절(롤백)
    for row in body["rows"]:
        key = f"{body['issue_no']}|{row['serl']}"
        if not if_seq_ok("IF-MES-09", key, row["seq_no"]):   # 이미 처리한 순번 이하 → 반영 없이 건너뜀
            res.skip(key)
            continue
        if md_item(row["item_no"]) is None:
            hold_inbound(f"기준정보 대기 품목 {row['item_no']}", rows=[row])   # 이 행만 보류(나머지는 반영)
            continue
        if row["qty"] <= 0:
            res.error(key, "invalid_body", "수량이 0 이하입니다.")             # 이 행만 거절
            continue
        ...반영...
        res.ok(key)
    res.warn("출고 없는 투입 …")                         # 반영은 했지만 알릴 것(업무경고)
    res.sec_grade = 가장 높은 행 등급                   # 기록 본문을 요약할지 가른다
    return res
```

- 요청 전체를 보류: `hold_inbound(사유)` (행 없이) — 예외로 빠져 처리를 되돌리고 본문 전체를 대기열(받음·보류)에 남긴다.
- 행 일부 보류: `hold_inbound(사유, rows=[행, …])` — 본문의 `rows_key`(기본 `"rows"`) 목록에서 그 행들만 담은 본문을
  대기열에 남기고 `held`를 센다. 처리는 이어진다. 본문이 목록이면 그 행들의 목록을 남긴다.
- 응답: `{result: ok·partial·error, processed, skipped, held, errors[{key, code, message}], warnings[]}`.
  보류·경고·일부 거절은 200(`ok`/`partial`), **요청의 행이 모두 거절**(`res.error`만 있고 처리·건너뜀·보류 0)이면 422
  (같은 모양, `result: error`)이고 처리를 되돌린다(MES `연동-요청.md` 10번). `IfReject(상태, 코드, 문구)`는 그 상태로 답한다
  (예 409 `result_exists`). `plant_common.errors`의 `Invalid`·`Conflict`도 받는다.
- 아무 건수도 쌓지 않고 끝나면 처리 1건으로 본다.
- 보류가 풀리면(`release_hold(사유)`, 01-32 [재전송]) 송신 작업이 같은 받는 처리를 `req.reprocess = True`,
  `req.request_id` = 원 요청ID로 다시 부른다. 그때 `if_seq_ok`는 같은 순번도 받는다(보류했던 행의 순번).
  보류할 때 보낸 계정을 대기열 `hold_account`에 적어 두고, 재처리 전에 그 계정이 아직 쓸 수 있고 그 인터페이스가 허용되는지
  다시 본다. 아니면 반영하지 않고 `실패`(계정 사용 불가)로 둔다. 반영하면 `req.account_id`는 그 계정이고 변경 이력 행위자는
  `연동:{계정}(재처리)`다(연동 계약 6절 "재처리", 2026-12-11).
- 받는 처리와 순서 거르기는 같은 트랜잭션이다. 받는 처리는 커밋하지 않는다(`req.session`, 또는 `session=` 생략).

## 보내는 쪽 (03 IF-MES-03~06, 05 IF-MES-07)

```python
from mes.core import if_enqueue
seq_outbox = if_enqueue("IF-MES-03", result_no, payload, "pp_result", result_seq, sec_grade)   # 원천 저장과 같은 트랜잭션
if_enqueue("IF-MES-05", tag_no, payload, "mt_idtag", tag_seq, g, path="material-ids")       # 주소가 둘인 인터페이스는 path=
```

- IF-MES-03·05·06·07은 `if_next_seq`로 순번을 매겨 본문(dict)의 `seq_no`에 넣는다(`seq_no=`를 주면 그 값).
- 같은 (인터페이스, 연동 키)의 대기·실패·보류 건은 `취소`된다(새 건이 최신 전체 값을 싣는다).
- 경로는 9.3절 표를 이 파일 끝에서 미리 등록했다(`if_route`). 한 실행 안의 송신 순서는 IF-MES-03 → 04 → 06 → 05 → 07.
- 송신은 예약 작업 `IF.OUTBOX.DISPATCH`(1분)가 한다. 2xx 성공, 4xx 실패(재시도 없음), 5xx·시간 초과(30초)·연결 오류만
  1분 × 2^(n−1) 간격으로 6회까지. 실패하면 `notify_if_failed`(IF-FAILED 알림 자리).

ERP 연동 주소: 보냄 계정(`mes-to-erp`)의 `base_url`이 우선이고, 비어 있으면 환경설정 `if.erp_base_url`을 쓴다(01 12절).
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.codes import code, code_name
from plant_common.db import current_session
from plant_common.db.engine import bind_session
from plant_common.errors import AppError, Conflict
from plant_common.integration import accounts
from plant_common.integration.client import IfClient, failure_note
from plant_common.integration.iflog import scrub, write_if_log
from plant_common.integration.inbound import AUTH_FAILED_MESSAGE, DEFAULT_MAX_BODY_BYTES, read_body_limited
from plant_common.integration.signing import H_ACCOUNT, H_REQUEST_ID, SignatureError, verify_request
from plant_common.system import cfg

from ..sy.job_services import current_run_seq
from ..sy.services import env, env_int, grade_max, system_user
from .models import IfKeyState, IfOutbox

log = logging.getLogger("mes.if")

IF_PREFIX = "/if/v1"
TIMEOUT_SEC = 30  # 7.13절 "결과 해석": 시간 초과 30초
DEFAULT_RETRY_MAX = 6
DEFAULT_FIRST_MIN = 1

# 연동 계약 4.3절의 이름. 01-31의 즉시·수신 행은 예약명 자리에 이 이름을 보인다(5.31절).
INTERFACE_NAMES = {
    "IF-MES-01": "기준정보", "IF-MES-02": "작업지시", "IF-MES-03": "생산실적", "IF-MES-04": "노무실적",
    "IF-MES-05": "입고등록", "IF-MES-06": "자재투입", "IF-MES-07": "검사결과·부적합", "IF-MES-08": "재작업지시",
    "IF-MES-09": "자재출고 통지",
}
# 보내는 통지 순번을 `if_enqueue`가 매기는 인터페이스(7.13절). IF-MES-04는 그 실적의 IF-MES-03 순번을 본문에 싣는다.
SEQ_SEND = frozenset({"IF-MES-03", "IF-MES-05", "IF-MES-06", "IF-MES-07"})
# 통지 순번의 열을 같이 쓰는 인터페이스: IF-MES-02·08은 작업지시번호마다 한 열(7.13절, 연동 계약 4.3절)
SEQ_COLUMN = {"IF-MES-08": "IF-MES-02"}
# 한 실행 안의 송신 순서(7.13절, 개요 9.1절)
SEND_ORDER = ("IF-MES-03", "IF-MES-04", "IF-MES-06", "IF-MES-05", "IF-MES-07")
# IF-FAILED 알림의 받는 그룹(7.12절): SYSADMIN + 인터페이스 담당 문서의 그룹(02·03 → PRODCTL, 05 → QAMGR)
IF_FAILED_GROUPS = {
    "IF-MES-02": ("SYSADMIN", "PRODCTL"), "IF-MES-03": ("SYSADMIN", "PRODCTL"), "IF-MES-04": ("SYSADMIN", "PRODCTL"),
    "IF-MES-05": ("SYSADMIN", "PRODCTL"), "IF-MES-06": ("SYSADMIN", "PRODCTL"), "IF-MES-07": ("SYSADMIN", "QAMGR"),
    "IF-MES-08": ("SYSADMIN", "PRODCTL"), "IF-MES-09": ("SYSADMIN", "PRODCTL"),
}


def interface_name(if_no: str | None) -> str:
    return INTERFACE_NAMES.get(if_no or "", if_no or "")


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def state_cd(name: str) -> str:
    """연동상태 1516: 대기·처리중·성공·실패·보류·취소."""
    return code("1516", name)


def dir_cd(name: str) -> str:
    """연동방향 1517: 보냄·받음."""
    return code("1517", name)


def result_cd(name: str) -> str:
    """업무처리결과 1519: 성공·경고·실패."""
    return code("1519", name)


def _grade(g: Any) -> str | None:
    """등급(코드·이름·수준 1~4) → 1511 코드."""
    return grade_max(g, None) if g not in (None, "") else None


# ================================================================ 통지 순번 (7.13절, 6.9절 if_key_state)


def _key(if_key: Any) -> str:
    return str(if_key)[:100]


def _ensure_key_state(s: Session, if_no: str, if_key: str) -> None:
    if s.get(IfKeyState, (if_no, if_key)) is not None:
        return
    row = IfKeyState(if_no=if_no, if_key=if_key, last_sent_seq=0, updated_at=clock.now())
    if s.get_bind().dialect.name == "sqlite":  # SQLite는 쓰기 트랜잭션이 DB 하나를 잠가 동시 삽입이 없다
        s.add(row)
        s.flush()
        return
    try:
        with s.begin_nested():
            s.add(row)
    except IntegrityError:  # 다른 요청이 먼저 넣었다 → 그 행을 쓴다
        pass


def if_next_seq(if_no: str, if_key: Any, *, session: Session | None = None) -> int:
    """보낼 통지 순번(키마다 1부터). 취소된 건의 순번도 다시 쓰지 않는다. 현재값을 UPDATE로 먼저 올려 두 요청이 같은 값을
    받지 않는다(01 12절 채번과 같은 방식)."""
    s = _s(session)
    k = _key(if_key)
    s.flush()
    _ensure_key_state(s, if_no, k)
    now = clock.now()
    s.execute(update(IfKeyState).where(IfKeyState.if_no == if_no, IfKeyState.if_key == k)
              .values(last_sent_seq=IfKeyState.last_sent_seq + 1, updated_at=now)
              .execution_options(synchronize_session=False))
    obj = s.get(IfKeyState, (if_no, k))
    s.refresh(obj)
    return int(obj.last_sent_seq)


def if_seq_ok(if_no: str, if_key: Any, seq: int | None, *, session: Session | None = None) -> bool:
    """받은 통지 순번 거르기(7.13절 "받은 순번"). 새 순번이면 참이고 `if_key_state.last_recv_seq`를 올린다.
    이미 처리한 순번 이하면 거짓(받는 처리는 반영 없이 `res.skip()`). 순번이 없으면(None) 참.
    IF-MES-08은 IF-MES-02와 같은 열(작업지시번호마다 하나)을 쓴다(`SEQ_COLUMN`).
    보류 재처리(`req.reprocess`) 안에서는 같은 순번도 참이다(보류했던 행이 이미 순번을 올렸을 수 있다)."""
    if seq is None:
        return True
    s = _s(session)
    if_no = SEQ_COLUMN.get(if_no, if_no)
    k = _key(if_key)
    seq = int(seq)
    s.flush()
    _ensure_key_state(s, if_no, k)
    ctx = _INBOUND.get()
    allow_same = bool(ctx and ctx.req.reprocess)
    cond = IfKeyState.last_recv_seq <= seq if allow_same else IfKeyState.last_recv_seq < seq
    now = clock.now()
    res = s.execute(update(IfKeyState).where(IfKeyState.if_no == if_no, IfKeyState.if_key == k,
                                             or_(IfKeyState.last_recv_seq.is_(None), cond))
                    .values(last_recv_seq=seq, last_recv_changed_at=now, updated_at=now)
                    .execution_options(synchronize_session=False))
    obj = s.get(IfKeyState, (if_no, k))
    if obj is not None:
        s.refresh(obj)
    return bool(res.rowcount)


# ================================================================ 보내는 경로와 대기열 넣기


@dataclass
class SendRoute:
    if_no: str
    paths: tuple[str, ...]  # `/if/v1/erp/…` 전체 경로. 둘 이상이면 if_enqueue(path=)로 고른다
    method: str = "POST"
    rank: int = 99  # 한 실행 안의 송신 순서(작을수록 먼저)

    def resolve(self, path: str | None) -> str:
        if path is None:
            if len(self.paths) != 1:
                raise ValueError(f"{self.if_no}는 주소가 {len(self.paths)}개입니다. if_enqueue(path=…)로 고르십시오: "
                                 + ", ".join(p.rsplit('/', 1)[-1] for p in self.paths))
            return self.paths[0]
        for p in self.paths:
            if path == p or p.endswith("/" + path.strip("/")):
                return p
        raise ValueError(f"{self.if_no}에 등록되지 않은 주소입니다: {path}")


SEND_ROUTES: dict[str, SendRoute] = {}


def if_route(if_no: str, path: str | Sequence[str], *, method: str = "POST", rank: int | None = None) -> SendRoute:
    """보내는 경로 등록(9.3절). 같은 번호를 다시 부르면 바꾼다. `rank`를 주지 않으면 SEND_ORDER의 순서."""
    paths = (path,) if isinstance(path, str) else tuple(path)
    if rank is None:
        rank = SEND_ORDER.index(if_no) if if_no in SEND_ORDER else 99
    r = SendRoute(if_no, paths, method.upper(), rank)
    SEND_ROUTES[if_no] = r
    return r


def if_enqueue(if_no: str, if_key: Any, payload: Any, src_table: str | None = None, src_seq: int | None = None,
               sec_grade: Any = None, *, path: str | None = None, seq_no: int | None = None,
               session: Session | None = None) -> int:
    """보낼 건을 대기열에 쌓는다(7.13절 "대기열 넣기"). 원천 저장과 같은 트랜잭션. outbox_seq를 돌려준다.

    - 같은 (인터페이스, 연동 키)의 아직 성공하지 않은 옛 건(대기·실패·보류)은 `취소`.
    - IF-MES-03·05·06·07은 순번을 매겨 본문의 `seq_no`에 넣는다(`seq_no=`를 주면 그 값. 미리 `if_next_seq`로 받아
      자기 행에 남긴 경우).
    - 예약 실행 안에서 쌓으면 그 실행 번호(`job_run_seq`)를 잇는다(7.14절).
    """
    s = _s(session)
    route = SEND_ROUTES.get(if_no)
    if route is None:
        raise LookupError(f"송신 경로가 등록되지 않은 인터페이스입니다: {if_no}")
    p = route.resolve(path)
    k = _key(if_key)
    send = dir_cd("보냄")
    for old in s.scalars(select(IfOutbox).where(
            IfOutbox.if_no == if_no, IfOutbox.if_key == k, IfOutbox.direction == send,
            IfOutbox.state.in_([state_cd("대기"), state_cd("실패"), state_cd("보류")]))):
        old.state = state_cd("취소")
        old.last_error = "같은 연동 키의 새 건으로 대체"
    seq = seq_no
    if seq is None and if_no in SEQ_SEND:
        seq = if_next_seq(if_no, k, session=s)
    body = payload
    if seq is not None and isinstance(payload, dict):
        body = {**payload, "seq_no": seq}
    row = IfOutbox(direction=send, if_no=if_no, if_key=k, seq_no=seq, src_table=src_table, src_seq=src_seq,
                   method=route.method, path=p, payload=json.dumps(body, ensure_ascii=False, default=str),
                   sec_grade=_grade(sec_grade), state=state_cd("대기"), try_count=0, next_try_at=clock.now(),
                   job_run_seq=current_run_seq())
    s.add(row)
    s.flush()
    return row.outbox_seq


# ================================================================ 받는 쪽: 요청·결과 객체


@dataclass
class InboundResult:
    """받는 처리의 행별 결과. 응답 본문과 `if_log`의 건수(`processed/skipped/held/error_count`)가 여기서 나온다."""

    processed: int = 0
    skipped: int = 0
    held: int = 0
    errors: list[dict] = field(default_factory=list)  # [{key, code, message}]
    warnings: list[str] = field(default_factory=list)
    if_key: str | None = None  # 기록·보류의 연동 키(주지 않으면 장식자의 key_of 값)
    sec_grade: Any = None  # 기록 본문 요약을 가르는 등급(대외비 이상이면 요약)

    def ok(self, key: Any = None, n: int = 1) -> None:
        self.processed += n

    def skip(self, key: Any = None, n: int = 1) -> None:
        self.skipped += n

    def error(self, key: Any, code_: str, message: str) -> None:
        self.errors.append({"key": None if key is None else str(key), "code": code_, "message": message})

    def warn(self, message: str) -> None:
        self.warnings.append(str(message))

    @property
    def touched(self) -> bool:
        return bool(self.processed or self.skipped or self.held or self.errors)

    @property
    def all_rejected(self) -> bool:
        return bool(self.errors) and not (self.processed or self.skipped or self.held)

    @property
    def result(self) -> str:
        if self.all_rejected:
            return "error"
        return "partial" if self.errors else "ok"

    def body(self) -> dict:
        return {"result": self.result, "processed": self.processed, "skipped": self.skipped, "held": self.held,
                "errors": list(self.errors), "warnings": list(self.warnings)}


@dataclass
class InboundData:
    """받는 처리가 **자료 본문(JSON)** 을 돌려줄 때의 결과(AI 02 2.1절: IF-AI-01·02 조회, IF-AI-11·12 조치).

    건수 형식 응답(`{result, processed, …}`)을 대신해 `data`가 응답 본문이 된다. 서명 v2·받는 순서·요청ID 409·`if_log`
    기록은 `InboundResult`와 똑같다(기록에는 `processed`건과 `if_key`가 남고, 응답 본문은 남기지 않는다).
    오류는 평소처럼 `IfReject`·`Conflict`·`Invalid`를 던지면 건수 형식의 오류 본문으로 나간다.
    """

    data: Any
    if_key: str | None = None
    processed: int = 1
    sec_grade: Any = None


@dataclass
class InboundRequest:
    """받는 처리에 넘어가는 요청. `body`가 받은 JSON, `request_id`가 요청ID(보류 재처리면 원 요청ID)."""

    session: Session
    if_no: str
    path: str  # 받은 주소(/if/v1/… 전체)
    account_id: str
    request_id: str
    body: Any
    if_key: str | None = None
    path_params: dict[str, str] = field(default_factory=dict)
    query: dict[str, str] = field(default_factory=dict)
    client_ip: str | None = None
    reprocess: bool = False  # 보류가 풀려 다시 부른 것
    outbox_seq: int | None = None  # 재처리 중인 대기열 건
    result: InboundResult = field(default_factory=InboundResult)

    @property
    def payload(self) -> Any:  # 공용 InboundRequest와 같은 이름
        return self.body


class IfReject(AppError):
    """받는 처리의 업무 거절(요청 전체). `IfReject(409, "result_exists", "…")`. 처리를 되돌린다."""

    def __init__(self, status: int, code_: str, message: str, *, key: Any = None):
        super().__init__(message, code=code_)
        self.status = status
        self.key = None if key is None else str(key)


class HoldInbound(Exception):
    """`hold_inbound(사유)`(행 없이): 요청 전체를 보류한다."""

    def __init__(self, reason: str, if_key: str | None = None):
        super().__init__(reason)
        self.reason = reason
        self.if_key = if_key


class _AllRejected(Exception):
    def __init__(self, res: InboundResult):
        super().__init__("모든 행 거절")
        self.res = res


@dataclass
class _HeldGroup:
    reason: str
    if_key: str | None
    rows: list = field(default_factory=list)


@dataclass
class _InboundCtx:
    req: InboundRequest
    held: list[_HeldGroup] = field(default_factory=list)


_INBOUND: ContextVar[_InboundCtx | None] = ContextVar("mes_inbound", default=None)


def hold_inbound(reason: str, rows: Sequence[Any] | None = None, *, if_key: Any = None) -> int:
    """받은 것을 보류한다(7.13절 "보류"). 사유 모양은 7.8절(예 `기준정보 대기 품목 HPEV-…`).

    - `rows` 없음: 요청 전체 보류. `HoldInbound`를 던진다(그때까지의 반영은 되돌아간다).
    - `rows` 있음: 그 행들만 대기열(받음·보류)에 남기고 `held`를 센다. 보류한 행 수를 돌려준다. 처리는 이어진다.
    - `if_key`: 보류 건의 연동 키(없으면 요청의 키).
    """
    ctx = _INBOUND.get()
    if ctx is None:
        raise RuntimeError("hold_inbound는 받는 처리(@if_endpoint) 안에서만 부릅니다.")
    k = None if if_key is None else _key(if_key)
    if rows is None:
        raise HoldInbound(reason[:200], k)
    rows = list(rows)
    if not rows:
        return 0
    reason = reason[:200]
    grp = next((g for g in ctx.held if g.reason == reason and g.if_key == k), None)
    if grp is None:
        grp = _HeldGroup(reason, k)
        ctx.held.append(grp)
    grp.rows.extend(rows)
    ctx.req.result.held += len(rows)
    return len(rows)


def release_hold(reason: str, *, session: Session | None = None) -> int:
    """같은 사유로 보류된 받은 건을 모두 `대기`로 돌린다. 송신 작업이 받는 처리를 다시 부른다. 돌린 건수."""
    s = _s(session)
    n = 0
    for row in s.scalars(select(IfOutbox).where(IfOutbox.direction == dir_cd("받음"),
                                                IfOutbox.state == state_cd("보류"), IfOutbox.hold_reason == reason)):
        row.state = state_cd("대기")
        row.try_count = 0
        row.next_try_at = clock.now()
        n += 1
    s.flush()
    return n


def held_count(reason_prefix: str | None = None, *, session: Session | None = None) -> int:
    """보류 중인 받은 건 수(사유 앞부분으로 거르기). 01-34 수신 현황 등이 쓴다."""
    s = _s(session)
    q = select(IfOutbox).where(IfOutbox.direction == dir_cd("받음"), IfOutbox.state == state_cd("보류"))
    if reason_prefix:
        q = q.where(IfOutbox.hold_reason.like(f"{reason_prefix}%"))
    return len(s.scalars(q).all())


def aged_holds(at=None, *, session: Session | None = None) -> list[IfOutbox]:
    """`if.hold_aged_hours`(24시간)를 넘은 보류 수신(7.13절 "오래된 보류"). 알림 `IF-HOLD-AGED`의 일일 대상 추출이 쓴다."""
    s = _s(session)
    hours = env_int("if.hold_aged_hours", 24, session=s)
    t = at or clock.now()
    return list(s.scalars(select(IfOutbox).where(
        IfOutbox.direction == dir_cd("받음"), IfOutbox.state == state_cd("보류"),
        IfOutbox.created_at < t - timedelta(hours=hours)).order_by(IfOutbox.outbox_seq)))


# ================================================================ 받는 쪽: 장식자와 주소


@dataclass
class InEndpoint:
    if_nos: tuple[str, ...]
    path: str  # /if/v1 뒤
    method: str
    fn: Callable[[InboundRequest], Any]
    key_of: Callable[[Any], Any] | None = None
    rows_key: str = "rows"
    validate: Callable[[Any], str | None] | None = None
    log_summary: bool | Callable[[InboundRequest], bool] = False

    @property
    def if_no(self) -> str:
        return self.if_nos[0]

    @property
    def full_path(self) -> str:
        return IF_PREFIX + self.path


IN_ENDPOINTS: dict[tuple[str, str], InEndpoint] = {}
IN_BY_IF: dict[str, InEndpoint] = {}


def _norm_path(path: str) -> str:
    p = "/" + path.strip().lstrip("/")
    return p[len(IF_PREFIX):] if p.startswith(IF_PREFIX + "/") else p


def if_endpoint(if_no: str | Sequence[str], path: str, *, method: str = "POST",
                key_of: Callable[[Any], Any] | None = None, rows_key: str = "rows",
                validate: Callable[[Any], str | None] | None = None,
                log_summary: bool | Callable[[InboundRequest], bool] = False):
    """연동 수신 장식자(7.13절 "받는 순서"). `path`는 `/if/v1` 뒤(예 `/mes/work-orders`, 앞에 `/if/v1`을 붙여도 된다).

    - 본문 상한(`if.max_body_bytes`, 기본 1MB, 넘으면 413) → 계정(받음·사용·유효기간)·시각 차·서명 v2(메서드·경로·쿼리·본문,
      재발급 겹침 안의 옛 키 포함) → 허용 인터페이스(403) → 요청ID 되풀이(409) → 본문 형식(JSON이 아니거나 `validate(body)`가
      문구를 돌려주면 422 `invalid_body`) → 받는 처리 → `if_log`. 서명까지의 실패는 모두 같은 401·같은 문구이고 사유는
      연동 기록에만 남는다(연동 계약 6절 "인증", 2026-12-11).
    - `key_of(body)`: 기록·보류의 연동 키. 받는 처리가 `res.if_key`로 줘도 된다. 경로 변수가 있으면 그 값이 기본 키다.
    - `rows_key`: 행 일부 보류 때 본문에서 행 목록이 든 칸.
    - `log_summary`: 참이면(또는 `fn(req)`가 참이면) 등급과 상관없이 본문을 요약만 남긴다. IF-MES-01의 사원 묶음
      (`/mes/master/employees`)은 이 값과 상관없이 늘 요약이다(7.13절 "본문 기록").
    """
    nos = (if_no,) if isinstance(if_no, str) else tuple(if_no)
    p = _norm_path(path)

    def deco(fn):
        ep = InEndpoint(nos, p, method.upper(), fn, key_of, rows_key, validate, log_summary)
        old = IN_ENDPOINTS.get((ep.method, p))
        if old is not None and (old.fn.__module__, old.fn.__qualname__) != (fn.__module__, fn.__qualname__):
            raise ValueError(f"연동 수신 주소 {ep.method} {p}가 이미 등록되어 있습니다({old.fn.__module__}).")
        IN_ENDPOINTS[(ep.method, p)] = ep
        for n in nos:
            IN_BY_IF[n] = ep
        return fn

    return deco


def build_mes_if_router() -> APIRouter:
    """`/if/v1/…` 받는 주소. `autodiscover` 뒤에 부른다(`interfaces/` 파일의 `@if_endpoint`가 등록된 뒤)."""
    r = APIRouter(prefix=IF_PREFIX, tags=["if"])
    for (method, path), ep in sorted(IN_ENDPOINTS.items()):
        r.add_api_route(path, _make_handler(ep), methods=[method], summary=f"{'·'.join(ep.if_nos)} 수신")
    return r


def _max_body_bytes() -> int:
    """수신 본문 상한(환경설정 `if.max_body_bytes`, 기본 1MB). 설정을 못 읽어도 상한은 지킨다."""
    try:
        with cfg().database.session() as s:
            v = env_int("if.max_body_bytes", DEFAULT_MAX_BODY_BYTES, session=s)
    except Exception:  # noqa: BLE001
        return DEFAULT_MAX_BODY_BYTES
    return v if v > 0 else DEFAULT_MAX_BODY_BYTES


def _make_handler(ep: InEndpoint):
    async def handler(request: Request):
        limit = _max_body_bytes()
        raw = await read_body_limited(request, limit)  # 본문 상한(기본 1MB)을 넘으면 413(연동 계약 6절 "인증")
        if raw is None:
            msg = f"본문이 너무 큽니다(최대 {limit}바이트)."
            write_if_log(own_session=True, direction=dir_cd("받음"), if_no=ep.if_no,
                         request_id=request.headers.get(H_REQUEST_ID, "")[:36] or None,
                         account_id=request.headers.get(H_ACCOUNT, "")[:50] or None, started_at=clock.now_ms(),
                         client_ip=request.client.host if request.client else None, http_status=413,
                         agent_result=result_cd("실패"), agent_detail=msg, error_count=1, body=None, body_is_summary=False)
            return JSONResponse(status_code=413, content=_err_body("payload_too_large", msg))
        return _handle(ep, request, raw)

    return handler


def _err_body(code_: str, message: str, key: Any = None) -> dict:
    return {"result": "error", "code": code_, "message": message, "processed": 0, "skipped": 0, "held": 0,
            "errors": [{"key": None if key is None else str(key), "code": code_, "message": message}], "warnings": []}


_BAD_JSON = object()


def _rows_in(ep: InEndpoint, body: Any) -> int:
    if isinstance(body, list):
        return len(body)
    if isinstance(body, dict) and isinstance(body.get(ep.rows_key), list):
        return len(body[ep.rows_key])
    return 1


def _always_summary(ep: InEndpoint, req: InboundRequest | None, if_no: str, path_params: dict) -> bool:
    if if_no == "IF-MES-01" and "employees" in [str(v) for v in path_params.values()]:
        return True  # 사원 묶음은 늘 요약(7.13절)
    if callable(ep.log_summary):
        try:
            return bool(ep.log_summary(req)) if req is not None else False
        except Exception:
            return True
    return bool(ep.log_summary)


def log_body(if_no: str, if_key: str | None, payload: Any, sec_grade: Any, *, always_summary: bool = False,
             session: Session | None = None) -> tuple[str | None, bool]:
    """기록 본문(7.13절 "본문 기록"). 대외비 이상이고 `if.body_log_mode`가 `요약`(기본)이면, 또는 `always_summary`면
    요약(인터페이스, 연동 키, 항목 수, SHA-256)만. 비밀번호·인증키·토큰·휴대전화 칸은 어떤 본문에서도 가린다."""
    if payload is None:
        return None, False
    text = payload if isinstance(payload, str) else json.dumps(scrub(payload), ensure_ascii=False, default=str)
    try:
        g = grade_max(sec_grade, None, session=session) if sec_grade not in (None, "") else None
    except Exception:  # 등급 값을 알 수 없으면 가장 조심스럽게(요약)
        g = 4
    secret = cfg().is_secret(g)
    mode = (env("if.body_log_mode", "요약", session=session) or "요약").strip()
    if always_summary or (secret and mode != "전체"):
        if isinstance(payload, dict) and isinstance(payload.get("rows"), list):
            count = len(payload["rows"])
        elif isinstance(payload, list):
            count = len(payload)
        else:
            count = 1
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return json.dumps({"if_no": if_no, "if_key": if_key, "items": count, "sha256": digest},
                          ensure_ascii=False), True
    return text, False


def _held_payload(ep: InEndpoint, body: Any, rows: list) -> Any:
    if isinstance(body, list):
        return rows
    if isinstance(body, dict):
        return {**body, ep.rows_key: rows}
    return rows


def _cancel_old_holds(s: Session, if_no: str, if_key: str | None, *, except_seq: int | None = None) -> None:
    """같은 (인터페이스, 연동 키)의 새 수신이 오면 옛 보류 건은 취소(7.13절 "보류")."""
    if not if_key:
        return
    q = select(IfOutbox).where(IfOutbox.direction == dir_cd("받음"), IfOutbox.if_no == if_no,
                               IfOutbox.if_key == _key(if_key),
                               IfOutbox.state.in_([state_cd("대기"), state_cd("보류"), state_cd("실패")]))
    for old in s.scalars(q):
        if except_seq is not None and old.outbox_seq == except_seq:
            continue
        old.state = state_cd("취소")
        old.last_error = "같은 연동 키의 새 수신으로 대체"


def _new_hold(s: Session, ep: InEndpoint, req: InboundRequest, if_key: str | None, payload: Any, reason: str,
              held_rows: int, sec_grade: Any, *, except_seq: int | None = None) -> IfOutbox:
    k = _key(if_key or req.if_key or req.request_id or "-")
    _cancel_old_holds(s, req.if_no, k, except_seq=except_seq)
    seq = payload.get("seq_no") if isinstance(payload, dict) and isinstance(payload.get("seq_no"), int) else None
    row = IfOutbox(direction=dir_cd("받음"), if_no=req.if_no, if_key=k, seq_no=seq, method=ep.method,
                   path=ep.full_path, payload=json.dumps(payload, ensure_ascii=False, default=str),
                   request_id=(req.request_id or None) and req.request_id[:36], sec_grade=_grade(sec_grade),
                   hold_account=(req.account_id or None) and req.account_id[:50],  # 재처리 때 이 계정을 다시 본다
                   state=state_cd("보류"), hold_reason=reason[:200], held_rows=held_rows, try_count=0,
                   job_run_seq=current_run_seq())
    s.add(row)
    s.flush()
    return row


def _system_erp_user(s: Session) -> int | None:
    try:
        return system_user("SYSTEM-ERP", session=s)
    except LookupError:
        return None


def _handle(ep: InEndpoint, request: Request, raw: bytes):
    c = cfg()
    started = clock.now_ms()
    account_id = request.headers.get(H_ACCOUNT, "")
    request_id = request.headers.get(H_REQUEST_ID, "")
    client_ip = request.client.host if request.client else None
    path_params = dict(request.path_params)
    base_log = dict(direction=dir_cd("받음"), if_no=ep.if_no, request_id=request_id[:36] or None,
                    account_id=account_id[:50] or None, started_at=started, client_ip=client_ip)
    body: Any = None
    if raw:
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            body = _BAD_JSON
    key: str | None = None
    if ep.key_of and body is not None and body is not _BAD_JSON:
        try:
            kv = ep.key_of(body)
            key = None if kv is None else _key(kv)
        except Exception:
            key = None
    if key is None and path_params:
        key = _key("|".join(str(v) for v in path_params.values()))
    if_no = ep.if_no
    run_user = None

    # 1) 계정·허용 인터페이스·시각·서명·요청ID·본문 형식 (7.13절 "받는 순서")
    with c.database.session() as s:
        acct = accounts.find_account(s, account_id, "받음") if account_id else None
        reason, status, code_ = None, 401, "unauthenticated"
        allowed: list[str] = []
        if acct is None or not accounts.is_usable(acct):
            reason = "연동 계정이 없거나 쓸 수 없습니다."
        else:
            # 서명을 먼저 본다: 서명이 맞아야 허용 인터페이스를 따지고(403), 그 전의 실패는 모두 같은 401·같은 문구다
            # (계정 존재·허용 인터페이스를 알리지 않는다. 사유는 연동 기록에만). 서명 v2: 메서드·경로·쿼리·본문(연동 계약 6절 "인증")
            try:
                verify_request(request, raw, accounts.sign_keys_for_verify(acct),
                               skew_sec=env_int("if.sig_skew_sec", 300, session=s))
            except SignatureError as e:
                reason = e.reason
            else:
                allowed = [n for n in ep.if_nos if n in accounts.allowed_ifs(acct)]
                if not allowed:
                    reason, status, code_ = f"이 계정은 {ep.if_no}를 부를 수 없습니다.", 403, "forbidden"
        if reason is None:
            if_no = allowed[0]
            base_log["if_no"] = if_no
            if _already_received(s, account_id, request_id):
                reason, status, code_ = "같은 요청 ID를 이미 받았습니다.", 409, "duplicate_request"
        if reason is None and (body is _BAD_JSON or (ep.method != "GET" and not isinstance(body, (dict, list)))):
            reason, status, code_ = "본문이 JSON 객체나 목록이 아닙니다.", 422, "invalid_body"
        if reason is None and ep.validate is not None:
            msg = ep.validate(body)
            if msg:
                reason, status, code_ = str(msg), 422, "invalid_body"
        if reason is None:
            acct.last_used_at = clock.now()
            run_user = _system_erp_user(s)
    if reason is not None:
        # 거절 기록은 위 검사 세션을 닫은 뒤 쓴다: 그 세션은 옛 키 정리(`sign_keys_for_verify`)를 autoflush로 이미 DB에 썼을 수 있고,
        # 그 쓰기가 열린 채로 다른 세션이 쓰면 SQLite 파일 DB에서 `database is locked`가 난다.
        write_if_log(own_session=True, if_key=key, http_status=status, agent_result=result_cd("실패"),
                     agent_detail=reason, body=None, body_is_summary=False, error_count=1, **base_log)
        shown = AUTH_FAILED_MESSAGE if status == 401 else reason  # 서명 전 실패는 모두 같은 문구
        return JSONResponse(status_code=status, content=_err_body(code_, shown, key))

    # 2) 받는 처리: 트랜잭션 하나 (순서 거르기·행 보류 포함)
    run_ctx = ctxmod.RunContext(user_seq=run_user, actor_kind="if", actor_label=f"연동:{account_id}", client_ip=client_ip)
    http = 200
    res = InboundResult(if_key=key)
    reply: Any = None  # `InboundData.data`: 있으면 건수 형식 대신 이 본문을 돌려준다
    mes_detail: str | None = None
    held_reasons: list[str] = []
    whole_hold: HoldInbound | None = None
    req: InboundRequest | None = None
    try:
        with ctxmod.use(run_ctx), c.database.session() as s:
            req = InboundRequest(session=s, if_no=if_no, path=ep.full_path, account_id=account_id,
                                 request_id=request_id, body=body, if_key=key, path_params=path_params,
                                 query=dict(request.query_params), client_ip=client_ip, result=res)
            ictx = _InboundCtx(req)
            token = _INBOUND.set(ictx)
            try:
                out = ep.fn(req)
                if isinstance(out, HoldInbound):
                    raise out
                if isinstance(out, InboundData):  # 자료 본문 응답(조회·조치): 건수는 처리 1건
                    reply = out.data
                    res.processed += out.processed
                    res.if_key = out.if_key or res.if_key
                    res.sec_grade = out.sec_grade
                elif isinstance(out, InboundResult) and out is not res:
                    out.held += res.held
                    res = req.result = out
                key = res.if_key or key
                req.if_key = key
                if not res.touched:
                    res.processed = 1
                if res.all_rejected:
                    raise _AllRejected(res)
                if not (res.skipped and not res.processed and not res.held and not res.errors):
                    _cancel_old_holds(s, if_no, key)
                for g in ictx.held:
                    _new_hold(s, ep, req, g.if_key or key, _held_payload(ep, body, g.rows), g.reason, len(g.rows),
                              res.sec_grade)
                    held_reasons.append(g.reason)
            finally:
                _INBOUND.reset(token)
    except HoldInbound as h:
        whole_hold = h
    except _AllRejected as e:
        http, res = 422, e.res
    except IfReject as e:
        http = e.status
        res = InboundResult(if_key=key)
        res.error(e.key or key, e.code, e.message)
    except AppError as e:
        http = e.status
        res = InboundResult(if_key=key)
        res.error(key, e.code, e.message)
    except Exception as e:  # 받는 처리의 버그: 500이면 상대가 재시도한다
        log.exception("연동 수신 처리 오류: %s", if_no)
        http = 500
        res = InboundResult(if_key=key)
        res.error(key, "error", "처리 중 오류가 났습니다.")
        mes_detail = f"{type(e).__name__}: {e}"

    if whole_hold is not None:  # 요청 전체 보류: 처리를 되돌린 뒤 본문 전체를 대기열(받음·보류)에 남긴다
        key = whole_hold.if_key or key
        n = _rows_in(ep, body)
        with ctxmod.use(run_ctx), c.database.session() as s:
            hreq = InboundRequest(session=s, if_no=if_no, path=ep.full_path, account_id=account_id,
                                  request_id=request_id, body=body, if_key=key)
            _new_hold(s, ep, hreq, key, body, whole_hold.reason, n, res.sec_grade)
        res = InboundResult(held=n, if_key=key, sec_grade=res.sec_grade)
        held_reasons = [whole_hold.reason]

    # 3) 기록
    if http >= 400:
        mes = "실패"
        mes_detail = mes_detail or "; ".join(f"{e.get('key') or ''} {e['code']} {e['message']}".strip()
                                             for e in res.errors)
    else:
        mes = "경고" if (res.warnings or res.errors) else "성공"
        parts = []
        if held_reasons:
            parts.append(f"보류 {res.held}건: " + ", ".join(held_reasons))
        if res.errors:
            parts.append("거절 " + "; ".join(f"{e.get('key') or ''} {e['code']} {e['message']}".strip()
                                            for e in res.errors))
        mes_detail = " / ".join(parts) or None
    with c.database.session() as s:
        body_text, summarized = log_body(if_no, key, None if body is _BAD_JSON else body, res.sec_grade,
                                         always_summary=_always_summary(ep, req, if_no, path_params), session=s)
    write_if_log(own_session=True, if_key=key, http_status=http, agent_result=result_cd("성공"),
                 agent_detail="서명 확인", mes_result=result_cd(mes), mes_detail=mes_detail,
                 warn_detail="; ".join(res.warnings) or None, processed_count=res.processed,
                 skipped_count=res.skipped, held_count=res.held, error_count=len(res.errors),
                 body=body_text, body_is_summary=summarized, **base_log)
    if reply is not None and http < 400:
        return JSONResponse(status_code=http, content=reply)
    out_body = res.body()
    if http >= 400:
        out_body["result"] = "error"
        first = res.errors[0] if res.errors else {"code": "error", "message": "처리하지 못했습니다."}
        out_body.update(code=first["code"], message=first["message"])
    return JSONResponse(status_code=http, content=out_body)


def _already_received(s: Session, account_id: str, request_id: str) -> bool:
    """같은 (계정, 요청ID)를 서명이 맞아 이미 받았는가(6.9절 if_log의 유일)."""
    from .models import IfLog

    q = (select(IfLog.log_seq).where(IfLog.account_id == account_id, IfLog.request_id == request_id,
                                     IfLog.direction == dir_cd("받음"), IfLog.agent_result == result_cd("성공"))
         .limit(1))
    return s.scalar(q) is not None


# ================================================================ 송신 작업 (IF.OUTBOX.DISPATCH)


@dataclass
class DispatchStats:
    picked: int = 0
    success: int = 0
    retry: int = 0
    failed: int = 0
    held: int = 0
    warned: int = 0

    def detail(self) -> str:
        return (f"성공 {self.success}, 경고 {self.warned}, 재시도 {self.retry}, 실패 {self.failed}, 보류 {self.held}")


def _order_key(row: IfOutbox) -> tuple:
    if row.direction == dir_cd("받음"):
        return (0, 0, row.outbox_seq)  # 보류가 풀린 받은 건을 먼저 다시 처리한다
    route = SEND_ROUTES.get(row.if_no)
    return (1, route.rank if route else 99, row.outbox_seq)


def due_rows(s: Session, limit: int = 200) -> list[IfOutbox]:
    """보낼 차례인 건(대기 + 다음시도일시가 지남)을 7.13절 송신 순서로."""
    rows = s.scalars(select(IfOutbox).where(IfOutbox.state == state_cd("대기"),
                                            or_(IfOutbox.next_try_at.is_(None), IfOutbox.next_try_at <= clock.now()))
                     .order_by(IfOutbox.outbox_seq).limit(limit)).all()
    return sorted(rows, key=_order_key)


def dispatch_due(*, limit: int = 200, run_seq: int | None = None) -> DispatchStats:
    """대기 건을 보내고 보류가 풀린 받은 건을 다시 처리한다. 건마다 따로 커밋한다(한 건의 실패가 다른 건을 되돌리지 않게)."""
    c = cfg()
    stats = DispatchStats()
    run_seq = run_seq if run_seq is not None else current_run_seq()
    with c.database.session() as s:
        ids = [r.outbox_seq for r in due_rows(s, limit)]
        max_try = env_int("if.retry_max", DEFAULT_RETRY_MAX, session=s)
        first_min = env_int("if.retry_first_min", DEFAULT_FIRST_MIN, session=s)
    for oid in ids:
        with c.database.session() as s:
            row = s.get(IfOutbox, oid)
            if row is None or row.state != state_cd("대기"):
                continue
            stats.picked += 1
            row.state = state_cd("처리중")
            row.last_try_at = clock.now()
            s.flush()
            if row.direction == dir_cd("받음"):
                _reprocess(s, row, stats, run_seq)
            else:
                _send(s, row, stats, max_try, first_min, run_seq)
    return stats


def _send_account(s: Session, if_no: str):
    for a in s.scalars(select(cfg().b("if_account").model).where(
            cfg().b("if_account").col("direction") == dir_cd("보냄"))):
        if accounts.is_usable(a) and if_no in accounts.allowed_ifs(a):
            return a
    return None


def _counts_from(resp_body: Any) -> dict:
    if not isinstance(resp_body, dict):
        return {}
    out = {}
    for k, col in (("processed", "processed_count"), ("skipped", "skipped_count"), ("held", "held_count")):
        if isinstance(resp_body.get(k), int):
            out[col] = resp_body[k]
    if isinstance(resp_body.get("errors"), list):
        out["error_count"] = len(resp_body["errors"])
    return out


def _resp_detail(resp) -> str:
    if resp.status is None:
        return resp.error or "연결 오류"
    if isinstance(resp.body, dict):
        msg = resp.body.get("message") or resp.body.get("result")
        code_ = resp.body.get("code")
        # 409 duplicate_request는 업무 거절이 아니라 송신 결함(또는 재생)이다: 앞에 드러낸다(연동 계약 6절 "재처리")
        return failure_note(resp, f"HTTP {resp.status} {code_ or ''} {msg or ''}".strip()[:1000])
    return f"HTTP {resp.status} {resp.text[:500]}"


def _send(s: Session, row: IfOutbox, stats: DispatchStats, max_try: int, first_min: int, run_seq: int | None) -> None:
    started = clock.now_ms()
    log_f = dict(direction=dir_cd("보냄"), if_no=row.if_no, if_key=row.if_key, outbox_seq=row.outbox_seq,
                 job_run_seq=run_seq or row.job_run_seq, started_at=started)
    payload = json.loads(row.payload) if row.payload else None
    body_text, summarized = log_body(row.if_no, row.if_key, payload, row.sec_grade, session=s)
    log_f.update(body=body_text, body_is_summary=summarized)

    def config_fail(reason: str) -> None:
        row.state = state_cd("실패")
        row.last_error = reason[:1000]
        stats.failed += 1
        write_if_log(session=s, agent_result=result_cd("실패"), agent_detail=reason, mes_result=result_cd("실패"),
                     mes_detail="송신하지 못함", error_count=1, **log_f)
        notify_if_failed(row, reason, session=s)

    route = SEND_ROUTES.get(row.if_no)
    path = row.path or (route.paths[0] if route and route.paths else None)
    if path is None:
        return config_fail(f"송신 경로가 등록되지 않은 인터페이스입니다: {row.if_no}")
    account = _send_account(s, row.if_no)
    if account is None:
        return config_fail(f"ERP로 보낼 연동 계정(보냄)이 없거나 {row.if_no}가 허용되지 않았습니다.")
    base_url = (account.base_url or "").strip() or (env("if.erp_base_url", "", session=s) or "").strip()
    if not base_url:
        return config_fail("ERP 연동 주소가 없습니다(연동 계정의 상대 주소 또는 환경설정 if.erp_base_url).")
    client = IfClient(base_url=base_url, account_id=account.account_id, sign_key=accounts.sign_key_for_send(account),
                      timeout=TIMEOUT_SEC)
    resp = client.request(row.method or (route.method if route else "POST"), path, payload=payload)
    account.last_used_at = clock.now()
    log_f.update(request_id=resp.request_id, account_id=account.account_id, http_status=resp.status,
                 elapsed_ms=resp.elapsed_ms, **_counts_from(resp.body))
    detail = _resp_detail(resp)
    if resp.ok:
        row.state = state_cd("성공")
        row.done_at = clock.now()
        row.last_error = None
        stats.success += 1
        warn_parts = []
        if isinstance(resp.body, dict):
            if resp.body.get("warnings"):
                warn_parts += [str(w) for w in resp.body["warnings"]]
            if resp.body.get("errors") or resp.body.get("result") == "partial":
                # ERP가 2xx로 일부 행을 거절한 경우(연동-요청 10번): 성공으로 닫되 경고로 남긴다
                warn_parts += [f"거절 {e.get('key') or ''} {e.get('code') or ''} {e.get('message') or e}".strip()
                               if isinstance(e, dict) else f"거절 {e}" for e in (resp.body.get("errors") or [])]
        warn = "; ".join(warn_parts) or None
        if warn:
            stats.warned += 1
        write_if_log(session=s, agent_result=result_cd("경고" if warn else "성공"),
                     agent_detail=(detail + (f" / {warn}" if warn else ""))[:1000], mes_result=result_cd("성공"),
                     warn_detail=warn, **log_f)
        return
    tries = int(row.try_count or 0) + 1
    row.try_count = tries
    row.last_error = detail
    if resp.retryable and tries < max_try:
        row.state = state_cd("대기")
        row.next_try_at = clock.now() + timedelta(minutes=first_min * 2 ** (tries - 1))
        stats.retry += 1
        write_if_log(session=s, agent_result=result_cd("실패"), agent_detail=detail, mes_result=result_cd("경고"),
                     mes_detail=f"재시도 {tries}회, 다음 {row.next_try_at:%H:%M:%S}", **log_f)
        return
    # 4xx(업무 거절, 재시도 없음) 또는 재시도 끝
    row.state = state_cd("실패")
    stats.failed += 1
    why = "재시도 끝" if resp.retryable else "업무 거절"
    write_if_log(session=s, agent_result=result_cd("실패"), agent_detail=detail, mes_result=result_cd("실패"),
                 mes_detail=f"{why}({tries}회)", **log_f)
    notify_if_failed(row, f"{why}: {detail}", session=s)


def _reprocess(s: Session, row: IfOutbox, stats: DispatchStats, run_seq: int | None) -> None:
    """보류가 풀린 받은 건을 받는 처리에 다시 넘긴다(원 요청ID와 함께, 7.13절 "보류")."""
    started = clock.now_ms()
    ep = IN_ENDPOINTS.get((row.method or "POST", _norm_path(row.path or ""))) or IN_BY_IF.get(row.if_no)
    log_f = dict(direction=dir_cd("받음"), if_no=row.if_no, if_key=row.if_key, outbox_seq=row.outbox_seq,
                 request_id=row.request_id, job_run_seq=run_seq, started_at=started, agent_result=result_cd("성공"),
                 agent_detail="보류 재처리")
    if ep is None:
        row.state = state_cd("실패")
        row.last_error = f"받는 처리가 등록되지 않았습니다: {row.if_no}"
        stats.failed += 1
        write_if_log(session=s, mes_result=result_cd("실패"), mes_detail=row.last_error, error_count=1, **log_f)
        notify_if_failed(row, row.last_error, session=s)
        return
    # 처음 보낸 계정이 아직 쓸 수 있고 이 인터페이스가 허용돼 있어야 반영한다(키 폐기·계정 중지가 보류 건에도 듣는다)
    acct_id = row.hold_account
    acct = accounts.find_account(s, acct_id, "받음") if acct_id else None
    log_f["account_id"] = acct_id
    if acct is None or not accounts.is_usable(acct) or row.if_no not in accounts.allowed_ifs(acct):
        row.state = state_cd("실패")
        row.last_error = ("계정 사용 불가: 보낸 연동 계정이 없거나 쓸 수 없거나 이 인터페이스가 허용되지 않습니다."
                          + (f" ({acct_id})" if acct_id else ""))[:1000]
        stats.failed += 1
        write_if_log(session=s, mes_result=result_cd("실패"), mes_detail=row.last_error, error_count=1, **log_f)
        notify_if_failed(row, row.last_error, session=s)
        return
    body = json.loads(row.payload) if row.payload else None
    req = InboundRequest(session=s, if_no=row.if_no, path=ep.full_path, account_id=acct_id,
                         request_id=row.request_id or "", body=body, if_key=row.if_key, reprocess=True,
                         outbox_seq=row.outbox_seq)
    ictx = _InboundCtx(req)
    outcome, reason, groups = "success", None, []
    try:
        with s.begin_nested(), bind_session(s), ctxmod.use(actor_kind="if", actor_label=f"연동:{acct_id}(재처리)",
                                                           user_seq=_system_erp_user(s)):
            token = _INBOUND.set(ictx)
            try:
                out = ep.fn(req)
                if isinstance(out, HoldInbound):
                    raise out
                if isinstance(out, InboundResult) and out is not req.result:
                    out.held += req.result.held
                    req.result = out
                if not req.result.touched:
                    req.result.processed = 1
                if req.result.all_rejected:
                    raise _AllRejected(req.result)
                groups = list(ictx.held)
                for g in groups[1:]:  # 첫 묶음은 이 건을 고쳐 쓰고, 나머지 사유는 새 보류 건
                    _new_hold(s, ep, req, g.if_key or row.if_key, _held_payload(ep, body, g.rows), g.reason,
                              len(g.rows), req.result.sec_grade, except_seq=row.outbox_seq)
            finally:
                _INBOUND.reset(token)
    except HoldInbound as h:
        outcome, reason = "held", h.reason
    except _AllRejected as e:
        outcome, reason = "failed", "; ".join(f"{x.get('key') or ''} {x['code']} {x['message']}".strip()
                                              for x in e.res.errors)
    except AppError as e:
        outcome, reason = "failed", f"{e.code} {e.message}"
    except Exception as e:
        log.exception("보류 재처리 오류: %s", row.if_no)
        outcome, reason = "failed", f"{type(e).__name__}: {e}"
    res = req.result
    if outcome == "success" and groups:
        g = groups[0]
        row.state = state_cd("보류")
        row.hold_reason = g.reason
        row.held_rows = len(g.rows)
        row.payload = json.dumps(_held_payload(ep, body, g.rows), ensure_ascii=False, default=str)
        stats.held += 1
        mes, detail = "경고" if res.warnings or res.errors else "성공", f"일부 다시 보류 {res.held}건"
    elif outcome == "success":
        row.state = state_cd("성공")
        row.done_at = clock.now()
        row.last_error = None
        stats.success += 1
        mes, detail = ("경고" if res.warnings or res.errors else "성공"), None
    elif outcome == "held":
        row.state = state_cd("보류")
        row.hold_reason = (reason or "")[:200]
        stats.held += 1
        res = InboundResult(held=row.held_rows or 1)
        mes, detail = "성공", f"다시 보류: {reason}"
    else:
        row.state = state_cd("실패")
        row.last_error = (reason or "")[:1000]
        stats.failed += 1
        mes, detail = "실패", reason
    body_text, summarized = log_body(row.if_no, row.if_key, body, res.sec_grade or row.sec_grade,
                                     always_summary=_always_summary(ep, req, row.if_no, {}), session=s)
    write_if_log(session=s, mes_result=result_cd(mes), mes_detail=detail,
                 warn_detail="; ".join(res.warnings) or None, processed_count=res.processed,
                 skipped_count=res.skipped, held_count=res.held,
                 error_count=len(res.errors) or (1 if outcome == "failed" else 0),
                 body=body_text, body_is_summary=summarized, **log_f)
    if outcome == "failed":
        notify_if_failed(row, reason or "", session=s)


# ================================================================ 알림 자리 (7.12절)


def if_failed_groups(if_no: str) -> tuple[str, ...]:
    return IF_FAILED_GROUPS.get(if_no, ("SYSADMIN",))


def notify_if_failed(row: IfOutbox, reason: str, *, session: Session | None = None) -> None:
    """알림 `IF-FAILED`(연동 실패: 재시도 끝·업무 거절, 즉시, 높음)를 넣는다(01 7.12절).

    받는 사람은 `SYSADMIN`과 인터페이스 담당 문서의 그룹(`if_failed_groups`) 구성원이다. 문구 자리표시자는
    `{if_no}`·`{if_key}`·`{reason}`. 같은 송신 건은 한 번만 알린다(`dedup_key = IF-FAILED:{outbox_seq}`).
    알림을 넣지 못해도(받을 사람이 없거나 엔진 오류) 예외를 올리지 않고 로그만 남긴다 — 송신 처리 흐름을 깨지 않는다.
    """
    log.warning("IF-FAILED %s %s (%s): %s", row.if_no, row.if_key, ",".join(if_failed_groups(row.if_no)), reason)
    try:
        from mes.core import group_members
        from ..nt.services import nt_put

        s = session or current_session()
        users: list[int] = []
        for g in if_failed_groups(row.if_no):
            for u in group_members(g, session=s):
                if u not in users:
                    users.append(u)
        if not users:
            return
        with s.begin_nested():
            nt_put("IF-FAILED", [("U", u) for u in users],
                   {"ref_table": "if_outbox", "ref_seq": row.outbox_seq, "sec_grade": row.sec_grade},
                   {"if_no": row.if_no, "if_key": row.if_key, "reason": reason},
                   f"IF-FAILED:{row.outbox_seq}", session=s)
    except Exception:  # noqa: BLE001 - 알림 실패가 송신 처리를 깨지 않는다
        log.exception("IF-FAILED 알림을 넣지 못했습니다: %s %s", row.if_no, row.if_key)


# ================================================================ 사람의 조작 (01-32)


def resend(row: IfOutbox) -> None:
    """[재전송]: 실패·보류 → 대기, 시도횟수 0. 받음 행은 송신 작업이 받는 처리를 다시 부른다."""
    if row.state not in (state_cd("실패"), state_cd("보류")):
        raise Conflict("실패나 보류 건만 재전송할 수 있습니다.")
    row.state = state_cd("대기")
    row.try_count = 0
    row.next_try_at = clock.now()


def hold(row: IfOutbox) -> None:
    """[보류]: 대기 → 보류(사유 `수동`)."""
    if row.state != state_cd("대기"):
        raise Conflict("대기 건만 보류할 수 있습니다.")
    row.state = state_cd("보류")
    row.hold_reason = "수동"


def cancel(row: IfOutbox) -> None:
    """[취소]: 대기·보류·실패 → 취소."""
    if row.state not in (state_cd("대기"), state_cd("보류"), state_cd("실패")):
        raise Conflict("대기·보류·실패 건만 취소할 수 있습니다.")
    row.state = state_cd("취소")


def state_name(cd: str | None) -> str | None:
    return code_name(cd)


# ================================================================ 9.3절 ERP 주소 (보내는 경로)

if_route("IF-MES-03", "/if/v1/erp/mes/work-results")
if_route("IF-MES-04", "/if/v1/erp/mes/labor")
if_route("IF-MES-05", ("/if/v1/erp/mes/material-ids", "/if/v1/erp/mes/prod-in-targets"))
if_route("IF-MES-06", "/if/v1/erp/mes/material-inputs")
if_route("IF-MES-07", ("/if/v1/erp/mes/inspections", "/if/v1/erp/mes/ncrs"))
