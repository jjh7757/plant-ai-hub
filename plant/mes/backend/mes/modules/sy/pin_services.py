"""작업자 PIN 처리 (MES 01 7.5절 "PIN 모양·저장·발급·잠금 해제", 4.5절 PIN 상태, 6.3절 `sy_worker_pin`).

01-05 작업자등록의 [PIN 발급]·[PIN 초기화]·[PIN 잠금 해제]가 쓰고, 뒤의 POP 로그인(P01-02·P01-03)이 `verify_pin`·`change_pin`·
`validate_pin_shape`를 그대로 쓴다. 실패 횟수 세기와 잠그기(`register_pin_fail`·`lock_pin`)는 POP 구현 때 더했고(2026-12-09),
부르는 곳은 POP 로그인·반장 확인·PIN 변경·반장 잠금 해제(`pop_services.py`)와 퇴직·휴직 수신(`pop_services.pop_on_leave`)이다.

## 규약
- 세션은 위치 인자로 받지 않는다. 키워드 `session=`(없으면 지금 열린 세션). 커밋하지 않는다(`mes/core.py` 머리말).
- 저장은 Argon2id 해시(`plant_common.security`의 비밀번호 해시와 같은 함수)이고 **PIN 원문은 저장도 기록도 하지 않는다.** 원문은 `issue_pin`·`reset_pin`의
  반환값으로 한 번만 돌아온다(01-05가 액션 응답의 `show`로 한 번만 보인다).
- `by`는 발급·초기화·해제한 **사용자 키**(`ctx.user.user_seq`, 반장이 POP에서 풀면 반장의 사용자 키 또는 None)다. `sy_worker_pin.issued_by`·`unlock_by`에 들어간다.
  POP에서 반장이 풀 때는 `unlock_pin(..., by_worker_seq=반장의 worker_seq)`로 계정 변경 기록의 `actor_worker_seq`를 남긴다.
- 계정 변경 기록(1530): 발급·초기화 `PIN발급`, 작업자가 바꿈 `PIN변경`, 해제 `PIN잠금해제`. `detail`에 PIN·해시는 넣지 않는다.

## 서명
- `validate_pin_shape(pin, emp_no, history=(), *, session=None) -> list[str]` — 어긋난 이유 목록(비면 통과). `history`는 최근 PIN **해시** 목록.
- `assert_pin_shape(pin, emp_no, history=(), *, session=None) -> None` — 어긋나면 `Invalid`(422).
- `hash_pin(pin) -> str`, `verify_pin(hashed, pin) -> bool`.
- `pin_state(row) -> str` — `없음`·`임시`·`인증`·`잠김`.
- `issue_pin(worker_seq, by, *, session=None) -> str` — PIN이 없는 작업자에게 임시 PIN을 만든다. 이미 있으면 `Conflict`.
- `reset_pin(worker_seq, by, *, session=None) -> str` — 있는 PIN을 새 임시 PIN으로 바꾼다(잠금·실패 횟수도 푼다). 없으면 `Conflict`.
- `unlock_pin(worker_seq, by, *, by_worker_seq=None, session=None) -> None` — 실패 횟수 0, 잠금 해제. PIN이 없으면 `Conflict`.
- `change_pin(worker_seq, current, new, *, session=None) -> None` — 작업자가 PIN을 바꾼다. 현재 PIN이 틀리면 `PinMismatch`(`Invalid`의 하위, 실패 횟수는 부른 쪽이 센다),
  잠겨 있거나 PIN이 없으면 `Conflict`, 새 PIN이 모양·재사용 규칙에 어긋나면 `Invalid`. 성공하면 `인증`이 된다.
- `register_pin_fail(worker_seq, *, session=None) -> (이번에 잠겼는가, 남은 횟수)` — 실패 +1, `pop.pin_fail_limit`에 이르면 잠금 + `SY-PIN-LOCKED`.
- `reset_pin_fail(worker_seq, *, session=None)` — 맞는 PIN을 넣었을 때 실패 0.
- `lock_pin(worker_seq, *, reason, notify=True, session=None) -> bool` — 잠금(계정 변경 기록 `상태변경`). 퇴직·휴직 수신은 `notify=False`.
"""

from __future__ import annotations

import secrets
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.db import current_session
from plant_common.errors import Conflict, Invalid
from plant_common.security import hash_password, verify_password

from ..md.models import MdWorker
from .models import SyWorkerPin
from .services import account_log, env_int

HISTORY_SEP = " "  # 해시에는 공백이 없다
SAME_RUN = 4  # 같은 숫자 4개 이상 연속은 거절(7.5절)
STEP_RUN = 6  # 오름·내림 연속 6자리(123456 등)


class PinMismatch(Invalid):
    """현재 PIN이 맞지 않다. 실패 횟수를 세는 쪽(POP 로그인·PIN 변경)이 잡아서 센다."""


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


# ---------------------------------------------------------------- 모양 (7.5절 "PIN 모양")


def _digits(emp_no: str | None) -> str:
    return "".join(ch for ch in (emp_no or "") if ch.isdigit())


def _has_same_run(pin: str, n: int) -> bool:
    run = 1
    for a, b in zip(pin, pin[1:]):
        run = run + 1 if a == b else 1
        if run >= n:
            return True
    return False


def _has_step_run(pin: str, n: int) -> bool:
    """오름(+1)·내림(-1) 연속이 n자리 이상."""
    if n < 2 or len(pin) < n:
        return False
    for step in (1, -1):
        run = 1
        for a, b in zip(pin, pin[1:]):
            run = run + 1 if int(b) - int(a) == step else 1
            if run >= n:
                return True
    return False


def validate_pin_shape(pin: str, emp_no: str | None, history: Iterable[str] = (), *, session: Session | None = None) -> list[str]:
    """PIN이 7.5절 모양 규칙에 어긋나는 이유(한국어 문장) 목록. 비면 통과.

    숫자 `pop.pin_len`자리(6). 같은 숫자 4개 이상 연속, 오름·내림 연속 6자리, 사번의 숫자 끝 자리, 최근 `pop.pin_reuse_limit`개(3) PIN은 거절한다.
    `history`는 최근 PIN의 해시 목록(`pin_history_of`)이다.
    """
    s = _s(session)
    n = env_int("pop.pin_len", 6, session=s)
    limit = env_int("pop.pin_reuse_limit", 3, session=s)
    errs: list[str] = []
    if not pin or not pin.isascii() or not pin.isdigit() or len(pin) != n:
        return [f"PIN은 숫자 {n}자리입니다."]
    if _has_same_run(pin, SAME_RUN):
        errs.append(f"같은 숫자를 {SAME_RUN}번 이상 연속해 쓸 수 없습니다.")
    if _has_step_run(pin, min(STEP_RUN, n)):
        errs.append(f"{min(STEP_RUN, n)}자리 연속 숫자(123456·654321 등)는 쓸 수 없습니다.")
    d = _digits(emp_no)
    if len(d) >= n and pin == d[-n:]:
        errs.append("사번의 끝 숫자는 PIN으로 쓸 수 없습니다.")
    for h in list(history)[:limit]:
        if verify_pin(h, pin):
            errs.append(f"최근 {limit}번 안에 쓴 PIN은 다시 쓸 수 없습니다.")
            break
    return errs


def assert_pin_shape(pin: str, emp_no: str | None, history: Iterable[str] = (), *, session: Session | None = None) -> None:
    errs = validate_pin_shape(pin, emp_no, history, session=session)
    if errs:
        raise Invalid(" ".join(errs))


# ---------------------------------------------------------------- 해시·상태


def hash_pin(pin: str) -> str:
    return hash_password(pin)


def verify_pin(hashed: str | None, pin: str) -> bool:
    return verify_password(hashed, pin)


def pin_history_of(row: SyWorkerPin | None) -> list[str]:
    """최근 PIN 해시(새것이 앞). 지금 PIN의 해시도 들어 있다."""
    return [h for h in (row.pin_history or "").split(HISTORY_SEP) if h] if row is not None else []


def _push_history(row: SyWorkerPin, new_hash: str, limit: int) -> None:
    row.pin_history = HISTORY_SEP.join(([new_hash] + pin_history_of(row))[:max(limit, 1)])


def pin_state(row: SyWorkerPin | None) -> str:
    """01-05의 `PIN 상태`: 없음·임시·인증·잠김."""
    if row is None:
        return "없음"
    if row.locked_at is not None:
        return "잠김"
    return code_name(row.pin_type) or "없음"


def get_pin(worker_seq: int, *, session: Session | None = None) -> SyWorkerPin | None:
    return _s(session).get(SyWorkerPin, worker_seq)


# ---------------------------------------------------------------- 발급·초기화·해제


def _worker_for_issue(s: Session, worker_seq: int) -> MdWorker:
    w = s.get(MdWorker, worker_seq)
    if w is None or w.erp_deleted:
        raise Conflict("없는 작업자입니다.")
    if code_name(w.work_status, session=s) != "재직":
        raise Conflict(f"{w.worker_name}은(는) 재직 중이 아니어서 PIN을 발급하지 않습니다.")
    if not w.pop_yn:
        raise Conflict(f"{w.worker_name}은(는) POP 사용이 꺼져 있어 PIN을 발급하지 않습니다.")
    return w


def _temp_pin(s: Session, emp_no: str, history: list[str]) -> str:
    """모양 규칙을 지키는 임시 PIN(숫자 난수)."""
    n = env_int("pop.pin_len", 6, session=s)
    for _ in range(1000):
        pin = "".join(str(secrets.randbelow(10)) for _ in range(n))
        if not validate_pin_shape(pin, emp_no, history, session=s):
            return pin
    raise RuntimeError("임시 PIN을 만들지 못했습니다.")  # 확률상 일어나지 않는다


def _set_temp(s: Session, w: MdWorker, row: SyWorkerPin | None, by: int | None, kind: str) -> str:
    limit = env_int("pop.pin_reuse_limit", 3, session=s)
    history = pin_history_of(row)
    raw = _temp_pin(s, w.emp_no, history)
    now = clock.now()
    if row is None:
        row = SyWorkerPin(worker_seq=w.worker_seq, pin_hash=hash_pin(raw), pin_type=code("1535", "임시", session=s),
                          fail_count=0, issued_by=by or 0, issued_at=now, pin_history="")
        s.add(row)
    else:
        row.pin_hash = hash_pin(raw)
        row.pin_type = code("1535", "임시", session=s)
        row.fail_count = 0
        row.locked_at = None
        row.issued_by, row.issued_at, row.changed_at = by or 0, now, None
    _push_history(row, row.pin_hash, limit)
    s.flush()
    account_log(s, "PIN발급", "작업자", w.worker_seq, {"emp_no": w.emp_no, "kind": kind})
    return raw


def issue_pin(worker_seq: int, by: int | None, *, session: Session | None = None) -> str:
    """PIN이 없는 작업자에게 임시 PIN을 발급한다. 원문은 반환값으로 한 번만 돌아온다."""
    s = _s(session)
    w = _worker_for_issue(s, worker_seq)
    row = s.get(SyWorkerPin, worker_seq)
    if row is not None:
        raise Conflict(f"{w.worker_name}은(는) 이미 PIN이 있습니다. [PIN 초기화]를 쓰십시오.")
    return _set_temp(s, w, None, by, "발급")


def reset_pin(worker_seq: int, by: int | None, *, session: Session | None = None) -> str:
    """있는 PIN을 새 임시 PIN으로 바꾼다(실패 횟수·잠금도 푼다)."""
    s = _s(session)
    w = _worker_for_issue(s, worker_seq)
    row = s.get(SyWorkerPin, worker_seq)
    if row is None:
        raise Conflict(f"{w.worker_name}은(는) 아직 PIN이 없습니다. [PIN 발급]을 쓰십시오.")
    return _set_temp(s, w, row, by, "초기화")


def unlock_pin(worker_seq: int, by: int | None, *, by_worker_seq: int | None = None, session: Session | None = None) -> None:
    """실패 횟수를 0으로 하고 잠금을 푼다."""
    s = _s(session)
    w = s.get(MdWorker, worker_seq)
    row = s.get(SyWorkerPin, worker_seq)
    if w is None or row is None:
        raise Conflict("PIN이 없는 작업자입니다.")
    row.fail_count = 0
    row.locked_at = None
    row.unlock_by, row.unlock_at = by, clock.now()
    s.flush()
    account_log(s, "PIN잠금해제", "작업자", worker_seq, {"emp_no": w.emp_no}, actor_worker_seq=by_worker_seq)


def change_pin(worker_seq: int, current: str, new: str, *, session: Session | None = None) -> None:
    """작업자가 PIN을 바꾼다(P01-03). 성공하면 `인증`이 된다."""
    s = _s(session)
    w = s.get(MdWorker, worker_seq)
    row = s.get(SyWorkerPin, worker_seq)
    if w is None or row is None:
        raise Conflict("PIN이 없습니다. 생산관리나 반장에게 발급을 요청하십시오.")
    if row.locked_at is not None:
        raise Conflict("PIN이 잠겨 있습니다. 반장이나 생산관리에게 해제를 요청하십시오.")
    if not verify_pin(row.pin_hash, current):
        raise PinMismatch("현재 PIN이 맞지 않습니다.")
    if current == new:
        raise Invalid("새 PIN은 현재 PIN과 달라야 합니다.")
    assert_pin_shape(new, w.emp_no, pin_history_of(row), session=s)
    limit = env_int("pop.pin_reuse_limit", 3, session=s)
    row.pin_hash = hash_pin(new)
    row.pin_type = code("1535", "인증", session=s)
    row.changed_at = clock.now()
    _push_history(row, row.pin_hash, limit)
    s.flush()
    account_log(s, "PIN변경", "작업자", worker_seq, {"emp_no": w.emp_no})


# ---------------------------------------------------------------- 실패 횟수·잠금 (7.5절 7번, POP 구현 2026-12-09에 더함)


def pin_fail_limit(*, session: Session | None = None) -> int:
    return max(env_int("pop.pin_fail_limit", 5, session=_s(session)), 1)


def register_pin_fail(worker_seq: int, *, session: Session | None = None) -> tuple[bool, int]:
    """PIN을 틀렸다: 실패 횟수 +1. `pop.pin_fail_limit`(5)에 이르면 잠그고 `SY-PIN-LOCKED`를 넣는다.

    (이번에 잠겼는가, 남은 횟수). 로그인·반장 확인·PIN 변경·반장 잠금 해제가 같은 횟수를 센다(7.5절, 9.5절).
    부른 쪽은 이 변경이 되돌려지지 않게 오류를 내기 전에 커밋해야 한다(`PopCtx.keep_writes()`).
    """
    s = _s(session)
    row = s.get(SyWorkerPin, worker_seq)
    if row is None:
        return False, 0
    limit = pin_fail_limit(session=s)
    row.fail_count = int(row.fail_count or 0) + 1
    remaining = max(limit - row.fail_count, 0)
    locked = False
    if row.fail_count >= limit and row.locked_at is None:
        lock_pin(worker_seq, reason=f"PIN 실패 {row.fail_count}회", session=s)
        locked = True
    s.flush()
    return locked, remaining


def reset_pin_fail(worker_seq: int, *, session: Session | None = None) -> None:
    """맞는 PIN을 넣었다: 실패 횟수를 0으로."""
    row = _s(session).get(SyWorkerPin, worker_seq)
    if row is not None and row.fail_count:
        row.fail_count = 0


def lock_pin(worker_seq: int, *, reason: str, notify: bool = True, session: Session | None = None) -> bool:
    """PIN을 잠근다(`locked_at`). 이미 잠겼거나 PIN이 없으면 False. 계정 변경 기록 `상태변경`(PIN 상태 → 잠김).
    `notify`면 `SY-PIN-LOCKED`(주 작업반 POP 띠와 그 반장). 퇴직·휴직 수신(7.8절)은 `notify=False`로 부른다."""
    s = _s(session)
    row = s.get(SyWorkerPin, worker_seq)
    if row is None or row.locked_at is not None:
        return False
    w = s.get(MdWorker, worker_seq)
    before = pin_state(row)
    row.locked_at = clock.now()
    s.flush()
    account_log(s, "상태변경", "작업자", worker_seq,
                {"emp_no": w.emp_no if w else None, "PIN 상태": [before, "잠김"], "reason": reason})
    if notify and w is not None:
        notify_pin_locked(s, w)
    return True


def notify_pin_locked(s: Session, w: MdWorker) -> None:
    """`SY-PIN-LOCKED`(7.12절): 주 작업반(POP 띠)과 그 반장. 알림이 실패해도 잠금은 되돌리지 않는다."""
    import logging

    from ..md.models import MdCrewMember
    from ..md.services import crew_leader

    try:
        t = clock.today()
        crews = list(s.scalars(select(MdCrewMember.crew_seq).where(
            MdCrewMember.worker_seq == w.worker_seq, MdCrewMember.is_primary == True,  # noqa: E712
            MdCrewMember.from_date <= t, (MdCrewMember.to_date.is_(None)) | (MdCrewMember.to_date >= t))))
        recipients: list[tuple[str, int]] = [("C", c) for c in dict.fromkeys(crews)]
        for c in dict.fromkeys(crews):
            lead = crew_leader(c, session=s)
            if lead and lead.get("user_seq"):
                recipients.append(("U", lead["user_seq"]))
        if not recipients:
            return
        from ..nt.services import nt_put  # 지연 import(순환 방지)

        with s.begin_nested():
            nt_put("SY-PIN-LOCKED", recipients, {"plant_seq": w.plant_seq, "ref_table": "md_worker", "ref_seq": w.worker_seq},
                   {"emp_no": w.emp_no, "worker_name": w.worker_name},
                   f"SY-PIN-LOCKED:{w.worker_seq}:{clock.now().isoformat()}", session=s)
    except Exception:  # noqa: BLE001
        logging.getLogger("mes.pop").warning("SY-PIN-LOCKED 알림을 넣지 못했습니다(%s)", w.emp_no, exc_info=True)


def workers_with_pin(s: Session, worker_seqs: Iterable[int]) -> dict[int, SyWorkerPin]:
    seqs = list(worker_seqs)
    if not seqs:
        return {}
    return {p.worker_seq: p for p in s.scalars(select(SyWorkerPin).where(SyWorkerPin.worker_seq.in_(seqs)))}
