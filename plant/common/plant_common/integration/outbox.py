"""연동 대기열 (ERP 01 4.7·7.10절, 연동 계약 6절 "재처리"·"순서").

보내는 쪽:

```python
from plant_common.integration.outbox import enqueue, outbound
outbound("IF-PMS-02", path="/if/v1/pms/projects")                 # 모듈이 한 번 등록(interfaces/ 폴더)
enqueue("IF-PMS-02", pjt.pjt_no, payload, src=("pj_project", pjt.pjt_seq), sec_grade=pjt.sec_grade)
```

- `enqueue`는 원천 저장과 같은 트랜잭션에서 쌓는다. 같은 (인터페이스, 연동 키)의 `대기` 건이 있으면 옛 건을 `취소`한다.
- `dispatch_due()`(예약 작업 `연동 대기열 송신`)가 `대기`이고 다음시도일시가 지난 건을 생성 순서대로 보낸다.
  같은 실행 안에서는 등록할 때 준 `rank`(사업단위 → 부서 → 사원 …) 순서를 먼저 지킨다.
- 2xx 성공. 5xx·시간 초과·연결 오류는 `try_count`+1, 다음 시도 = 지금 + 첫 간격 × 2^(try_count−1),
  최대 횟수에 이르면 `실패`. 4xx는 업무 거절이라 재시도 없이 바로 `실패`.
- 시도마다 새 요청 ID로 보낸다(`IfClient.request`에 요청 ID를 넘기지 않는다). 같은 건이 두 번 반영되는 것은 받는 쪽의
  연동 키·통지 순번이 막는다. 409 `duplicate_request`는 재시도하지 않고 `실패`로 두며 `last_error` 앞에
  "같은 요청 ID 재사용(송신 결함)…"을 붙인다(`client.failure_note`).
- 받은 건의 보류: 받는 처리가 `hold_inbound(사유)`를 돌려주면 방향 `받음`, 상태 `보류`로 남는다.
  `release_hold(사유)`가 `대기`로 돌리면 송신 작업이 받는 처리를 다시 부른다.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from .. import clock
from ..codes import code
from ..db.engine import current_session
from ..settings import logical_env_int
from ..system import cfg
from . import accounts
from .client import IfClient, failure_note
from .iflog import body_for_log, result_value, write_if_log

DEFAULT_RETRY_MAX = 6
DEFAULT_FIRST_MIN = 1
STALE_PROCESSING_MIN = 15  # 이 시간이 지나도록 `처리중`인 건은 실행이 죽은 것으로 보고 `대기`로 되살린다
log = logging.getLogger("plant.outbox")


@dataclass
class OutboundRoute:
    if_no: str
    path: str | Callable[[dict], str]
    method: str = "POST"
    rank: Callable[[dict], int] | None = None
    # 응답을 받은 뒤 부를 처리(예: IF-PMS-02 422면 사용자 동기화를 쌓는다). (session, outbox 행, 응답)
    on_response: Callable[[Session, Any, Any], None] | None = None


ROUTES: dict[str, OutboundRoute] = {}


def outbound(if_no: str, *, path: str | Callable[[dict], str], method: str = "POST",
             rank: Callable[[dict], int] | None = None,
             on_response: Callable[[Session, Any, Any], None] | None = None) -> OutboundRoute:
    r = OutboundRoute(if_no, path, method, rank, on_response)
    ROUTES[if_no] = r
    return r


def state_code(name: str) -> str:
    return code(cfg().major("outbox_state"), name)


def _direction(name: str) -> str:
    return accounts.direction_code(name)


def peer_name_of(if_no: str) -> str:
    c = cfg()
    if c.peer_of_if:
        return c.peer_of_if(if_no)
    raise RuntimeError("SystemConfig.peer_of_if가 없습니다.")


def enqueue(
    if_no: str,
    if_key: str,
    payload: Any,
    src: tuple[str, int | None] | None = None,
    sec_grade: Any = None,
    *,
    session: Session | None = None,
    job_run_seq: int | None = None,
    direction: str = "보냄",
    state: str = "대기",
    hold_reason: str | None = None,
) -> Any:
    s = session or current_session()
    c = cfg()
    b = c.b("outbox")
    wait = state_code("대기")
    dir_cd = _direction(direction)
    # 같은 연동 키의 아직 보내지 않은 옛 건은 취소(받은 건이면 보류 건도 취소, 7.10절)
    old_states = [wait] + ([state_code("보류")] if direction == "받음" else [])
    for old in s.scalars(
        select(b.model)
        .where(b.col("if_no") == if_no)
        .where(b.col("if_key") == if_key)
        .where(b.col("direction") == dir_cd)
        .where(b.col("state").in_(old_states))
    ):
        b.set(old, "state", state_code("취소"))
        b.set(old, "last_error", "같은 연동 키의 새 건으로 대체")
    row = b.new(
        direction=dir_cd,
        if_no=if_no,
        peer_system=code(c.major("peer_system"), peer_name_of(if_no)),
        if_key=str(if_key)[:100],
        src_table=src[0] if src else None,
        src_seq=src[1] if src else None,
        payload=json.dumps(payload, ensure_ascii=False, default=str),
        sec_grade=sec_grade,
        state=state_code(state),
        hold_reason=hold_reason,
        try_count=0,
        next_try_at=clock.now(),
        job_run_seq=job_run_seq,
        created_at=clock.now(),
    )
    s.add(row)
    s.flush()
    return row


@dataclass
class DispatchStats:
    picked: int = 0
    success: int = 0
    retry: int = 0
    failed: int = 0
    held: int = 0
    errors: list[str] = field(default_factory=list)


def _due_rows(s: Session, limit: int) -> list[Any]:
    b = cfg().b("outbox")
    rows = s.scalars(
        select(b.model)
        .where(b.col("state") == state_code("대기"))
        .where(b.col("next_try_at") <= clock.now())
        .order_by(b.col("outbox_seq"))
        .limit(limit)
    ).all()

    def rank(r: Any) -> tuple[int, int]:
        route = ROUTES.get(b.get(r, "if_no"))
        rk = 0
        if route and route.rank:
            try:
                rk = route.rank(json.loads(b.get(r, "payload") or "{}"))
            except Exception:
                rk = 0
        return (rk, b.get(r, "outbox_seq"))

    return sorted(rows, key=rank)


def _revive_stale(max_try: int) -> None:
    """실행이 죽어 `처리중`에 남은 건을 되살린다: 일정 시간이 지난 `처리중`은 `대기`로(시도 횟수 +1, 한도면 `실패`)."""
    c = cfg()
    b = c.b("outbox")
    limit = clock.now() - timedelta(minutes=STALE_PROCESSING_MIN)
    with c.database.session() as s:
        stale = s.scalars(
            select(b.model)
            .where(b.col("state") == state_code("처리중"))
            .where(or_(b.col("last_try_at").is_(None), b.col("last_try_at") < limit))
        ).all()
        for row in stale:
            tries = int(b.get(row, "try_count") or 0) + 1
            b.set(row, "try_count", tries)
            if tries >= max_try:
                _fail(row, "처리 중에 멈춘 건이 시도 한도에 이르렀습니다.")
            else:
                b.set(row, "state", state_code("대기"))
                b.set(row, "next_try_at", clock.now())
                b.set(row, "last_error", "처리 중에 멈춘 건을 되살렸습니다.")


def _claim(oid: int) -> bool:
    """`대기` 건을 조건부 UPDATE로 `처리중`으로 바꾸고 바로 커밋한다. 다른 실행이 먼저 가져갔으면 False."""
    c = cfg()
    b = c.b("outbox")
    with c.database.session() as s:
        res = s.execute(
            update(b.model)
            .where(b.col("outbox_seq") == oid, b.col("state") == state_code("대기"))
            .values({b.attr_name("state"): state_code("처리중"), b.attr_name("last_try_at"): clock.now()})
        )
        return (res.rowcount or 0) == 1


def _mark_error(oid: int, exc: Exception, stats: DispatchStats) -> None:
    """한 건의 처리가 예외를 내면 그 건만 `실패`로 닫는다(다음 건은 계속). 예외 원문은 서버 로그로만 보낸다."""
    c = cfg()
    b = c.b("outbox")
    log.error("연동 대기열 처리 오류 outbox_seq=%s", oid, exc_info=exc)
    generic = f"{type(exc).__name__}: 송신 처리 중 오류가 났습니다(서버 로그 참고)."
    stats.failed += 1
    try:
        with c.database.session() as s:
            row = s.get(b.model, oid)
            if row is None:
                return
            b.set(row, "try_count", int(b.get(row, "try_count") or 0) + 1)
            _fail(row, generic)
            write_if_log(session=s, direction=b.get(row, "direction"), if_no=b.get(row, "if_no"),
                         peer_system=b.get(row, "peer_system"), if_key=b.get(row, "if_key"), outbox_seq=oid,
                         job_run_seq=b.get(row, "job_run_seq"), started_at=clock.now_ms(),
                         agent_result=result_value("실패"), agent_detail=generic)
    except Exception:
        log.exception("연동 대기열 실패 표시도 하지 못했습니다 outbox_seq=%s", oid)


def dispatch_due(*, limit: int = 200, job_run_seq: int | None = None) -> DispatchStats:
    """대기 건을 보낸다. 건마다 따로 커밋한다(한 건의 실패가 다른 건을 되돌리지 않게).

    건을 `처리중`으로 바꾼 것을 먼저 커밋한 뒤 보내므로 실행이 겹쳐도 같은 건을 두 번 보내지 않는다.
    한 건이 예외를 내도 그 건만 `실패`로 닫고 다음 건으로 넘어간다.
    """
    c = cfg()
    b = c.b("outbox")
    stats = DispatchStats()
    with c.database.session() as s:
        max_try = logical_env_int("if_retry_max", DEFAULT_RETRY_MAX, session=s)
        first_min = logical_env_int("if_retry_first_min", DEFAULT_FIRST_MIN, session=s)
        # 첫 재시도 간격을 초 단위로 두는 시스템(PMS `01.if.retry_first_sec`)은 env_keys에 `if_retry_first_sec`을 준다.
        first_sec = (logical_env_int("if_retry_first_sec", DEFAULT_FIRST_MIN * 60, session=s)
                     if "if_retry_first_sec" in cfg().env_keys else None)
    _revive_stale(max_try)
    with c.database.session() as s:
        ids = [b.get(r, "outbox_seq") for r in _due_rows(s, limit)]
    for oid in ids:
        if not _claim(oid):
            continue
        stats.picked += 1
        before = (stats.success, stats.retry, stats.failed, stats.held)
        try:
            with c.database.session() as s:
                row = s.get(b.model, oid)
                if row is None:
                    continue
                if b.get(row, "direction") == _direction("받음"):
                    _reprocess_inbound(s, row, stats)
                else:
                    _send(s, row, stats, max_try, first_min, job_run_seq, first_sec)
        except Exception as e:  # 이 건의 변경은 되돌려졌다. 세어 둔 것도 되돌리고 실패 한 건으로 센다.
            stats.success, stats.retry, stats.failed, stats.held = before
            _mark_error(oid, e, stats)
    return stats


def _send(s: Session, row: Any, stats: DispatchStats, max_try: int, first_min: int, job_run_seq: int | None,
          first_sec: int | None = None) -> None:
    b = cfg().b("outbox")
    if_no = b.get(row, "if_no")
    payload = json.loads(b.get(row, "payload") or "null")
    route = ROUTES.get(if_no)
    started = clock.now_ms()
    peer_cd = b.get(row, "peer_system")
    log = dict(direction=_direction("보냄"), if_no=if_no, peer_system=peer_cd, if_key=b.get(row, "if_key"),
               outbox_seq=b.get(row, "outbox_seq"), job_run_seq=job_run_seq or b.get(row, "job_run_seq"),
               started_at=started)
    body_text, summarized = body_for_log(if_no, b.get(row, "if_key"), payload, b.get(row, "sec_grade"))
    log.update(body=body_text, body_is_summary=summarized)
    if route is None:
        _fail(row, f"송신 경로가 등록되지 않은 인터페이스입니다: {if_no}")
        stats.failed += 1
        write_if_log(session=s, agent_result=result_value("실패"), agent_detail=b.get(row, "last_error"), **log)
        return
    account = accounts.send_account_for(s, peer_name_of(if_no))
    if account is None or if_no not in accounts.allowed_ifs(account):
        _fail(row, f"{peer_name_of(if_no)}로 보낼 연동 계정(보냄)이 없거나 {if_no}가 허용되지 않았습니다.")
        stats.failed += 1
        write_if_log(session=s, agent_result=result_value("실패"), agent_detail=b.get(row, "last_error"), **log)
        return
    ab = cfg().b("if_account")
    client = IfClient(base_url=ab.get(account, "base_url") or "", account_id=ab.get(account, "account_id"),
                      sign_key=accounts.sign_key_for_send(account))
    path = route.path(payload) if callable(route.path) else route.path
    resp = client.request(route.method, path, payload=payload)
    ab.set(account, "last_used_at", clock.now())
    log.update(request_id=resp.request_id, account_id=ab.get(account, "account_id"), http_status=resp.status,
               elapsed_ms=resp.elapsed_ms)
    detail = _detail(resp)
    if resp.ok:
        b.set(row, "state", state_code("성공"))
        b.set(row, "done_at", clock.now())
        b.set(row, "last_error", None)
        stats.success += 1
        warn = None
        if isinstance(resp.body, dict) and resp.body.get("warnings"):
            warn = "; ".join(str(w) for w in resp.body["warnings"])
        # 2xx여도 상대가 일부 행을 거절했으면(`errors`, `result: partial`) 성공으로 닫되 기록에 남긴다.
        # 경로별 on_response가 있는 인터페이스(예: IF-PMS-01 미처리 키)는 그 처리가 맡는다.
        peer_warn = None if route.on_response else _peer_warning(resp.body)
        if peer_warn:
            b.set(row, "last_error", peer_warn)
            warn = f"{warn}; {peer_warn}" if warn else peer_warn
        write_if_log(session=s, agent_result=result_value("경고" if warn else "성공"), agent_detail=detail,
                     warn_detail=warn, **log)
    elif resp.retryable:
        tries = int(b.get(row, "try_count") or 0) + 1
        b.set(row, "try_count", tries)
        b.set(row, "last_error", detail)
        if tries >= max_try:
            b.set(row, "state", state_code("실패"))
            stats.failed += 1
        else:
            b.set(row, "state", state_code("대기"))
            delay = (timedelta(seconds=first_sec * 2 ** (tries - 1)) if first_sec is not None
                     else timedelta(minutes=first_min * 2 ** (tries - 1)))
            b.set(row, "next_try_at", clock.now() + delay)
            stats.retry += 1
        write_if_log(session=s, agent_result=result_value("실패"), agent_detail=detail, **log)
    else:
        # 4xx: 업무 거절. 간격 재시도를 하지 않는다.
        b.set(row, "try_count", int(b.get(row, "try_count") or 0) + 1)
        _fail(row, detail)
        stats.failed += 1
        write_if_log(session=s, agent_result=result_value("실패"), agent_detail=detail, **log)
    if route.on_response:
        route.on_response(s, row, resp)


def _peer_warning(body: Any) -> str | None:
    """2xx 응답 본문의 부분 실패 요약. JSON 객체가 아니거나 `errors`가 비고 `result`가 partial이 아니면 None."""
    if not isinstance(body, dict):
        return None
    errs = body.get("errors")
    errs = errs if isinstance(errs, list) else []
    if not errs and body.get("result") != "partial":
        return None
    parts = []
    for e in errs[:5]:
        if isinstance(e, dict):
            parts.append(" ".join(str(e[k]) for k in ("key", "code", "message") if e.get(k)) or json.dumps(e, ensure_ascii=False))
        else:
            parts.append(str(e))
    more = f" 외 {len(errs) - 5}건" if len(errs) > 5 else ""
    return f"상대 경고: {'partial ' if body.get('result') == 'partial' else ''}errors {len(errs)}건 ({'; '.join(parts)}{more})"[:1000]


def _detail(resp) -> str:
    if resp.status is None:
        return resp.error or "연결 오류"
    if isinstance(resp.body, dict):
        msg = resp.body.get("message") or resp.body.get("result")
        code_ = resp.body.get("code")
        # 409 duplicate_request는 업무 거절이 아니라 송신 결함(또는 재생)이다: 문구 앞에 드러낸다(연동 계약 6절 "재처리")
        return failure_note(resp, f"HTTP {resp.status} {code_ or ''} {msg or ''}".strip()[:1000])
    return f"HTTP {resp.status} {resp.text[:500]}"


def _fail(row: Any, reason: str) -> None:
    b = cfg().b("outbox")
    b.set(row, "state", state_code("실패"))
    b.set(row, "last_error", reason[:1000])


def _reprocess_inbound(s: Session, row: Any, stats: DispatchStats) -> None:
    from .inbound import process_held

    outcome = process_held(s, row)
    if outcome == "success":
        stats.success += 1
    elif outcome == "held":
        stats.held += 1
    else:
        stats.failed += 1


# ---------- 사람의 조작 (연동대기열조회, ERP 01 5.59절) ----------

def resend(row: Any) -> None:
    """실패·보류 → 대기, 시도횟수 0. 받음 행은 송신 작업이 받는 처리를 다시 부른다."""
    b = cfg().b("outbox")
    if b.get(row, "state") not in (state_code("실패"), state_code("보류")):
        from ..errors import Conflict

        raise Conflict("실패나 보류 건만 재전송할 수 있습니다.")
    b.set(row, "state", state_code("대기"))
    b.set(row, "try_count", 0)
    b.set(row, "next_try_at", clock.now())


def hold(row: Any) -> None:
    b = cfg().b("outbox")
    if b.get(row, "state") != state_code("대기"):
        from ..errors import Conflict

        raise Conflict("대기 건만 보류할 수 있습니다.")
    b.set(row, "state", state_code("보류"))
    b.set(row, "hold_reason", "수동")


def cancel(row: Any) -> None:
    b = cfg().b("outbox")
    if b.get(row, "state") not in (state_code("대기"), state_code("보류"), state_code("실패")):
        from ..errors import Conflict

        raise Conflict("대기·보류·실패 건만 취소할 수 있습니다.")
    b.set(row, "state", state_code("취소"))


def release_hold(reason: str, *, session: Session | None = None) -> int:
    """마감을 푼 쪽이 부른다: 그 사유로 보류된 받은 건을 대기로 돌린다. 돌린 건수."""
    s = session or current_session()
    b = cfg().b("outbox")
    n = 0
    for row in s.scalars(
        select(b.model)
        .where(b.col("direction") == _direction("받음"))
        .where(b.col("state") == state_code("보류"))
        .where(b.col("hold_reason") == reason)
    ):
        b.set(row, "state", state_code("대기"))
        b.set(row, "next_try_at", clock.now())
        n += 1
    s.flush()
    return n


def held_count(reason_prefix: str | None = None, *, session: Session | None = None) -> int:
    s = session or current_session()
    b = cfg().b("outbox")
    q = select(b.model).where(b.col("direction") == _direction("받음")).where(b.col("state") == state_code("보류"))
    if reason_prefix:
        q = q.where(b.col("hold_reason").like(f"{reason_prefix}%"))
    return len(s.scalars(q).all())
