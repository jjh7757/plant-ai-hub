"""상태 변화 감지: 점검 결과를 지난 단계와 비교해, **바뀔 때만** 보낼 사건(IF-AI-22 본문)을 만든다."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .model import LEVELS, CheckResult, iso
from .state import State


def event_for(r: CheckResult, new: str, prev: str, at: datetime) -> dict[str, Any]:
    """IF-AI-22 본문. 정상으로 돌아오면 심각도 `정보`의 복구 알림이다. 출처 사건 ID는 (점검, 새 단계, 시각)이라 재전송해도 허브가 건너뛴다."""
    recovered = new == "정상"
    return {
        "source": r.source,
        "source_event_id": f"{r.check_id}|{new}|{int(at.timestamp())}"[:100],
        "severity": "정보" if recovered else new,
        "category": r.category,
        "title": f"{r.ok_title} (복구)" if recovered else r.title,
        "detail": r.detail,
        "asset": r.asset,
        **({"user": r.user} if r.user and not recovered else {}),
        "occurred_at": iso(at),
        "metrics": {**r.metrics, "level": new, "previous_level": prev},
        "sample": False,
    }


def apply(state: State, results: list[CheckResult], at: datetime) -> list[dict[str, Any]]:
    """결과를 반영하고 새로 보낼 사건을 `state.pending`에 쌓는다(돌려주기도 한다)."""
    out = []
    for r in results:
        if r.level not in LEVELS:
            raise ValueError(f"알 수 없는 단계: {r.level}")
        rec = state.levels.get(r.check_id) or {"level": "정상", "fails": 0}
        prev = rec["level"]
        if r.failed:
            rec["fails"] = rec.get("fails", 0) + 1
            new = r.level if rec["fails"] >= r.fail_threshold else prev
        else:
            rec["fails"] = 0
            new = r.level
        if new != prev:
            ev = event_for(r, new, prev, at)
            state.pending.append(ev)
            out.append(ev)
            rec["since"] = iso(at)
        rec["level"] = new
        state.levels[r.check_id] = rec
        state.latest[r.check_id] = {"level": new, "title": r.title if new != "정상" else r.ok_title, "category": r.category,
                                    "source": r.source, "asset": r.asset, "metrics": r.metrics, "at": iso(at),
                                    "failed": r.failed}
    return out
