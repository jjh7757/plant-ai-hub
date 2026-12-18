"""저장된 사고를 지금 시각으로 옮겨 연동 본문(IF-AI-24·25·22)으로 만든다(레드팀 14 5.2절). 보내는 일은 `runner.py`가 한다.

- 시각 옮기기는 허브 `op/drill.py`의 `shift`와 같은 규칙이다(글 속의 시각도 같은 폭으로). 허브 모듈을 import 하지 않으려고 여기 다시 썼고,
  같은지는 시험(`tests/test_replay.py`)이 허브의 함수와 대조한다.
- 점검 이력(IF-AI-24)은 보고가 올 때마다 그 계정의 지금 상태를 통째로 바꾸고, 점검 시각이 5초(`SAME_RUN_SEC`)보다 많이 바뀐 점검만
  이력에 남긴다. 그래서 점검 시각을 5초 묶음으로 나누고, 오래된 묶음부터 "그때까지 본 모든 점검의 가장 최근 값"을 한 보고로 보낸다.
  수집기도 5분마다 아직 다시 돌지 않은 점검까지 함께 보낸다.
- 저장된 자료에 없는 점검의 출처·분류·제목은 점검 ID의 앞부분으로 채운다(`CHECK_META`, 수집기 `checks/*.py`의 값).
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

KST = timezone(timedelta(hours=9))
SAME_RUN_SEC = 5  # 허브 op/interfaces/ops.py와 같다
RECORDS_PER_REQUEST = 500
FULL_TIME = re.compile(r"(20\d\d-\d\d-\d\d)([T ])(\d\d)(:|%3A)(\d\d)(:|%3A)(\d\d)")
HEAD_TIME = re.compile(r"^(\d\d:\d\d:\d\d)(?=\.\d{3} \[)")

# 점검 ID의 앞부분 → (출처, 분류). 긴 것부터 맞춘다
CHECK_META: list[tuple[str, str, str]] = [
    ("svc:", "서버점검", "서비스"), ("host:", "서버점검", "서버"), ("disk:", "서버점검", "디스크"), ("sql:", "서버점검", "SQL Server"),
    ("mail:", "메일중계", "메일 중계"),
    ("mailauth:own", "메일보안", "발신 인증 실패"), ("mailauth:spoof", "메일보안", "사내 도메인 사칭"), ("mailauth:", "메일보안", "메일 인증 기록"),
    ("fw:scan", "방화벽", "포트 탐색"), ("fw:repeat", "방화벽", "반복 차단"), ("fw:spoof", "방화벽", "출발지 위조"), ("fw:", "방화벽", "방화벽 기록"),
    ("remote:fail", "VPN", "로그인실패"), ("remote:guessed", "VPN", "실패 뒤 성공"), ("remote:offhours", "VPN", "업무시간 밖 접속"),
    ("remote:", "VPN", "원격 접속 기록"),
    ("dlp:send:", "DLP", "자료 반출 차단"), ("dlp:volume:", "DLP", "대량 반출"), ("dlp:", "DLP", "DLP 검사 서버"),
]


def now_kst() -> datetime:
    """허브의 `clock.now()`와 같은 꼴: 한국 표준시, 시간대 없음, 초 단위."""
    return datetime.now(KST).replace(tzinfo=None, microsecond=0)


def shift(v: Any, by: timedelta) -> Any:
    if isinstance(v, dict):
        return {k: shift(x, by) for k, x in v.items()}
    if isinstance(v, list):
        return [shift(x, by) for x in v]
    if not isinstance(v, str):
        return v

    def full(m: re.Match) -> str:
        t = datetime.fromisoformat(f"{m[1]}T{m[3]}:{m[5]}:{m[7]}") + by
        return f"{t:%Y-%m-%d}{m[2]}{t:%H}{m[4]}{t:%M}{m[6]}{t:%S}"

    v = FULL_TIME.sub(full, v)
    return HEAD_TIME.sub(lambda m: f"{datetime.fromisoformat('2000-01-02T' + m[1]) + by:%H:%M:%S}", v)


def check_meta(check_id: str) -> tuple[str, str]:
    for prefix, source, category in sorted(CHECK_META, key=lambda x: -len(x[0])):
        if check_id.startswith(prefix):
            return source, category
    raise ValueError(f"출처를 모르는 점검: {check_id}")


def status_batches(checks: list[dict], by: timedelta) -> list[list[dict]]:
    """점검 이력 → 보낼 보고들(오래된 것부터). 보고마다 {check_id, source, category, asset, level, title, at(옮긴 시각), every_sec, metrics}.
    `age_sec`은 보내는 순간에 `at`으로 정한다(`as_payload`)."""
    rows = sorted(({**c, "at": datetime.fromisoformat(c["at"]) + by} for c in checks), key=lambda c: c["at"])
    groups: list[list[dict]] = []
    for c in rows:
        if groups and (c["at"] - groups[-1][0]["at"]).total_seconds() <= SAME_RUN_SEC:
            groups[-1].append(c)
        else:
            groups.append([c])
    latest: dict[str, dict] = {}
    out = []
    for g in groups:
        for c in g:  # 한 묶음 안에 같은 점검이 둘이면 뒤의 것(허브도 5초 안은 같은 실행으로 본다)
            source, category = check_meta(c["check_id"])
            latest[c["check_id"]] = {"check_id": c["check_id"], "source": source, "category": category, "asset": c.get("asset"), "level": c["level"],
                                     "title": f"{category} {c.get('asset') or c['check_id']}"[:300], "at": c["at"], "every_sec": c["every_sec"],
                                     "metrics": c.get("values") or None}
        out.append([dict(v) for v in sorted(latest.values(), key=lambda v: v["check_id"])])
    return out


def as_payload(batch: list[dict], now: datetime) -> dict:
    return {"checks": [{**{k: v for k, v in c.items() if k != "at" and v is not None}, "age_sec": max(0, int((now - c["at"]).total_seconds()))}
                       for c in batch]}


def expected_logs(batches: list[list[dict]]) -> int:
    """허브가 이 보고들로 남길 점검 이력 줄 수(허브 `status`의 규칙: 처음 본 점검이거나 시각이 5초보다 많이 바뀐 점검)."""
    before: dict[str, datetime] = {}
    n = 0
    for b in batches:
        for c in b:
            if c["check_id"] not in before or abs((c["at"] - before[c["check_id"]]).total_seconds()) > SAME_RUN_SEC:
                n += 1
        before = {c["check_id"]: c["at"] for c in b}
    return n


def alert_payload(x: dict, by: timedelta) -> dict:
    """저장된 경보 → IF-AI-22. 출처 사건 ID는 수집기(`tracker.py`)의 꼴 `점검ID|단계|시각(epoch)`이다."""
    at = datetime.fromisoformat(x["occurred_at"]) + by
    body = {"source": x["source"], "source_event_id": f"{x['check']}|{int(at.replace(tzinfo=KST).timestamp())}"[:100], "severity": x["severity"],
            "category": x["category"], "title": shift(x["title"], by), "detail": shift(x["detail"], by), "asset": x["asset"], "user": x["user"],
            "occurred_at": at.isoformat(), "metrics": x["metrics"], "grade": x["grade"], "sample": False}
    return {k: v for k, v in body.items() if v is not None}


def chunks(records: list[dict]) -> list[list[dict]]:
    return [records[i:i + RECORDS_PER_REQUEST] for i in range(0, len(records), RECORDS_PER_REQUEST)]
