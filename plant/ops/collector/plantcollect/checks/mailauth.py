"""메일 인증 기록(15분): 사내 도메인 사칭 거절, 우리 발신 서버의 SPF·DKIM·DMARC 실패.

수신 서버의 검사기(rspamd)가 메일마다 남기는 한 줄을 읽는다. 기록 형식은 `plant/netlab/rspamd/logging.inc`가 정한다:
접속 주소·처리·판정 항목이 **맨 앞**에 온다. Message-ID나 보낸 사람처럼 상대가 마음대로 적는 값은 그 뒤에 오고, 읽지도 보내지도 않는다.

판정(AI 05 5절)
- 사칭 거절: 막은 것이므로 1건부터 하, 10건 이상이면 중
- 우리 발신 서버(`mailauth_own`)의 메일: DMARC까지 실패하면 상(정상 메일이 거절된다),
  SPF·DKIM 중 하나만 실패하면 중(DMARC는 아직 통과하지만 나머지가 깨지면 거절된다)
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from ..config import Config
from ..model import SRC_MAILSEC, CheckResult
from .mail import ReadError, docker_log_reader

SPOOF_MID = 10
LINE = re.compile(r"rspamd_task_write_log: src=(?P<ip>[0-9a-fA-F.:]+) act=(?P<act>[a-z ]+) syms=\[(?P<syms>[A-Z0-9_,]*)\] ")
NEED = {"SPF": "R_SPF_ALLOW", "DKIM": "R_DKIM_ALLOW", "DMARC": "DMARC_POLICY_ALLOW"}


@dataclass
class AuthStats:
    checked: int = 0
    spoof: int = 0
    spoof_from: Counter = field(default_factory=Counter)
    own: int = 0
    own_fail: Counter = field(default_factory=Counter)  # SPF·DKIM·DMARC → 실패한 메일 수
    own_bad: int = 0  # 하나라도 실패한 우리 메일


def parse(text: str, own: list[str]) -> AuthStats:
    st = AuthStats()
    for line in text.splitlines():
        m = LINE.search(line)
        if not m:
            continue
        st.checked += 1
        syms = set(m["syms"].split(","))
        if m["ip"] in own:
            bad = [k for k, s in NEED.items() if s not in syms]
            st.own += 1
            st.own_fail.update(bad)
            st.own_bad += bool(bad)
        elif m["act"] == "reject" and "DMARC_POLICY_REJECT" in syms:
            st.spoof += 1
            st.spoof_from[m["ip"]] += 1
    return st


def evaluate(st: AuthStats, window_min: float) -> list[CheckResult]:
    metrics = {"checked": st.checked, "spoof_rejected": st.spoof, "own": st.own, "own_failed": st.own_bad,
               **{f"own_{k.lower()}_fail": st.own_fail[k] for k in NEED}, "window_min": round(window_min, 1)}
    span = f"최근 {round(window_min)}분: "
    top = ", ".join(f"{ip} {n}통" for ip, n in st.spoof_from.most_common(3))
    broken = "·".join(f"{k} {st.own_fail[k]}통" for k in NEED if st.own_fail[k])
    own_detail = f"우리 발신 서버의 메일 {st.own}통 중 {st.own_bad}통 실패"
    if broken:
        own_detail += f"({broken}). DNS의 SPF·DKIM 기록과 중계의 서명 설정을 확인"
    return [
        CheckResult(check_id="mailauth:spoof", source=SRC_MAILSEC, category="사내 도메인 사칭", asset="mx",
                    level="중" if st.spoof >= SPOOF_MID else "하" if st.spoof else "정상",
                    title=f"사내 도메인을 사칭한 메일 {st.spoof}통 거절", ok_title="사내 도메인 사칭 메일",
                    detail=span + (f"DMARC 정책으로 거절. 보낸 곳: {top}" if st.spoof else "사칭 없음"), metrics=metrics),
        CheckResult(check_id="mailauth:own", source=SRC_MAILSEC, category="발신 인증 실패", asset="mail-relay",
                    level="상" if st.own_fail["DMARC"] else "중" if st.own_bad else "정상",
                    title=("우리 메일이 발신 인증에 실패해 거절될 수 있음: " if st.own_fail["DMARC"]
                           else "우리 메일의 발신 인증 일부가 깨짐(아직 통과): ") + broken,
                    ok_title="우리 메일의 발신 인증", detail=span + own_detail, metrics=metrics),
    ]


def check_mailauth(cfg: Config, since: datetime, until: datetime, *, reader=None) -> tuple[list[CheckResult], dict[str, int] | None]:
    """(판정 결과, 이 창의 건수). 기록을 못 읽으면 건수는 None이다(메일 중계 점검과 같은 규칙)."""
    reader = reader or docker_log_reader(cfg.mailauth_container)
    read = CheckResult(check_id="mailauth:read", source=SRC_MAILSEC, category="메일 인증 기록", level="정상", asset="mx",
                       title="메일 인증 기록을 읽지 못함(2회 연속)", ok_title="메일 인증 기록 읽기")
    try:
        st = parse(reader(since, until), cfg.mailauth_own)
    except ReadError as e:
        read.level, read.failed, read.fail_threshold, read.detail = "중", True, 2, f"컨테이너 {cfg.mailauth_container}: {e}"
        return [read], None
    return ([*evaluate(st, (until - since).total_seconds() / 60), read],
            {"checked": st.checked, "spoof": st.spoof, "own": st.own, "own_bad": st.own_bad})
