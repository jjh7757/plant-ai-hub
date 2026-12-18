"""감사 기록: 해시 사슬, 매시 앵커, 무결성 검사 (AI 01 6절).

```python
from hub.modules.au import services as au
au.record("토큰발급", actor_kind=au.AGENT, actor_id="ops_morning", agent_cd="ops_morning", result="성공")
```

- `record(...)`: 따로 연 세션에서 한 줄을 붙이고 커밋한다(업무가 되돌려져도 기록은 남는다). 이미 연 세션에 붙이려면 `session=`.
- `record_after_commit(session, ...)`: 그 세션이 커밋된 뒤에 따로 쓴다(연동 수신처럼 주 세션이 이미 DB에 쓴 채일 때. SQLite 파일 DB 잠김을 피한다).
- 쓰기는 마지막 줄을 기준으로 순번 +1, 앞 줄 해시를 잇는다. SQL Server에서는 트랜잭션 잠금(`sp_getapplock`)으로 줄 세우고,
  SQLite는 쓰기가 원래 하나씩이라 순번 충돌(기본 키)이 나면 다시 읽어 잇는다.
- 세부(`detail`)에는 비밀과 원문을 넣지 않는다. 인자는 SHA-256 요약(`args_hash`)만 남긴다.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import event as sa_event
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.system import cfg

from .models import AuAnchor, AuEvent

log = logging.getLogger("hub.audit")

GENESIS = "0" * 64
PERSON, AGENT, HUB, IF = "사람", "에이전트", "허브", "연동"

# 01 6.1절의 사건. 여기 없는 이름은 받지 않는다(오타로 새 사건이 생기지 않게).
EVENTS = {
    "로그인", "로그인실패",
    "등록", "설치", "정지", "폐기", "비밀재발급",
    "토큰발급", "도구호출", "LLM호출", "글거름", "민감정보입력",
    "승인요청", "승인", "반려", "만료", "취소", "실행", "실행실패",
    "설정변경", "스위치", "운영자료수신",
    "앵커", "앵커수거", "무결성검사", "본문열람", "브리핑발송", "경보발송",
    "조사시작", "조사기록", "조사판정",  # 경보 조사(AI 02 9절, 2026-12-13 추가)
    "조치요청", "조치실행", "조치실패",  # 조사 화면에서 하는 차단·분리·계정 잠금(AI 02 9.8절, 2026-12-16 추가)
    "작업등록", "작업승인", "작업취소",  # 승인된 작업 목록(AI 17 2절, 2026-12-17 추가)
    "모델반입",  # 사내 모델 반입 기록의 상태 전이·시험·재검사(AI 04 4.1절, 2026-12-12 추가)
    "시연자료적재",  # 시연 서버에 옮겨 실은 조사 기록(AI 02 9.7절, 2026-12-16 추가)
    "그래프반입", "그래프적용",  # 시스템 그래프: IF-AI-29 수신, 사람이 판을 적용(AI 10 7.3절, 2026-12-16 추가)
    "지식반입", "지식적용",  # 지식 검색 자료: hub kb load로 실음, 실은 사람과 다른 IT-OPS가 적용(AI 16 6절, 2026-12-18 추가)
    "경보통지생략",  # 시연 서버 시드가 끝날 때 통지 줄 없는 상 경보를 `시드처리`로 표시(hub op settle-alerts, 2026-12-18 추가)
    "RT선판독",  # RT 필름 선판독 중계: 접수·판독 한 건마다(AI 09 4.2절, 2026-12-15 추가)
}

HASHED_FIELDS = ("seq", "at", "actor_kind", "actor_id", "on_behalf", "agent_cd", "event", "target", "args_hash",
                 "result", "detail")


# ---------------------------------------------------------------- 정규형과 해시


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def args_digest(args: Any) -> str | None:
    if args is None:
        return None
    return hashlib.sha256(canonical_json(args).encode("utf-8")).hexdigest()


def _at_text(at: datetime) -> str:
    return at.replace(microsecond=(at.microsecond // 1000) * 1000).isoformat(timespec="milliseconds")


def row_fields(ev: AuEvent) -> dict[str, Any]:
    out = {k: getattr(ev, k) for k in HASHED_FIELDS}
    out["at"] = _at_text(ev.at)
    return out


def compute_hash(prev_hash: str, fields: dict[str, Any]) -> str:
    return hashlib.sha256((prev_hash + canonical_json(fields)).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 쓰기


def _serialize(s: Session) -> None:
    """SQL Server: 감사 기록 쓰기를 트랜잭션 잠금으로 줄 세운다. `hub_app`은 `au_event`를 UPDATE할 수 없으므로
    (DENY) 줄 잠금(UPDLOCK) 대신 응용 잠금을 쓴다."""
    if s.get_bind().dialect.name == "mssql":
        s.execute(text("EXEC sp_getapplock @Resource = N'hub.au_event', @LockMode = N'Exclusive', "
                       "@LockOwner = N'Transaction', @LockTimeout = 10000"))


def _append(s: Session, ev_name: str, *, actor_kind: str, actor_id: str | None, on_behalf: str | None,
            agent_cd: str | None, target: str | None, args: Any, result: str, detail: Any,
            at: datetime | None = None) -> AuEvent:
    if ev_name not in EVENTS:
        raise ValueError(f"감사 사건 '{ev_name}'을(를) 모릅니다(01 6.1절).")
    _serialize(s)
    last = s.scalars(select(AuEvent).order_by(AuEvent.seq.desc()).limit(1)).first()
    seq = (last.seq + 1) if last else 1
    prev = last.row_hash if last else GENESIS
    t = at or clock.now_ms()
    t = t.replace(microsecond=(t.microsecond // 1000) * 1000)
    ev = AuEvent(seq=seq, at=t, actor_kind=actor_kind, actor_id=(actor_id or None) and str(actor_id)[:50],
                 on_behalf=on_behalf, agent_cd=agent_cd, event=ev_name, target=(target or None) and str(target)[:200],
                 args_hash=args_digest(args), result=str(result)[:30],
                 detail=canonical_json(detail) if detail is not None else None, prev_hash=prev, row_hash="")
    ev.row_hash = compute_hash(prev, row_fields(ev))
    s.add(ev)
    s.flush()
    return ev


def record(ev_name: str, *, actor_kind: str, actor_id: str | None = None, on_behalf: str | None = None,
           agent_cd: str | None = None, target: str | None = None, args: Any = None, result: str = "성공",
           detail: Any = None, session: Session | None = None) -> int:
    """감사 기록 한 줄. 순번을 돌려준다. `session`을 주면 그 트랜잭션에 붙이고(커밋은 부른 쪽), 아니면 따로 열어 커밋한다."""
    kw = dict(actor_kind=actor_kind, actor_id=actor_id, on_behalf=on_behalf, agent_cd=agent_cd, target=target,
              args=args, result=result, detail=detail)
    if session is not None:
        return _append(session, ev_name, **kw).seq
    db = cfg().database
    for attempt in range(5):
        s = db.new_session()
        try:
            seq = _append(s, ev_name, **kw).seq
            s.commit()
            return seq
        except IntegrityError:  # 다른 쓰기가 같은 순번을 먼저 가져갔다(SQLite): 다시 읽어 잇는다
            s.rollback()
            if attempt == 4:
                raise
        finally:
            s.close()
    raise RuntimeError("감사 기록을 쓰지 못했습니다.")


_AFTER = "hub_audit_after_commit"


def record_after_commit(session: Session, ev_name: str, **kw: Any) -> None:
    """`session`이 커밋된 뒤 따로 연 세션으로 쓴다(되돌려지면 쓰지 않는다). 연동 수신 처리처럼 주 세션이 이미 쓴 채일 때."""
    queue = session.info.setdefault(_AFTER, [])
    queue.append((ev_name, kw))
    if not session.info.get(_AFTER + "_hook"):
        session.info[_AFTER + "_hook"] = True

        def _drain(sess: Session) -> None:
            items = sess.info.pop(_AFTER, None) or []
            for name, k in items:
                try:
                    record(name, **k)
                except Exception:  # noqa: BLE001  기록 실패가 업무 결과를 바꾸지 않는다(서버 로그)
                    log.exception("감사 기록을 쓰지 못했습니다: %s", name)

        def _rollback(sess: Session) -> None:
            sess.info.pop(_AFTER, None)

        sa_event.listen(session, "after_commit", _drain)
        sa_event.listen(session, "after_soft_rollback", lambda sess, _tx: _rollback(sess))


# ---------------------------------------------------------------- 앵커


def make_anchor(s: Session) -> AuAnchor | None:
    """그 시각까지의 마지막 순번·해시·건수를 `au_anchor`에 넣고 사건 `앵커`를 남긴다(같은 트랜잭션). 사건이 없으면 None."""
    last = s.scalars(select(AuEvent).order_by(AuEvent.seq.desc()).limit(1)).first()
    if last is None:
        return None
    prev = s.scalar(select(func.max(AuAnchor.anchor_seq))) or 0
    count = int(s.scalar(select(func.count()).select_from(AuEvent).where(AuEvent.seq <= last.seq)) or 0)
    a = AuAnchor(anchor_seq=prev + 1, last_event_seq=last.seq, last_hash=last.row_hash, event_count=count,
                 anchored_at=clock.now())
    s.add(a)
    s.flush()
    _append(s, "앵커", actor_kind=HUB, actor_id="AU.ANCHOR", on_behalf=None, agent_cd=None, target=f"앵커 {a.anchor_seq}",
            args=None, result="성공", detail={"anchor_seq": a.anchor_seq, "last_event_seq": a.last_event_seq,
                                              "event_count": count})
    return a


def anchors_after(s: Session, after_seq: int, limit: int = 500) -> list[dict]:
    rows = s.scalars(select(AuAnchor).where(AuAnchor.anchor_seq > after_seq).order_by(AuAnchor.anchor_seq).limit(limit))
    return [{"anchor_seq": a.anchor_seq, "last_event_seq": a.last_event_seq, "hash": a.last_hash,
             "event_count": a.event_count, "anchored_at": a.anchored_at.isoformat()} for a in rows]


def collected_upto(s: Session) -> tuple[int, datetime | None]:
    """백업 서버가 가져간 가장 큰 앵커 순번과 그 시각(사건 `앵커수거`의 세부에서)."""
    best, at = 0, None
    for ev in s.scalars(select(AuEvent).where(AuEvent.event == "앵커수거").order_by(AuEvent.seq.desc()).limit(200)):
        try:
            n = int(json.loads(ev.detail or "{}").get("max_anchor_seq") or 0)
        except (ValueError, TypeError):
            continue
        if n > best:
            best, at = n, ev.at
    return best, at


# ---------------------------------------------------------------- 검사


@dataclass
class VerifyResult:
    ok: bool = True
    checked: int = 0
    last_seq: int = 0
    anchors_checked: int = 0
    external_checked: int = 0
    problems: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def fail(self, seq: Any, reason: str) -> None:
        self.ok = False
        if len(self.problems) < 50:
            self.problems.append({"seq": seq, "reason": reason})

    def as_detail(self) -> dict:
        return {"ok": self.ok, "checked": self.checked, "last_seq": self.last_seq, "anchors_checked": self.anchors_checked,
                "external_checked": self.external_checked, "problems": self.problems, "warnings": self.warnings}


def external_anchors(s: Session) -> list[dict]:
    """백업 구역이 보관한 앵커 사본: 가장 최근 IF-AI-21(`kind = 앵커`) 보고의 `anchors`."""
    from plant_common.codes import code

    from ..op.models import OpBackupRun

    try:
        kind = code("1042", "앵커", session=s)
    except LookupError:
        return []
    run = s.scalars(select(OpBackupRun).where(OpBackupRun.kind == kind).order_by(OpBackupRun.received_at.desc(),
                                                                                 OpBackupRun.run_seq.desc()).limit(1)).first()
    if run is None or not run.anchors:
        return []
    try:
        data = json.loads(run.anchors)
    except ValueError:
        return []
    return [a for a in data if isinstance(a, dict)]


def verify(s: Session, *, from_at: datetime | None = None, now: datetime | None = None) -> VerifyResult:
    """사슬을 다시 계산하고, 허브의 앵커와 백업 구역의 앵커 사본에 맞춘다(01 6.2절).

    드러나는 것: 줄을 고침(해시), 가운데 줄을 지움(순번 빈자리·앞 줄 해시), 꼬리를 자름(앵커·사본의 순번이 마지막보다 큼),
    사슬을 통째로 다시 계산함(백업 구역 사본의 해시와 다름)."""
    r = VerifyResult()
    q = select(AuEvent).order_by(AuEvent.seq)
    expected_prev, expected_seq = GENESIS, 1
    if from_at is not None:
        first = s.scalars(select(AuEvent).where(AuEvent.at >= from_at).order_by(AuEvent.seq).limit(1)).first()
        if first is not None and first.seq > 1:
            before = s.get(AuEvent, first.seq - 1)
            if before is None:
                r.fail(first.seq - 1, "앞 줄이 없습니다(지워졌을 수 있습니다).")
                expected_prev = first.prev_hash
            else:
                expected_prev = before.row_hash
            expected_seq = first.seq
            q = q.where(AuEvent.seq >= first.seq)
        elif first is None:
            q = q.where(AuEvent.seq < 0)
    hashes: dict[int, str] = {}
    for ev in s.scalars(q.execution_options(yield_per=500)):
        if ev.seq != expected_seq:
            r.fail(ev.seq, f"순번 {expected_seq}~{ev.seq - 1}이(가) 없습니다(지워졌을 수 있습니다).")
        if ev.prev_hash != expected_prev:
            r.fail(ev.seq, "앞 줄 해시가 이어지지 않습니다.")
        actual = compute_hash(ev.prev_hash, row_fields(ev))
        if actual != ev.row_hash:
            r.fail(ev.seq, "줄 해시가 맞지 않습니다(내용이 바뀌었습니다).")
        hashes[ev.seq] = ev.row_hash
        expected_prev, expected_seq = ev.row_hash, ev.seq + 1
        r.checked += 1
    r.last_seq = int(s.scalar(select(func.max(AuEvent.seq))) or 0)

    def hash_at(seq: int) -> str | None:
        if seq in hashes:
            return hashes[seq]
        ev = s.get(AuEvent, seq)
        return ev.row_hash if ev else None

    own: dict[int, AuAnchor] = {}
    aq = select(AuAnchor).order_by(AuAnchor.anchor_seq)
    for a in s.scalars(aq):
        own[a.anchor_seq] = a
        if from_at is not None and a.anchored_at < from_at:
            continue
        r.anchors_checked += 1
        if a.last_event_seq > r.last_seq:
            r.fail(a.last_event_seq, f"앵커 {a.anchor_seq}의 순번이 마지막 사건보다 큽니다(꼬리가 잘렸습니다).")
            continue
        h = hash_at(a.last_event_seq)
        if h != a.last_hash:
            r.fail(a.last_event_seq, f"앵커 {a.anchor_seq}의 해시와 사건 해시가 다릅니다.")
        n = int(s.scalar(select(func.count()).select_from(AuEvent).where(AuEvent.seq <= a.last_event_seq)) or 0)
        if n != a.event_count:
            r.fail(a.last_event_seq, f"앵커 {a.anchor_seq}의 건수({a.event_count})와 사건 수({n})가 다릅니다.")

    for x in external_anchors(s):
        try:
            seq = int(x.get("last_event_seq"))
            h = str(x.get("hash") or "")
        except (TypeError, ValueError):
            r.warnings.append("백업 구역 앵커 사본에 읽을 수 없는 줄이 있습니다.")
            continue
        r.external_checked += 1
        if seq > r.last_seq:
            r.fail(seq, "백업 구역의 앵커 사본보다 사슬이 짧습니다(꼬리가 잘렸습니다).")
            continue
        if hash_at(seq) != h:
            r.fail(seq, "백업 구역의 앵커 사본과 해시가 다릅니다(사슬을 다시 계산했을 수 있습니다).")
        a_seq = x.get("anchor_seq")
        if isinstance(a_seq, int) and a_seq in own and own[a_seq].last_hash != h:
            r.fail(seq, f"허브의 앵커 {a_seq}가 백업 구역 사본과 다릅니다.")

    # 앵커를 한 시간 넘게 가져가지 않았으면 알린다(실패는 아니다)
    t = now or clock.now()
    newest = max(own.values(), key=lambda a: a.anchor_seq) if own else None
    if newest is not None:
        got, _ = collected_upto(s)
        if got < newest.anchor_seq and newest.anchored_at < t - timedelta(hours=1):
            r.warnings.append(f"앵커 {newest.anchor_seq}({newest.anchored_at:%m-%d %H:%M})을(를) 한 시간 넘게 가져가지 않았습니다.")
    return r


def verify_and_record(s: Session, *, from_at: datetime | None = None, actor_kind: str = HUB,
                      actor_id: str = "AU.VERIFY") -> VerifyResult:
    """검사하고 결과를 사건 `무결성검사`로 남긴다(같은 트랜잭션)."""
    r = verify(s, from_at=from_at)
    detail = r.as_detail()
    detail["from"] = from_at.isoformat() if from_at else None
    _append(s, "무결성검사", actor_kind=actor_kind, actor_id=actor_id, on_behalf=None, agent_cd=None, target="au_event",
            args=None, result="통과" if r.ok else "실패", detail=detail)
    return r


def last_verify(s: Session) -> dict | None:
    ev = s.scalars(select(AuEvent).where(AuEvent.event == "무결성검사").order_by(AuEvent.seq.desc()).limit(1)).first()
    if ev is None:
        return None
    return {"at": ev.at.isoformat(timespec="seconds"), "result": ev.result}
