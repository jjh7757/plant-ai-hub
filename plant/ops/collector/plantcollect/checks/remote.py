"""원격 접속 게이트웨이 기록(15분): 로그인 실패 반복, 실패 뒤 성공, 업무 시간 밖 접속. 허브에는 출처 `VPN`(원격 접속 계열)으로 보낸다.

- **실패**는 게이트웨이(Guacamole) 로그에서 읽는다. 5번 틀린 주소는 게이트웨이가 스스로 막고, 그 뒤 시도를 "Blocking …"으로 남긴다.
- **성공**은 로그가 아니라 게이트웨이 DB의 접속 이력(`guacamole_user_history`)에서 읽는다. 로그인 창의 계정 칸에 줄바꿈을 넣으면
  로그에 가짜 "로그인 성공" 줄을 쓸 수 있다(2026-12-13 실측). 실패 줄도 꾸밀 수 있지만, 그러면 경보가 늘 뿐 숨길 수는 없다.
- 로그에 적힌 계정명은 상대가 적은 글이므로 보내지 않는다. 접속 이력의 계정(실제 있는 계정)만 `user`로 보낸다.

판정(AI 05 5절)
- 로그인 실패: 한 주소에서 5번 이상이면 중
- 실패 뒤 성공: 5번 이상 실패한 주소에서 로그인에 성공하면 상(알아맞혔을 수 있다)
- 업무 시간(평일 07~20시) 밖 로그인: 하. 원격 근무자에게는 있을 수 있는 일이라 확인만 한다
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone

from ..config import Config
from ..model import KST, SRC_VPN, CheckResult
from .mail import ReadError, _docker, docker_log_reader

FAIL_MID = 5
_HEAD = r"^\d\d:\d\d:\d\d\.\d+ \[[^\]]+\] WARN +\S+ - "
FAILED = re.compile(_HEAD + r"Authentication attempt from (?P<ip>[0-9a-fA-F.:]+) for user ")
BLOCKED = re.compile(_HEAD + r'Blocking authentication attempt from address "(?P<ip>[0-9a-fA-F.:]+)"')


@dataclass(frozen=True)
class Login:
    user: str
    ip: str
    at: datetime


@dataclass
class RemoteStats:
    failed: Counter = field(default_factory=Counter)  # 주소 → 실패(막힌 시도 포함)
    blocked: int = 0
    logins: list[Login] = field(default_factory=list)
    off_hours: list[Login] = field(default_factory=list)


def is_off_hours(t: datetime, hours: tuple[int, int]) -> bool:
    t = t.astimezone(KST)
    return t.weekday() >= 5 or not hours[0] <= t.hour < hours[1]


def parse(log: str, history: str, hours: tuple[int, int]) -> RemoteStats:
    st = RemoteStats()
    for line in log.splitlines():
        if m := FAILED.match(line):
            st.failed[m["ip"]] += 1
        elif m := BLOCKED.match(line):
            st.failed[m["ip"]] += 1
            st.blocked += 1
    for line in history.splitlines():  # 계정 \t 주소 \t 시각(UTC 초)
        cols = line.split("\t")
        if len(cols) == 3 and cols[2].isdigit():
            st.logins.append(Login(cols[0], cols[1], datetime.fromtimestamp(int(cols[2]), timezone.utc)))
    st.off_hours = [x for x in st.logins if is_off_hours(x.at, hours)]
    return st


def evaluate(st: RemoteStats, hours: tuple[int, int], window_min: float) -> list[CheckResult]:
    total = sum(st.failed.values())
    span = f"최근 {round(window_min)}분: "
    many = [(ip, n) for ip, n in st.failed.most_common() if n >= FAIL_MID]
    top = ", ".join(f"{ip} {n}번" for ip, n in many[:3])
    won = [x for x in st.logins if st.failed[x.ip] >= FAIL_MID]
    off_users = sorted({x.user for x in st.off_hours})
    when = ", ".join(x.at.astimezone(KST).strftime("%m-%d %H:%M") for x in st.off_hours[:5])
    base = {"source": SRC_VPN, "asset": "remote",
            "metrics": {"failed": total, "blocked": st.blocked, "logins": len(st.logins), "off_hours": len(st.off_hours),
                        "window_min": round(window_min, 1)}}
    return [
        CheckResult(check_id="remote:fail", category="로그인실패", level="중" if many else "정상",
                    title=f"원격 접속 로그인 실패 반복: {top}", ok_title="원격 접속 로그인 실패",
                    detail=span + f"실패 {total}번(게이트웨이가 막은 시도 {st.blocked}번 포함)" + (f". {top}" if top else ""), **base),
        CheckResult(check_id="remote:guessed", category="실패 뒤 성공", level="상" if won else "정상",
                    title=f"원격 접속 {FAIL_MID}회 이상 실패 후 로그인 성공", ok_title="원격 접속 실패 후 성공",
                    detail=span + (", ".join(f"{x.ip} 실패 {st.failed[x.ip]}번 뒤 성공" for x in won[:3]) or "해당 접속이 없습니다."),
                    user=won[0].user if won else None, **base),
        CheckResult(check_id="remote:offhours", category="업무시간 밖 접속", level="하" if st.off_hours else "정상",
                    title=f"업무 시간(평일 {hours[0]:02d}~{hours[1]:02d}시) 외 원격 접속 {len(st.off_hours)}번",
                    ok_title="업무 시간 외 원격 접속", detail=span + (f"계정 {len(off_users)}개, {when}" if st.off_hours else "해당 접속이 없습니다."),
                    user=off_users[0] if len(off_users) == 1 else None, **base),
    ]


def docker_history_reader(container: str) -> Callable[[datetime, datetime], str]:
    def read(since: datetime, until: datetime) -> str:
        sql = ("SELECT username, coalesce(remote_host, ''), floor(extract(epoch FROM start_date))::bigint FROM guacamole_user_history "
               f"WHERE start_date >= to_timestamp({int(since.timestamp())}) AND start_date < to_timestamp({int(until.timestamp())}) "
               "ORDER BY start_date")
        return _docker(["exec", container, "psql", "-U", "guacamole", "-d", "guacamole", "-At", "-F", "\t", "-c", sql])
    return read


def check_remote(cfg: Config, since: datetime, until: datetime, *, log_reader=None, history_reader=None
                 ) -> tuple[list[CheckResult], dict[str, int] | None]:
    """(판정 결과, 이 창의 건수). 기록을 못 읽으면 건수는 None이다(메일 중계 점검과 같은 규칙)."""
    log_reader = log_reader or docker_log_reader(cfg.remote_container)
    history_reader = history_reader or docker_history_reader(cfg.remote_db_container)
    read = CheckResult(check_id="remote:read", source=SRC_VPN, category="원격 접속 기록", level="정상", asset="remote",
                       title="원격 접속 기록 조회 실패(2회 연속)", ok_title="원격 접속 기록 읽기")
    try:
        st = parse(log_reader(since, until), history_reader(since, until), cfg.business_hours)
    except ReadError as e:
        read.level, read.failed, read.fail_threshold = "중", True, 2
        read.detail = f"컨테이너 {cfg.remote_container}·{cfg.remote_db_container}: {e}"
        return [read], None
    return ([*evaluate(st, cfg.business_hours, (until - since).total_seconds() / 60), read],
            {"failed": sum(st.failed.values()), "blocked": st.blocked, "logins": len(st.logins), "off_hours": len(st.off_hours)})
