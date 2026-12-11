"""연동 송신 장치: 대기열, 이벤트 순번, 순서 송신, 재시도, 결과 리스너, 뒤 순번 취소, 바로 보내기 (01 4.6·7.13절).

공용 `plant_common.integration.outbox`는 같은 연동 키의 옛 건을 취소하고(그룹웨어 IF-GW-03은 다르다), `seq_no`·`method`·`path`·
`wait_prev_yn`을 채우지 않고, 앞 순번을 기다리지 않으며, 송신 결과를 알려 주지 않는다. 그룹웨어 것을 따로 만든다.

```python
outbox_seq = if_enqueue("IF-GW-03", str(appr_doc_id), payload, "ap_doc", doc_seq, sec_grade)   # 원천 저장과 같은 트랜잭션
if_dispatch_soon(outbox_seq)                       # 커밋 뒤 그 건 하나를 바로 한 번(상신 이벤트만)

@if_result_listener("IF-GW-03")
def on_sent(outbox_seq, if_key, seq_no, outcome, http_status, resp_summary): ...   # 별도 트랜잭션
```

송신 한 번은 세 트랜잭션이다: ① 건을 `처리중`으로 잡고(커밋) ② HTTP 호출(트랜잭션 밖) ③ 결과·기록 저장(커밋). 그 뒤 리스너를 부른다.
그래서 두 곳이 같은 건을 동시에 보내지 않고, 느린 호출이 DB 잠금을 쥐지 않는다. 처리중으로 10분 넘게 멈춘 건은 다음 송신 때 대기로 돌린다.

재시도(연동 계약 6절, 7.13절): 5xx·시간 초과·연결 오류만 `if.retry_first_min` × 2^(n−1)분 뒤(1·2·4·8·16·32분),
`if.retry_max`(6)회까지 다시 보낸다. 4xx는 업무 거절이라 바로 `실패`.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy import event, exists, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.audit import log_change
from plant_common.codes import code, code_name
from plant_common.db import current_session
from plant_common.errors import Conflict
from plant_common.integration.client import IfClient, IfResponse, failure_note
from plant_common.integration.iflog import body_for_log
from plant_common.system import cfg

from ..sy.services import env, env_int
from . import keys
from .inbound import reprocess_held
from .models import IfAccount, IfKeyState, IfLog, IfOutbox
from .notify import _notify

log = logging.getLogger("gw.ifm.outbound")

STUCK_MIN = 10
GRADE_NAMES = {1: "공개", 2: "사내", 3: "대외비", 4: "통제기술"}

# 송신 경로(9.3절). 인터페이스 번호 → (방식, 경로). 주소 앞부분은 환경설정 `if.erp_base_url`이다.
OUTBOUND: dict[str, tuple[str, str]] = {"IF-GW-03": ("POST", "/if/v1/gw/approval-events")}
# 이벤트 순번을 싣는 인터페이스 → 본문 항목 이름(7.13절 "통지 순번")
SEQUENCED: dict[str, str] = {"IF-GW-03": "event_serl"}


def if_outbound(if_no: str, path: str, method: str = "POST", *, seq_field: str | None = None) -> None:
    """송신 경로를 더한다(IF-GW-03은 이미 있다). `seq_field`를 주면 그 인터페이스는 연동 키마다 순번을 매겨 순서대로 보낸다."""
    OUTBOUND[if_no] = (method.upper(), path)
    if seq_field:
        SEQUENCED[if_no] = seq_field


def _st(name: str) -> str:
    return code("1514", name)


def _grade(g: Any) -> str | None:
    if g is None or g == "":
        return None
    if isinstance(g, int):
        return code("1508", GRADE_NAMES[g]) if g in GRADE_NAMES else None
    return str(g)


# ================================================================ 순번


def _key_state(s: Session, if_no: str, if_key: str, *, create: bool) -> IfKeyState | None:
    st = s.execute(select(IfKeyState).where(IfKeyState.if_no == if_no, IfKeyState.if_key == if_key)
                   .with_for_update()).scalar_one_or_none()
    if st is None and create:
        st = IfKeyState(if_no=if_no, if_key=if_key, last_sent_seq=0, last_sent_ok_seq=0, updated_at=clock.now())
        s.add(st)
        s.flush()
    return st


def if_next_seq(if_no: str, if_key: str, *, session: Session | None = None) -> int:
    """연동 키(결재 문서)마다 1부터 하나씩 오르는 보낸 순번. 취소된 건의 순번은 다시 쓰지 않는다."""
    s = session or current_session()
    st = _key_state(s, if_no, str(if_key)[:100], create=True)
    st.last_sent_seq += 1
    st.updated_at = clock.now()
    s.flush()
    return st.last_sent_seq


def if_seq_ok(if_no: str, if_key: str, seq: int, *, session: Session | None = None) -> bool:
    """받은 순번(IF-GW-04 회신 순번)이 이미 반영한 순번보다 크면 True이고 그 순번을 기록한다. 같거나 작으면 False(반영하지 않고
    기록만 남긴다). 기록은 부른 쪽의 트랜잭션에서 한다(받는 처리가 실패해 롤백되면 순번도 되돌아간다)."""
    s = session or current_session()
    st = _key_state(s, if_no, str(if_key)[:100], create=True)
    if seq is None or (st.last_recv_seq is not None and int(seq) <= st.last_recv_seq):
        return False
    st.last_recv_seq = int(seq)
    st.last_recv_changed_at = clock.now()
    st.updated_at = clock.now()
    s.flush()
    return True


def _prior_pending(s: Session, if_no: str, if_key: str, seq_no: int) -> bool:
    """앞 순번이 `성공`도 `취소`도 아니어서 기다려야 하는가. 취소된 건은 보내지 않을 것이라 기다리지 않는다."""
    return bool(s.scalar(select(exists().where(
        IfOutbox.if_no == if_no, IfOutbox.if_key == if_key, IfOutbox.direction == code("1515", "보냄"),
        IfOutbox.seq_no < seq_no, ~IfOutbox.state.in_([_st("성공"), _st("취소")])))))


# ================================================================ 대기열 넣기


def if_enqueue(if_no: str, if_key: str, payload: Any, src_table: str | None = None, src_seq: int | None = None,
               sec_grade: Any = None, *, session: Session | None = None, job_run_seq: int | None = None) -> int:
    """대기열에 쌓는다(원천 저장과 같은 트랜잭션). `outbox_seq`를 돌려준다.

    IF-GW-03은 연동 키마다 `seq_no`를 매겨 본문의 `event_serl`에 넣는다. 이벤트는 쌓이는 사건이라 같은 키의 옛 건을 취소하지
    않는다. 04가 `if_next_seq`로 순번을 먼저 받아 본문 `event_serl`에 넣어 두었으면 그 순번을 그대로 쓴다.
    """
    s = session or current_session()
    route = OUTBOUND.get(if_no)
    if route is None:
        raise LookupError(f"송신 경로가 등록되지 않은 인터페이스입니다: {if_no}")
    key = str(if_key)[:100]
    seq: int | None = None
    if if_no in SEQUENCED:
        fld = SEQUENCED[if_no]
        pre = payload.get(fld) if isinstance(payload, dict) else None
        st = _key_state(s, if_no, key, create=False)
        reserved = (isinstance(pre, int) and st is not None and 1 <= pre <= st.last_sent_seq and not s.scalar(
            select(exists().where(IfOutbox.if_no == if_no, IfOutbox.if_key == key, IfOutbox.seq_no == pre))))
        seq = pre if reserved else if_next_seq(if_no, key, session=s)
        if isinstance(payload, dict):
            payload = {**payload, fld: seq}
    now = clock.now()
    row = IfOutbox(direction=code("1515", "보냄"), if_no=if_no, if_key=key, seq_no=seq, src_table=src_table, src_seq=src_seq,
                   method=route[0], path=route[1], payload=json.dumps(payload, ensure_ascii=False, default=str),
                   sec_grade=_grade(sec_grade), state=_st("대기"), try_count=0, next_try_at=now, created_at=now,
                   job_run_seq=job_run_seq, wait_prev_yn=bool(seq and _prior_pending(s, if_no, key, seq)))
    s.add(row)
    s.flush()
    return row.outbox_seq


# ================================================================ 커밋 뒤 처리


def _after_commit(session: Session, fn: Callable[[], None]) -> None:
    """이 트랜잭션이 커밋된 뒤 한 번 `fn`을 부른다. 롤백되면 부르지 않는다. `fn`의 오류는 삼킨다(송신 결과가 아니라 부수 동작).

    SQLAlchemy는 SAVEPOINT를 풀 때(`begin_nested()` 블록 끝)도 `after_commit`을 부른다. 그때는 바깥 트랜잭션이 아직 커밋되지 않아
    새 세션이 건을 못 찾거나 SQLite 파일 DB에서 `database is locked`가 나고, 한 번만 부르는 처리가 거기서 소모돼 진짜 커밋 뒤에는 돌지 않는다.
    그래서 SAVEPOINT 해제는 건너뛰고 맨 바깥 트랜잭션이 커밋될 때만 부른다."""
    done = [False]

    def on_commit(_s):
        if done[0] or _s.in_nested_transaction():
            return
        done[0] = True
        try:
            fn()
        except Exception:
            log.exception("커밋 뒤 처리 오류")

    def on_rollback(_s):
        done[0] = True

    event.listen(session, "after_commit", on_commit)
    event.listen(session, "after_rollback", on_rollback)


def if_dispatch_soon(outbox_seq: int, *, session: Session | None = None) -> None:
    """부른 트랜잭션이 커밋된 뒤 그 건 하나를 바로 한 번 보내 본다. 앞 순번 대기 규칙은 그대로 지킨다.
    실패하면 보통 대기열(재시도 간격)로 돌아간다."""
    _after_commit(session or current_session(), lambda: attempt(outbox_seq, honor_next_try=False))


# ================================================================ 송신 결과 리스너


LISTENERS: dict[str, list[Callable[..., None]]] = {}


def if_result_listener(if_no: str):
    """송신 시도가 끝날 때마다 `fn(outbox_seq, if_key, seq_no, outcome, http_status, resp_summary)`를 부른다.
    `outcome`은 `성공`·`재시도`·`실패`·`취소`. 송신 처리와 별도 트랜잭션이라 `fn`이 실패해도 송신 결과는 바뀌지 않는다."""

    def deco(fn):
        lst = LISTENERS.setdefault(if_no, [])
        lst[:] = [f for f in lst if (f.__module__, f.__qualname__) != (fn.__module__, fn.__qualname__)] + [fn]
        return fn

    return deco


def fire_listeners(if_no: str, outbox_seq: int, if_key: str, seq_no: int | None, outcome: str, http_status: int | None,
                   resp_summary: str | None) -> list[str]:
    """리스너마다 별도 트랜잭션으로 부른다. 실패한 리스너의 오류 문구 목록을 돌려준다(송신 작업의 실행 기록에 남는다)."""
    errs: list[str] = []
    for fn in list(LISTENERS.get(if_no, [])):
        try:
            with ctxmod.use(actor_kind="system", actor_label=f"송신결과:{if_no}"), cfg().database.session():
                fn(outbox_seq, if_key, seq_no, outcome, http_status, resp_summary)
        except Exception as e:
            log.exception("송신 결과 리스너 오류: %s", fn.__qualname__)
            errs.append(f"{fn.__qualname__}: {type(e).__name__}: {e}"[:300])
    return errs


# ================================================================ 송신


@dataclass
class DispatchStats:
    picked: int = 0
    success: int = 0
    retry: int = 0
    failed: int = 0
    held: int = 0
    blocked: int = 0
    listener_errors: list[str] = field(default_factory=list)


def _summary_of(resp: IfResponse) -> str:
    if resp.status is None:
        return (resp.error or "연결 오류")[:500]
    if isinstance(resp.body, dict):
        return json.dumps({k: resp.body[k] for k in ("result", "code", "message", "processed", "warnings") if k in resp.body},
                          ensure_ascii=False, default=str)[:500]
    return (resp.text or "")[:500]


def _detail(resp: IfResponse) -> str:
    if resp.status is None:
        return resp.error or "연결 오류"
    if isinstance(resp.body, dict):
        # 409 duplicate_request는 업무 거절이 아니라 송신 결함(또는 재생)이다: 앞에 드러낸다(연동 계약 6절 "재처리")
        return failure_note(resp, f"HTTP {resp.status} {resp.body.get('code') or ''} {resp.body.get('message') or resp.body.get('result') or ''}".strip()[:1000])
    return f"HTTP {resp.status} {(resp.text or '')[:500]}"


def send_account(s: Session) -> IfAccount | None:
    """ERP로 보낼 계정(방향 보냄, 상대시스템 ERP). 쓸 수 있는지는 부른 쪽이 `unusable_reason`으로 본다."""
    return s.scalars(select(IfAccount).where(IfAccount.direction == code("1515", "보냄"),
                                             IfAccount.peer_system == code("1516", "ERP"),
                                             IfAccount.use_yn == True).order_by(IfAccount.acct_seq)).first()  # noqa: E712


def _stuck_to_wait() -> None:
    with cfg().database.session() as s:
        cut = clock.now() - timedelta(minutes=STUCK_MIN)
        for r in s.scalars(select(IfOutbox).where(IfOutbox.state == _st("처리중"), IfOutbox.last_try_at < cut)):
            r.state, r.last_error = _st("대기"), "처리 중에 멈춘 건을 다시 대기로 돌렸습니다."


def attempt(oid: int, *, job_run_seq: int | None = None, honor_next_try: bool = True,
            stats: DispatchStats | None = None) -> str | None:
    """보낼 건 하나를 한 번 보낸다. 결과(`성공`·`재시도`·`실패`) 또는 건너뜀이면 None. 앞 순번 대기면 `대기`."""
    c = cfg()
    ab_if = None
    # ① 잡기
    with ctxmod.use(actor_kind="system", actor_label="연동 송신"), c.database.session() as s:
        row = s.get(IfOutbox, oid)
        if row is None or row.state != _st("대기") or row.direction != code("1515", "보냄"):
            return None
        if honor_next_try and row.next_try_at is not None and row.next_try_at > clock.now():
            return None
        if row.seq_no is not None and _prior_pending(s, row.if_no, row.if_key, row.seq_no):
            row.wait_prev_yn = True
            if stats:
                stats.blocked += 1
            return "대기"
        row.wait_prev_yn = False
        row.state, row.last_try_at = _st("처리중"), clock.now()
        snap = dict(if_no=row.if_no, if_key=row.if_key, seq_no=row.seq_no, method=row.method or "POST", path=row.path,
                    payload=json.loads(row.payload) if row.payload else None, sec_grade=row.sec_grade,
                    job_run_seq=job_run_seq or row.job_run_seq)
        acct = send_account(s)
        why = keys.unusable_reason(acct) if acct is not None else "ERP로 보낼 연동 계정(보냄)이 없습니다."
        if acct is not None and not why and snap["if_no"] not in {x.strip() for x in (acct.allowed_if or "").split(",")}:
            why = f"연동 계정 {acct.account_id}에 {snap['if_no']}가 허용되지 않았습니다."
        base_url = (env("if.erp_base_url", None, session=s) or (acct.base_url if acct else None) or "").strip()
        if not why and not base_url:
            why = "ERP 연동 주소(if.erp_base_url)가 없습니다."
        if not why:
            ab_if = dict(account_id=acct.account_id, sign_key=keys.sign_key_for_send(acct), base_url=base_url,
                         timeout=float(env_int("if.http_timeout_sec", 30, session=s)))
        max_try = env_int("if.retry_max", 6, session=s)
        first_min = env_int("if.retry_first_min", 1, session=s)
    started = clock.now_ms()
    # ② 호출 (트랜잭션 밖)
    resp: IfResponse | None = None
    if ab_if is not None:
        resp = IfClient(base_url=ab_if["base_url"], account_id=ab_if["account_id"], sign_key=ab_if["sign_key"],
                        timeout=ab_if["timeout"]).request(snap["method"], snap["path"], payload=snap["payload"])
    # ③ 결과 저장
    with ctxmod.use(actor_kind="system", actor_label="연동 송신"), c.database.session() as s:
        row = s.get(IfOutbox, oid)
        body_text, summarized = body_for_log(snap["if_no"], snap["if_key"], snap["payload"], snap["sec_grade"])
        tries = (row.try_count or 0) + 1
        row.try_count = tries
        lg = dict(direction=code("1515", "보냄"), call_kind=code("1518", "대기열"), if_no=snap["if_no"], if_key=snap["if_key"],
                  outbox_seq=oid, job_run_seq=snap["job_run_seq"], started_at=started, ended_at=clock.now_ms(),
                  body=body_text, body_is_summary=summarized, created_at=clock.now(),
                  account_id=ab_if["account_id"] if ab_if else None)
        if resp is None:  # 보낼 수 없다: 계정·키·주소 문제. 간격 재시도로 풀리지 않으므로 바로 실패
            outcome, row.state, row.last_error = "실패", _st("실패"), why[:1000]
            lg.update(agent_result=_result("실패"), agent_detail=why, gw_result=_result("실패"), gw_detail="대기열: 실패",
                      elapsed_ms=0, error_count=1)
            summary, status = why[:500], None
        else:
            lg.update(request_id=resp.request_id, http_status=resp.status, elapsed_ms=resp.elapsed_ms)
            summary, status = _summary_of(resp), resp.status
            detail = _detail(resp)
            if resp.ok:
                outcome, row.state, row.done_at, row.last_error = "성공", _st("성공"), clock.now(), None
                warns = resp.body.get("warnings") if isinstance(resp.body, dict) else None
                warn = "; ".join(str(w) for w in warns) if warns else None
                lg.update(agent_result=_result("경고" if warn else "성공"), agent_detail=(warn or detail), warn_detail=warn,
                          gw_result=_result("성공"), gw_detail="대기열: 성공", processed_count=1)
                if snap["seq_no"] is not None:
                    st = _key_state(s, snap["if_no"], snap["if_key"], create=True)
                    st.last_sent_ok_seq = max(st.last_sent_ok_seq or 0, snap["seq_no"])
                    st.updated_at = clock.now()
            elif resp.retryable and tries <= max_try:
                wait = first_min * 2 ** (tries - 1)
                outcome, row.state, row.last_error = "재시도", _st("대기"), detail
                row.next_try_at = clock.now() + timedelta(minutes=wait)
                lg.update(agent_result=_result("실패"), agent_detail=detail, gw_result=_result("경고"),
                          gw_detail=f"대기열: 재시도 {tries}회째, {wait}분 뒤", error_count=1)
            else:  # 4xx 업무 거절, 또는 재시도를 다 썼다
                outcome, row.state, row.last_error = "실패", _st("실패"), detail
                lg.update(agent_result=_result("실패"), agent_detail=detail, gw_result=_result("실패"),
                          gw_detail="대기열: 실패" + ("" if not resp.retryable else f"(재시도 {max_try}회를 다 썼습니다)"),
                          error_count=1)
        lg["agent_detail"] = (lg.get("agent_detail") or "")[:1000] or None
        s.add(IfLog(**lg))
        later = 0
        if outcome == "실패":
            if snap["seq_no"] is not None:
                later = len(s.scalars(select(IfOutbox.outbox_seq).where(
                    IfOutbox.if_no == snap["if_no"], IfOutbox.if_key == snap["if_key"], IfOutbox.seq_no > snap["seq_no"],
                    IfOutbox.state.in_([_st("대기"), _st("보류")]))).all())
            _notify("IF-FAILED", if_no=snap["if_no"], if_key=snap["if_key"], outbox_seq=oid, error=row.last_error,
                    http_status=status, waiting_later=later,
                    receivers=["SYSADMIN", "APPRADMIN"] if snap["if_no"] == "IF-GW-03" else ["SYSADMIN"])
    if stats is not None:
        stats.success += outcome == "성공"
        stats.retry += outcome == "재시도"
        stats.failed += outcome == "실패"
    errs = fire_listeners(snap["if_no"], oid, snap["if_key"], snap["seq_no"], outcome, status, summary)
    if stats is not None:
        stats.listener_errors += errs
    return outcome


def _result(name: str) -> str:
    return code("1517", name)


def dispatch_due(*, limit: int = 200, job_run_seq: int | None = None) -> DispatchStats:
    """대기 건을 보낸다(예약 작업 `IF.OUTBOX.DISPATCH`). 보낼 건은 생성 순서대로, 받은 보류 건은 받는 처리를 다시 부른다.
    건마다 따로 커밋하므로 한 건의 실패가 다른 건을 되돌리지 않는다."""
    c = cfg()
    st = DispatchStats()
    _stuck_to_wait()
    with c.database.session() as s:
        due = [(r.outbox_seq, r.direction) for r in s.scalars(
            select(IfOutbox).where(IfOutbox.state == _st("대기"), IfOutbox.next_try_at <= clock.now())
            .order_by(IfOutbox.outbox_seq).limit(limit))]
    recv = code("1515", "받음")
    for oid, direction in due:
        if direction == recv:
            out = reprocess_held(oid)
            if out:
                st.picked += 1
                st.success += out == "success"
                st.held += out == "held"
                st.failed += out == "failed"
            continue
        before = st.blocked
        out = attempt(oid, job_run_seq=job_run_seq, stats=st)
        if out and st.blocked == before:
            st.picked += 1
    return st


# ================================================================ 뒤 순번 취소, 사람의 조작 (5.21절)


def if_cancel_rest(if_no: str, if_key: str, from_seq: int, reason: str, *, session: Session | None = None) -> int:
    """같은 연동 키에서 순번이 `from_seq` 이상인 `대기`·`보류` 건을 `취소`로 바꾼다(데이터 변경 기록 `연동재처리`). 취소한 건수.
    순번은 다시 쓰지 않는다. 송신 결과 리스너를 부르지 않는다(부른 쪽이 이미 결과를 안다)."""
    s = session or current_session()
    n = 0
    for r in s.scalars(select(IfOutbox).where(
            IfOutbox.if_no == if_no, IfOutbox.if_key == str(if_key)[:100], IfOutbox.direction == code("1515", "보냄"),
            IfOutbox.seq_no >= from_seq, IfOutbox.state.in_([_st("대기"), _st("보류")])).order_by(IfOutbox.seq_no)):
        before = code_name(r.state)
        r.state, r.last_error = _st("취소"), (reason or "")[:1000]
        log_change("if_outbox", r.outbox_seq, "연동재처리", {"state": [before, "취소"], "reason": reason}, session=s)
        n += 1
    s.flush()
    return n


def resend_item(s: Session, row: IfOutbox) -> None:
    """[재발송]: 실패·보류 → 대기, 시도횟수 0. 받음 행은 송신 작업이 받는 처리를 다시 부른다."""
    if row.state not in (_st("실패"), _st("보류")):
        raise Conflict("실패나 보류 건만 재발송할 수 있습니다.")
    before = code_name(row.state)
    row.state, row.try_count, row.next_try_at = _st("대기"), 0, clock.now()
    if row.seq_no is not None:
        row.wait_prev_yn = _prior_pending(s, row.if_no, row.if_key, row.seq_no)
    log_change("if_outbox", row.outbox_seq, "연동재처리", {"state": [before, "대기"], "action": "재발송"}, session=s)


def hold_item(s: Session, row: IfOutbox) -> None:
    """[보류]: 대기 → 보류(사유 `수동`)."""
    if row.state != _st("대기"):
        raise Conflict("대기 건만 보류할 수 있습니다.")
    row.state, row.hold_reason = _st("보류"), "수동"
    log_change("if_outbox", row.outbox_seq, "연동재처리", {"state": ["대기", "보류"], "action": "보류"}, session=s)


def cancel_item(s: Session, row: IfOutbox) -> int:
    """[취소]: 대기·보류·실패 → 취소. IF-GW-03 건이면 같은 문서의 뒤 순번도 함께 취소하고(없으면 영원히 기다린다) `IF-FAILED`를
    결재관리자에게도 보낸다. 같은 문서의 뒤 순번을 취소한 건수를 돌려준다. 커밋 뒤 송신 결과 리스너를 `취소`로 부른다."""
    if row.state not in (_st("대기"), _st("보류"), _st("실패")):
        raise Conflict("대기·보류·실패 건만 취소할 수 있습니다.")
    before = code_name(row.state)
    row.state = _st("취소")
    log_change("if_outbox", row.outbox_seq, "연동재처리", {"state": [before, "취소"], "action": "취소"}, session=s)
    rest = 0
    if row.seq_no is not None:
        rest = if_cancel_rest(row.if_no, row.if_key, row.seq_no + 1, f"앞 순번 {row.seq_no}을 사람이 취소했습니다.", session=s)
        _notify("IF-FAILED", if_no=row.if_no, if_key=row.if_key, outbox_seq=row.outbox_seq, error="사람이 취소했습니다.",
                http_status=None, waiting_later=rest, receivers=["SYSADMIN", "APPRADMIN"])
    if row.direction == code("1515", "보냄"):
        a = (row.if_no, row.outbox_seq, row.if_key, row.seq_no)
        _after_commit(s, lambda: fire_listeners(a[0], a[1], a[2], a[3], "취소", None, "사람이 취소했습니다."))
    return rest
