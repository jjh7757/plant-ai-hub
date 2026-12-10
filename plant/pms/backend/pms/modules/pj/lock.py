"""편집 잠금 (PMS 02 7.13절). 프로젝트마다 한 사람만 편집한다(`pj_edit_lock`, 프로젝트당 한 줄).

| 처리 | 설명 |
|---|---|
| `acquire_lock(s, *, pjt_seq, user_seq, session_id=None, take_over=False)` | [편집]. 잡았으면 `{"ok": True, …}`. 남이 쥐고 있으면 `{"ok": False, "error": "locked", "locked_by", "locked_name", "locked_since"}`. 같은 사람의 다른 창이 쥐고 있으면 `{"ok": False, "error": "other_window", …}`(`take_over=True`로 다시 부르면 가져온다) |
| `heartbeat(s, *, pjt_seq, user_seq, session_id=None)` | 화면이 1분마다 보내는 신호. `last_active_at` 갱신. `{"ok", "error"(expired·lost)}`(50분 경고는 화면 타이머가 한다) |
| `release_lock(s, *, pjt_seq, user_seq, session_id=None)` | [종료]. 자기 잠금만 푼다. 풀었으면 True |
| `force_release(s, *, pjt_seq, by_user_seq)` | [잠금 해제]. PM(`pm_user_seq`)과 `SYSADMIN` 권한그룹만. 쥔 사람에게 `PJ-LOCK-FORCED` 알림, 히스토리 `잠금` |
| `release_on_close(s, *, pjt_seq)` | 프로젝트가 종료되면(IF-PMS-03) 강제로 푼다. 알림은 없다 |
| `require_lock(s, *, pjt_seq, user_seq, session_id=None)` | 저장 처리의 첫 줄. 잠금이 없거나 남의 것이면 `Conflict`(`lock_required`·`lock_lost`) |
| `lock_status(s, *, pjt_seq)` | 화면 위쪽 문구용: `{"user_seq", "user_name", "started_at", "last_active_at", "session_id"}` 또는 None |

`PJ_LOCK_IDLE_MIN`(60분) 동안 신호도 동작도 없으면 **다음 요청 때** 잠금을 푼다(히스토리 `잠금`, 시간 초과 해제). 위 처리는 모두 시작할 때 이 검사를 한다.
다른 문서가 부르는 처리(작업 실적 갱신, 예상 일정 재계산, 상태 판정)는 잠금을 보지 않는다(편집 저장은 계획 칸, 그쪽은 실적·예상·상태 칸을 쓴다).
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Conflict, Forbidden

from .common import cfg_int, name_of, project_of, user_name_map
from .history import History
from .models import PjEditLock, PjProject


def _idle_min(s: Session) -> int:
    return cfg_int(s, "PJ_LOCK_IDLE_MIN", 60)


def _expire_if_idle(s: Session, pjt_seq: int) -> PjEditLock | None:
    """유휴 시간이 지났으면 잠금을 풀고 None, 아니면 지금 잠금(없으면 None)."""
    lock = s.get(PjEditLock, pjt_seq)
    if lock is None:
        return None
    if clock.now() - lock.last_active_at >= timedelta(minutes=_idle_min(s)):
        h = History(s, pjt_seq, lock.user_seq, "배치")
        h.add("잠금", "시간 초과 해제", before=f"{user_name_map(s, [lock.user_seq]).get(lock.user_seq)} 편집 중",
              after=f"{_idle_min(s)}분 동안 동작 없음")
        s.delete(lock)
        s.flush()
        return None
    return lock


def lock_status(s: Session, *, pjt_seq: int) -> dict | None:
    lock = _expire_if_idle(s, pjt_seq)
    if lock is None:
        return None
    return {"user_seq": lock.user_seq, "user_name": user_name_map(s, [lock.user_seq]).get(lock.user_seq),
            "started_at": lock.started_at, "last_active_at": lock.last_active_at, "session_id": lock.session_id}


def acquire_lock(s: Session, *, pjt_seq: int, user_seq: int, session_id: str | None = None, take_over: bool = False) -> dict:
    p = project_of(s, pjt_seq)
    if name_of(s, p.mgmt_status_cd) in ("홀드", "종료"):
        raise Conflict("홀드·종료된 프로젝트는 편집할 수 없습니다.", code="project_closed")
    lock = _expire_if_idle(s, pjt_seq)
    now = clock.now()
    if lock is None:
        sid = session_id or str(uuid.uuid4())
        s.add(PjEditLock(pjt_seq=pjt_seq, user_seq=user_seq, started_at=now, last_active_at=now, session_id=sid))
        s.flush()
        return {"ok": True, "error": None, "session_id": sid, "started_at": now, "took_over": False}
    if lock.user_seq != user_seq:
        return {"ok": False, "error": "locked", "locked_by": lock.user_seq,
                "locked_name": user_name_map(s, [lock.user_seq]).get(lock.user_seq), "locked_since": lock.started_at}
    if session_id is None or lock.session_id is None or lock.session_id == session_id:
        lock.last_active_at = now
        if lock.session_id is None:
            lock.session_id = session_id
        s.flush()
        return {"ok": True, "error": None, "session_id": lock.session_id, "started_at": lock.started_at, "took_over": False}
    if not take_over:
        return {"ok": False, "error": "other_window", "locked_by": lock.user_seq, "locked_name": None, "locked_since": lock.started_at}
    lock.session_id = session_id
    lock.last_active_at = now
    s.flush()
    return {"ok": True, "error": None, "session_id": session_id, "started_at": lock.started_at, "took_over": True}


def heartbeat(s: Session, *, pjt_seq: int, user_seq: int, session_id: str | None = None) -> dict:
    lock = _expire_if_idle(s, pjt_seq)
    if lock is None:
        return {"ok": False, "error": "expired"}
    if lock.user_seq != user_seq or (session_id and lock.session_id and lock.session_id != session_id):
        return {"ok": False, "error": "lost"}
    lock.last_active_at = clock.now()
    s.flush()
    return {"ok": True, "error": None}


def release_lock(s: Session, *, pjt_seq: int, user_seq: int, session_id: str | None = None) -> bool:
    lock = _expire_if_idle(s, pjt_seq)
    if lock is None or lock.user_seq != user_seq or (session_id and lock.session_id and lock.session_id != session_id):
        return False
    s.delete(lock)
    s.flush()
    return True


def _can_force(s: Session, p: PjProject, by_user_seq: int) -> bool:
    if p.pm_user_seq == by_user_seq:
        return True
    from ..sy.services import group_members

    return by_user_seq in group_members("SYSADMIN", session=s)


def force_release(s: Session, *, pjt_seq: int, by_user_seq: int) -> dict:
    p = project_of(s, pjt_seq)
    if not _can_force(s, p, by_user_seq):
        raise Forbidden("편집 잠금은 프로젝트 PM과 시스템 관리자만 풀 수 있습니다.")
    lock = _expire_if_idle(s, pjt_seq)
    if lock is None:
        return {"ok": True, "released": False, "holder": None}
    holder = lock.user_seq
    names = user_name_map(s, [holder, by_user_seq])
    h = History(s, pjt_seq, by_user_seq, "화면")
    h.add("잠금", "강제 해제", before=f"{names.get(holder)} 편집 중({lock.started_at:%Y-%m-%d %H:%M}부터)", after=f"{names.get(by_user_seq)}님이 해제")
    s.delete(lock)
    s.flush()
    if holder != by_user_seq:
        from ..sy.services import nt_put

        nt_put("PJ-LOCK-FORCED", [holder], {"pjt_seq": pjt_seq, "ref_table": "pj_edit_lock", "ref_seq": pjt_seq},
               {"pjt_no": p.erp_pjt_no, "pjt_name": p.pjt_name, "actor_name": names.get(by_user_seq) or "", "pjt_seq": pjt_seq},
               dedup_key=f"{pjt_seq}:{lock.started_at:%Y%m%d%H%M%S}:{holder}", session=s)
    return {"ok": True, "released": True, "holder": holder}


def release_on_close(s: Session, *, pjt_seq: int) -> bool:
    lock = s.get(PjEditLock, pjt_seq)
    if lock is None:
        return False
    h = History(s, pjt_seq, lock.user_seq, "연동")
    h.add("잠금", "프로젝트 종료로 해제", before=f"{user_name_map(s, [lock.user_seq]).get(lock.user_seq)} 편집 중")
    s.delete(lock)
    s.flush()
    return True


def require_lock(s: Session, *, pjt_seq: int, user_seq: int, session_id: str | None = None) -> PjEditLock:
    lock = _expire_if_idle(s, pjt_seq)
    if lock is None:
        raise Conflict("편집 잠금이 없습니다. [편집]을 눌러 잠금을 잡으십시오.", code="lock_required")
    if lock.user_seq != user_seq or (session_id and lock.session_id and lock.session_id != session_id):
        raise Conflict("다른 사람(또는 다른 창)이 편집 중입니다. 저장하지 못했습니다.", code="lock_lost")
    lock.last_active_at = clock.now()
    s.flush()
    return lock


def sweep_idle_locks(s: Session) -> int:
    """유휴 시간이 지난 잠금을 모두 푼다(`PJ.FORECAST` 배치가 부른다). 푼 수."""
    from sqlalchemy import select

    n = 0
    for pjt_seq in list(s.scalars(select(PjEditLock.pjt_seq))):
        if _expire_if_idle(s, pjt_seq) is None:
            n += 1
    return n
