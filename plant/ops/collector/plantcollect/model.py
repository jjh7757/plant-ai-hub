"""점검 결과와 상태 단계."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

KST = timezone(timedelta(hours=9), "KST")
LEVELS = ("정상", "하", "중", "상")  # 나쁜 쪽이 뒤. 허브 심각도는 상·중·하·정보(정상 → 정보는 "복구" 알림)

SRC_SERVER = "서버점검"
SRC_MAIL = "메일중계"
SRC_FW = "방화벽"
SRC_MAILSEC = "메일보안"
SRC_DLP = "DLP"  # 자료 유출 방지(허브 공통코드 1041의 맨 끝)
SRC_VPN = "VPN"  # 원격 접속 게이트웨이도 이 출처로 보낸다(허브 공통코드 1041)


def now_kst() -> datetime:
    return datetime.now(KST).replace(microsecond=0)


def shift_to(t: datetime, today: date | timedelta | None) -> datetime:
    """시연 날짜(`PLANTCOLLECT_DEMO_TODAY`)로 날짜만 옮긴다. 시각은 그대로(백업 도구 `PLANTBACKUP_DEMO_TODAY`와 같은 규칙).

    `today`가 날짜면 그날로 맞추고, `timedelta`면(`시연날짜@실제기준일` 꼴) 그만큼 고정해서 옮긴다."""
    if today is None:
        return t
    if isinstance(today, timedelta):
        return t + today
    return t + timedelta(days=(today - t.date()).days)


def iso(t: datetime) -> str:
    """한국 표준시, 시간대 없는 초 단위 ISO(허브 `parse_time`이 읽는 모양)."""
    return t.astimezone(KST).replace(tzinfo=None, microsecond=0).isoformat()


def no_scheme(url: str) -> str:
    """경보에 적을 주소. `http://`를 뗀다: 허브는 경보 글에 링크가 있으면 주입 의심으로 보고 제목까지 가린다(AI 01 4.4절)."""
    return url.partition("://")[2] or url


@dataclass
class CheckResult:
    """점검 하나의 결과. `check_id`가 같으면 같은 대상이다(상태 변화는 이 단위로 본다).

    `failed`는 점검 자체가 실패했다는 뜻(응답 없음 등)이다. 이때는 연속 `fail_threshold`번 실패해야 `level`로 바뀐다
    (서비스는 2회 연속이면 상: AI 02 4.4절). 한 번 실패한 것만으로는 이전 단계를 그대로 둔다.
    """

    check_id: str
    source: str
    category: str
    level: str  # LEVELS
    title: str  # 이상일 때의 제목
    ok_title: str  # 정상으로 돌아왔을 때의 제목
    detail: str = ""
    asset: str | None = None
    user: str | None = None  # 실제 있는 계정일 때만 넣는다(로그에 상대가 적은 글은 넣지 않는다)
    metrics: dict[str, Any] = field(default_factory=dict)
    failed: bool = False
    fail_threshold: int = 1
