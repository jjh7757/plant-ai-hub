"""메일 중계 기록(15분): 보냄·지연·반송 건수, 큐 길이, 반송 주소 상위.

중계(Postfix)의 로그를 컨테이너 로그(`docker logs --since/--until`)로 읽고, 큐 길이는 `docker exec … postqueue -p`로 읽는다.
수집기가 돌아가는 곳에 docker 명령이 있어야 한다(없거나 읽지 못하면 2회 연속 실패 뒤 중으로 알린다).
창(window)은 지난 읽기 끝(`mail_cursor`)부터 이번 읽기 시작까지라 겹치거나 빠지지 않는다.

판정(AI 02 4.4절): 반송률 20% 이상이면 상, 지연 큐 50건 이상이면 중.
- 반송률 = 반송 ÷ (보냄 + 반송). 창에 시도가 5건 미만이면 비율을 판정하지 않는다(1건 중 1건이 100%가 되는 것을 막는다).
- 건수는 (큐 ID, 받는 주소, 결과) 쌍을 한 번씩만 센다(같은 메일의 지연 재시도는 한 번).
"""

from __future__ import annotations

import re
import subprocess
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from ..config import Config
from ..model import SRC_MAIL, CheckResult

BOUNCE_RATE = 0.20
MIN_ATTEMPTS = 5
QUEUE_MID = 50
# `postfix/smtp[123]: 4F1A2B: to=<a@b>, relay=…, delay=0.1, …, status=sent (250 …)`
LINE = re.compile(r"postfix/\w+\[\d+\]: (?P<qid>[0-9A-Za-z]+): to=<(?P<to>[^>]*)>.*?\bstatus=(?P<st>sent|deferred|bounced)\b")
QUEUE = re.compile(r"--\s*\d+\s*\w+\s+in\s+(?P<n>\d+)\s+Request", re.I)


@dataclass
class MailStats:
    sent: int = 0
    deferred: int = 0
    bounced: int = 0
    queue: int | None = None
    top_bounced: list[tuple[str, int]] = field(default_factory=list)


def parse_log(text: str) -> MailStats:
    seen: set[tuple[str, str, str]] = set()
    cnt: Counter[str] = Counter()
    bounced_to: Counter[str] = Counter()
    for line in text.splitlines():
        m = LINE.search(line)
        if not m or not m["to"]:  # 받는 주소가 비면 반송 통지(발신자 없는 메일)라 센 메일이 아니다
            continue
        key = (m["qid"], m["to"], m["st"])
        if key in seen:
            continue
        seen.add(key)
        cnt[m["st"]] += 1
        if m["st"] == "bounced":
            bounced_to[m["to"]] += 1
    return MailStats(sent=cnt["sent"], deferred=cnt["deferred"], bounced=cnt["bounced"],
                     top_bounced=bounced_to.most_common(3))


def parse_queue(text: str) -> int | None:
    if "queue is empty" in text.lower():
        return 0
    m = QUEUE.search(text)
    return int(m["n"]) if m else None


class ReadError(Exception):
    pass


def _docker(args: list[str]) -> str:
    try:
        p = subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ReadError(type(e).__name__) from None
    if p.returncode != 0:
        raise ReadError(f"docker 종료 코드 {p.returncode}")
    return p.stdout + p.stderr


def docker_log_reader(container: str) -> Callable[[datetime, datetime], str]:
    def read(since: datetime, until: datetime) -> str:
        return _docker(["logs", "--since", since.isoformat(), "--until", until.isoformat(), container])
    return read


def docker_queue_reader(container: str) -> Callable[[], str]:
    return lambda: _docker(["exec", container, "postqueue", "-p"])


def evaluate(st: MailStats, window_min: float) -> list[CheckResult]:
    attempts = st.sent + st.bounced
    rate = st.bounced / attempts if attempts else 0.0
    bad_rate = attempts >= MIN_ATTEMPTS and rate >= BOUNCE_RATE
    top = ", ".join(f"{a}({n})" for a, n in st.top_bounced) or "-"
    metrics = {"sent": st.sent, "deferred": st.deferred, "bounced": st.bounced, "bounce_rate_pct": round(rate * 100, 1),
               "queue": st.queue, "window_min": round(window_min, 1)}
    out = [CheckResult(
        check_id="mail:bounce", source=SRC_MAIL, category="메일 반송", asset="mail-relay", level="상" if bad_rate else "정상",
        title=f"메일 반송률 {round(rate * 100)}% (20% 이상)", ok_title="메일 반송률",
        detail=f"최근 {round(window_min)}분: 보냄 {st.sent}, 반송 {st.bounced}, 지연 {st.deferred}. 반송 주소 상위: {top}",
        metrics={**metrics, "top_bounced": [{"address": a, "count": n} for a, n in st.top_bounced]})]
    if st.queue is not None:
        out.append(CheckResult(
            check_id="mail:queue", source=SRC_MAIL, category="메일 큐", asset="mail-relay",
            level="중" if st.queue >= QUEUE_MID else "정상", title=f"메일 지연 큐 {st.queue}건 (50건 이상)",
            ok_title="메일 지연 큐", detail=f"중계 큐 {st.queue}건", metrics=metrics))
    return out


def check_mail(cfg: Config, since: datetime, until: datetime, *, log_reader=None, queue_reader=None
               ) -> tuple[list[CheckResult], MailStats | None]:
    """(판정 결과, 이 창의 건수). 기록을 못 읽으면 건수는 None이고 `mail:read` 실패 결과를 돌려준다(2회 연속이면 중)."""
    log_reader = log_reader or docker_log_reader(cfg.mail_container)
    queue_reader = queue_reader or docker_queue_reader(cfg.mail_container)
    try:
        st = parse_log(log_reader(since, until))
        try:
            st.queue = parse_queue(queue_reader())
        except ReadError:
            st.queue = None
    except ReadError as e:
        return [CheckResult(check_id="mail:read", source=SRC_MAIL, category="메일 중계 기록", asset="mail-relay", level="중",
                            failed=True, fail_threshold=2, title="메일 중계 기록을 읽지 못함(2회 연속)",
                            ok_title="메일 중계 기록 읽기", detail=f"컨테이너 {cfg.mail_container}: {e}")], None
    res = evaluate(st, (until - since).total_seconds() / 60)
    res.append(CheckResult(check_id="mail:read", source=SRC_MAIL, category="메일 중계 기록", asset="mail-relay", level="정상",
                           title="메일 중계 기록을 읽지 못함", ok_title="메일 중계 기록 읽기"))
    return res, st
