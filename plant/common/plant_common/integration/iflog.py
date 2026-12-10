"""연동 기록 (연동 계약 6절 "기록", ERP 01 7.11절).

보낸 쪽과 받은 쪽 모두 인터페이스 번호, 연동 키, 시각, 소요 시간, 결과, 오류 내용을 남긴다.
등급이 대외비 이상이면 본문 대신 요약(인터페이스, 연동 키, 항목 수, 해시)만 남긴다.
기록은 업무 처리가 롤백돼도 남아야 하므로 별도 세션에서 쓴다(`write_if_log(..., own_session=True)`).
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from .. import clock
from ..codes import code
from ..system import cfg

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


def write_if_log(*, session: Session | None = None, own_session: bool = False, **fields: Any) -> int | None:
    c = cfg()
    b = c.b("if_log")
    started: datetime | None = fields.get("started_at")
    ended: datetime | None = fields.get("ended_at") or clock.now_ms()
    fields.setdefault("ended_at", ended)
    if started and "elapsed_ms" not in fields:
        fields["elapsed_ms"] = int((ended - started).total_seconds() * 1000)
    fields.setdefault("created_at", clock.now())
    for k in ("agent_detail", "erp_detail", "warn_detail"):
        if fields.get(k):
            fields[k] = str(fields[k])[:1000]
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
