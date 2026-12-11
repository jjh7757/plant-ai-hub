"""연동 기록 (연동 계약 6절 "기록", ERP 01 7.11절).

보낸 쪽과 받은 쪽 모두 인터페이스 번호, 연동 키, 시각, 소요 시간, 결과, 오류 내용을 남긴다.
등급이 대외비 이상이면 본문 대신 요약(인터페이스, 연동 키, 항목 수, 해시)만 남긴다.
기록은 업무 처리가 롤백돼도 남아야 하므로 별도 세션에서 쓴다(`write_if_log(..., own_session=True)`).
주 세션이 이미 DB에 쓴 채라 바로 따로 쓸 수 없으면(SQLite 파일 DB는 잠긴다) `write_if_log_later(session, ...)`로 트랜잭션이 끝난 뒤 쓴다.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime
from typing import Any

from sqlalchemy import event
from sqlalchemy.orm import Session

from .. import clock
from ..codes import code
from ..system import cfg

log = logging.getLogger("plant.iflog")

SENSITIVE_KEYS = {"mobile", "password", "pw", "auth_key", "token", "compose_url"}


def result_value(name: str) -> str:
    """처리결과 칸 값: 시스템이 코드로 저장하면 코드값, 아니면 이름(성공·경고·실패)."""
    c = cfg()
    return code(c.major("work_result"), name) if c.result_is_code else name


def scrub(payload: Any) -> Any:
    """휴대전화·비밀번호·인증키·일회용 주소는 본문 기록에 넣지 않는다."""
    if isinstance(payload, dict):
        out = {}
        for k, v in payload.items():
            if k in SENSITIVE_KEYS:
                out[k] = "(가림)"
            else:
                out[k] = scrub(v)
        return out
    if isinstance(payload, list):
        return [scrub(x) for x in payload]
    return payload


def unknown_grade() -> int:
    """등급을 읽지 못할 때 쓰는 "대외비 이상으로 취급" 값: 이 시스템의 `is_secret`이 참이 되는 가장 낮은 정수."""
    is_secret = cfg().is_secret
    for g in range(0, 10):
        if is_secret(g):
            return g
    return 9


def payload_grade(payload: Any) -> int:
    """받은 본문에서 처리에 들어가기 전에 등급을 미리 읽는다: 본문과 그 안의 줄에 든 `sec_grade`의 최댓값.

    `sec_grade`가 한 군데도 없으면 0(등급 없음), 정수가 아닌 값이 있거나 본문이 JSON 객체·목록이 아니면
    읽지 못한 것이라 `unknown_grade()`(대외비 이상 취급)다.
    """
    if payload is None:
        return 0
    if not isinstance(payload, (dict, list)):
        return unknown_grade()
    found = 0
    stack: list[Any] = [payload]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for k, v in cur.items():
                if k == "sec_grade":
                    if v is None:
                        continue
                    if isinstance(v, bool) or not isinstance(v, int):
                        return unknown_grade()
                    found = max(found, v)
                elif isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(cur, list):
            stack.extend(x for x in cur if isinstance(x, (dict, list)))
    return found


def body_for_log(if_no: str, if_key: str | None, payload: Any, sec_grade: Any) -> tuple[str, bool]:
    text = payload if isinstance(payload, str) else json.dumps(scrub(payload), ensure_ascii=False, default=str)
    if cfg().is_secret(sec_grade):
        count = len(payload) if isinstance(payload, (list, dict)) else 1
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return json.dumps({"if_no": if_no, "if_key": if_key, "items": count, "sha256": digest}, ensure_ascii=False), True
    return text, False


def _normalize(fields: dict[str, Any]) -> None:
    """끝난 시각·소요 시간·기록 시각을 채우고 긴 문구를 자른다(기록을 쓰는 때가 아니라 부르는 때 기준으로 맞출 수 있게 따로 뺐다)."""
    started: datetime | None = fields.get("started_at")
    ended: datetime | None = fields.get("ended_at") or clock.now_ms()
    fields.setdefault("ended_at", ended)
    if started and "elapsed_ms" not in fields:
        fields["elapsed_ms"] = int((ended - started).total_seconds() * 1000)
    fields.setdefault("created_at", clock.now())
    for k in ("agent_detail", "erp_detail", "warn_detail"):
        if fields.get(k):
            fields[k] = str(fields[k])[:1000]


_LATER_QUEUE = "plant_if_log_later"  # Session.info 키: 트랜잭션이 끝나면 쓸 기록들
_LATER_HOOK = "plant_if_log_later_hook"


def write_if_log_later(session: Session, **fields: Any) -> None:
    """기록을 모아 두었다가 `session`의 맨 바깥 트랜잭션이 끝난(커밋이든 롤백이든) 뒤 따로 연 세션으로 쓴다.

    요청 안에서 동기로 상대를 부르는 처리(ERP 프로젝트 완료처리의 IF-PMS-03 등)용이다. 기록은 업무가 되돌려져도 남아야 하는데,
    - 주 세션(`session=`)으로 쓰면 업무와 같이 되돌려져 "보냈고 거부당했다"는 기록이 사라지고,
    - 호출 때마다 따로 연 세션(`own_session=True`)으로 쓰면 주 세션이 앞 처리에서 이미 DB에 쓴 채라(여러 건을 한 번에 처리할 때)
      SQLite 파일 DB에서 `database is locked`가 난다.
    끝난 시각·소요 시간은 이 함수를 부르는 때로 정한다. 기록을 쓰다 실패해도 업무 결과는 바꾸지 않는다(서버 로그만 남긴다).
    """
    _normalize(fields)
    session.info.setdefault(_LATER_QUEUE, []).append(fields)
    if not session.info.get(_LATER_HOOK):
        session.info[_LATER_HOOK] = True
        event.listen(session, "after_transaction_end", _drain_later)


def _drain_later(session: Session, transaction: Any) -> None:
    if transaction.parent is not None:  # SAVEPOINT가 끝난 것은 건너뛴다: 바깥 트랜잭션이 아직 쓰기 잠금을 쥐고 있다
        return
    queue = session.info.pop(_LATER_QUEUE, None) or []
    for fields in queue:
        try:
            write_if_log(own_session=True, **fields)
        except Exception:  # noqa: BLE001  기록 실패가 업무 결과를 바꾸지 않는다
            log.exception("연동 기록을 쓰지 못했습니다 if_no=%s if_key=%s", fields.get("if_no"), fields.get("if_key"))


def write_if_log(*, session: Session | None = None, own_session: bool = False, **fields: Any) -> int | None:
    c = cfg()
    b = c.b("if_log")
    _normalize(fields)
    row = b.new(**{k: v for k, v in fields.items() if b.has(k)})
    if own_session or session is None:
        s = c.database.new_session()
        try:
            s.add(row)
            s.commit()
            return b.get(row, "log_seq")
        finally:
            s.close()
    session.add(row)
    session.flush()
    return b.get(row, "log_seq")
