"""기록 보내기(IF-AI-25, AI 06 2절): 경보 조사 에이전트가 나중에 조건을 걸어 찾아볼 원본에 가까운 기록을 모은다.

경보는 "이상이 생겼다"는 요약이고, 기록은 그 뒤에 무슨 일이 있었는지 찾아볼 재료다. 일곱 종류다.

| 종류 | 원본 | 묶는 법·상한 |
|---|---|---|
| 통신 | 방화벽 `drops.log`·`spoof.log` | 같은 (분, 출발지, 목적지, 포트)는 한 줄, values `count`. 파일마다 한 번에 300줄 |
| 로그인 | 원격 접속 성공(DB 이력, 계정 포함)·실패(로그, 계정은 안 보냄) | 같은 분·주소의 실패는 한 줄(`count`). 각 300줄 |
| 로그 | 설정한 컨테이너의 `docker logs --timestamps`, 설정한 로그 파일 | 한 번에 읽은 것 중 같은 글은 한 줄(`count`). 곳마다 오류·경고 150줄 + 그 밖 최근 50줄 |
| 변경 | 설정 파일의 추가·삭제된 줄, 컨테이너 시작·중지 | 파일마다 40줄. 설정 파일은 첫 실행에 기준만 저장 |
| 프로세스 | 설정한 컨테이너의 `docker top` | 서버마다 한 묶음(같은 `at`). 목록이 바뀌었거나 10분이 지났을 때만. 컨테이너마다 200줄 |
| 용량 | SQL Server 로그 상태·열린 트랜잭션, 설정한 폴더(`capacity.py`, 설계 AI 11) | 바뀔 때나 10분마다만. DB·폴더마다 한 줄, 트랜잭션은 DB마다 다섯까지 |
| 반출 | DLP 검사기 컨테이너의 판정 JSON 줄(AI 07 3절, `PLANTCOLLECT_DLP_CONTAINER`) | 메일 한 통·받는 도메인마다 한 줄. 한 번에 300줄(차단·보류를 먼저, 나머지는 최근 것) |

상한을 넘기면 자른 만큼을 알리는 `로그` 한 줄(서비스 `plantcollect`)을 더한다.

- 보내기 전에 `text`에서 비밀번호·토큰 꼴을 `***`로, 메일 주소를 `메일(도메인)`으로 바꾸고 `http(s)://`를 떼고 1,000자로 자른다(`mask`).
  허브는 글에 링크나 메일 주소가 있으면 주입 의심으로 보고 모델에 본문을 주지 않는다. 그대로 두면 메일 서버 로그를 조사에 쓸 수 없다.
- 허브의 글 칸 정규식에 맞지 않는 값은 `_`로 바꾸거나(이름·서비스) 그 칸을 뺀다(계정). 한 줄 때문에 묶음 전체가 422가 되지 않게 한다.
- `source_id`는 내용에서 만든 해시라 같은 기록을 다시 보내도 허브가 건너뛴다. 읽는 창은 **지금까지**다: 분 단위로 끊으면 경보가 난 바로 그때의 기록이
  빠진다. 한 분이 두 주기에 걸치면 두 줄로 나가고, 묶음의 `source_id`는 첫 기록의 시각으로 만들어 서로 겹치지 않는다.
- 커서(`state.data["rec"]`)는 허브가 받은 뒤에만 앞으로 옮긴다(`runner`). 오래 끊겨도 `BACK_MAX`(6시간) 전부터만 읽는다.
- 읽는 일은 `IO`로 바꿔 끼울 수 있다(시험은 Docker 없이 가짜 읽기 함수를 쓴다).
"""

from __future__ import annotations

import difflib
import hashlib
import json
import logging
import os
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any

from . import capacity
from .checks import dlp, firewall, remote
from .checks.mail import ReadError, _docker
from .config import Config
from .model import KST, iso, shift_to

log = logging.getLogger("plantcollect")

FIRST_BACK = timedelta(minutes=15)  # 커서가 없을 때 처음 읽는 폭(점검 `_window`와 같다)
BACK_MAX = timedelta(hours=6)  # 오래 끊겼다 이어도 이보다 먼저 것은 읽지 않는다
FLOW_CAP = 300
LOGIN_CAP = 300
LOG_BAD_CAP, LOG_OK_CAP = 150, 50
CONFIG_CAP = 40
PROC_CAP = 200
XFER_CAP = 300
XFER_NAMES = 10  # 기록 글에 적는 파일 이름 수(나머지는 개수만)
FILE_NAME_MAX = 100  # 판정 줄의 파일 이름 상한(계약)
PROC_EVERY = timedelta(minutes=10)  # 프로그램 목록이 그대로여도 이만큼마다 다시 보낸다
CONFIG_LINES = 3000  # 설정 파일에서 기억하는 줄 수의 상한
CONFIG_LINE_LEN = 200
FILE_FIRST = 64 * 1024  # 로그 파일을 처음 읽을 때 끝에서 이만큼
FILE_MAX = 256 * 1024  # 한 주기에 읽는 상한(밀렸으면 끝에서 이만큼만)
TEXT_MAX = 1000
VALUE_MAX = 60

WORD = re.compile(r"[\w가-힣.:/@\-]{1,100}")  # 허브의 글 칸 규칙(IF-AI-25)
_NOT_WORD = re.compile(r"[^\w가-힣.:/@\-]")
LEVELS = ("정보", "경고", "오류")


# ---------------------------------------------------------------- 글 다듬기

_KEY = r"(?:pass(?:word|wd)?|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential)"
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_PEM = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*")
_URL_AUTH = re.compile(r"(?i)(https?://[^/\s:@]*):[^/\s@]+@")  # http://계정:비밀번호@주소
_AUTH = re.compile(r"(?i)\b(authorization\s*[:=]\s*)(?:(bearer|basic|token)\s+)?\S+")
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{6,}")
_FLAG = re.compile(r"(?i)(--(?:[\w-]*-)?(?:password|passwd|pass|token|secret|api-?key|key)\b(?:\s+|=))(\S+)")
_KV = re.compile(rf"(?i)(\b[\w.-]*{_KEY}[\w.-]*[\"']?\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&\"']+)")  # 환경변수 꼴 DB_PASSWORD=… 포함
_SCHEME = re.compile(r"(?i)https?://")
_MAIL = re.compile(r"[A-Za-z0-9._%+=\-]+@([A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+)")
_CTRL = re.compile(r"[\x00-\x1f\x7f]")


def mask(text: str) -> str:
    """비밀번호·토큰 꼴을 `***`로, `http(s)://`를 떼고, 한 줄 1,000자로. 허브는 글의 링크를 주입 의심으로 본다(`model.no_scheme`와 같은 취지)."""
    s = _ANSI.sub("", text)
    s = _PEM.sub("-----BEGIN PRIVATE KEY----- ***", s)
    s = _URL_AUTH.sub(r"\1:***@", s)
    s = _AUTH.sub(lambda m: f"{m[1]}{m[2] + ' ' if m[2] else ''}***", s)
    s = _FLAG.sub(r"\1***", s)
    s = _KV.sub(r"\1***", s)
    s = _BEARER.sub(r"\1 ***", s)
    s = _SCHEME.sub("", s)
    s = _MAIL.sub(r"메일(\1)", s)
    return _CTRL.sub(" ", s).strip()[:TEXT_MAX]


def word(v: Any) -> str | None:
    """허브 글 칸에 맞게. 맞지 않는 글자는 `_`로 바꾼다."""
    s = "" if v is None else str(v).strip()
    if not s:
        return None
    return s if WORD.fullmatch(s) else (_NOT_WORD.sub("_", s)[:100] or None)


def clean_values(d: dict[str, Any]) -> dict[str, Any]:
    """숫자나 60자 이내 글, JSON 500자 이내."""
    out: dict[str, Any] = {}
    for k, v in d.items():
        if v is None:
            continue
        if isinstance(v, bool):
            v = int(v)
        if isinstance(v, str):
            v = mask(v)[:VALUE_MAX]
        elif isinstance(v, float):
            if v != v or v in (float("inf"), float("-inf")):
                continue
            v = round(v, 2)
        elif not isinstance(v, int):
            continue
        out[str(k)[:40]] = v
    while out and len(json.dumps(out, ensure_ascii=False)) > 500:
        out.popitem()
    return out


# 우리 시스템은 한국어로 남긴다: "ERP 프로그램이 끝났습니다(종료 코드 1)"
ERR = re.compile(r"(?i)\b(?:error|fatal|critical|panic|traceback|segfault)\b|\w*exception\b|종료 코드 [1-9]")
WARN = re.compile(r"(?i)실패|거절|\b(warn(?:ing)?|fail(?:ed|ure)?|denied|refused|reject(?:ed)?|timeout|timed out|deferred|bounced|blocked|dropped)\b")


def classify(line: str) -> str:
    return "오류" if ERR.search(line) else "경고" if WARN.search(line) else "정보"


def split_name(name: str) -> tuple[str, str]:
    """`서버/서비스`. 슬래시가 없으면 서버 이름이 서비스 이름도 된다."""
    host, sep, service = name.partition("/")
    return (host, service) if sep and service else (name.replace("/", ""), name.replace("/", ""))


# ---------------------------------------------------------------- 시각

DOCKER_TS = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?Z (.*)$", re.S)
CLOCK = re.compile(r"^(\d\d):(\d\d):(\d\d)(?:[.,]\d+)?(?=\s)")
LINE_TIME = re.compile(r"(\d{4})-(\d\d)-(\d\d)[T ](\d\d):(\d\d):(\d\d)(?:[.,]\d+)?\s*(Z|[+-]\d\d:?\d\d)?")


def resolve_clock(hms: tuple[int, int, int], since: datetime, until: datetime, tz=KST) -> datetime:
    """날짜 없이 시각만 있는 줄: 읽은 창 [since, until)에서 그 시각이 될 수 있는 가장 늦은 날을 고른다(자정을 넘는 창도 맞는다)."""
    u = until.astimezone(tz)
    best = None
    for back in (0, 1, 2):
        cand = datetime.combine(u.date() - timedelta(days=back), time(*hms), tz)
        if cand <= until + timedelta(minutes=1) and (best is None or cand > best):
            best = cand
    return max(best, since) if best else until


def stamp(raw: str, since: datetime, until: datetime, fallback: datetime) -> tuple[datetime, str, str]:
    """(시각, 시각을 뗀 줄, 시각 원문). docker 시각(UTC) → 줄 앞의 `HH:MM:SS`(창으로 날짜를 정함) → 읽은 시각."""
    if m := DOCKER_TS.match(raw):
        frac = (m[2] or "")[:7]
        t = datetime.strptime(m[1] + frac, "%Y-%m-%dT%H:%M:%S" + (".%f" if frac else "")).replace(tzinfo=timezone.utc)
        return t.astimezone(KST), m[3], m[1] + (m[2] or "")
    if m := CLOCK.match(raw):
        return resolve_clock((int(m[1]), int(m[2]), int(m[3])), since, until), raw, m[0]
    return fallback, raw, ""


def line_time(line: str, fallback: datetime) -> datetime:
    """로그 파일 줄 앞쪽의 날짜시각. 시간대가 없으면 한국 표준시. 못 읽거나 미래면 읽은 시각."""
    m = LINE_TIME.search(line[:60])
    if not m:
        return fallback
    try:
        t = datetime(*(int(x) for x in m.groups()[:6]))
    except ValueError:
        return fallback
    z = m[7]
    tz = KST if not z else timezone.utc if z == "Z" else timezone(timedelta(hours=int(z[:3]), minutes=int(z[0] + z[-2:])))
    t = t.replace(tzinfo=tz)
    return t if t <= fallback + timedelta(minutes=5) else fallback


# ---------------------------------------------------------------- 읽기(시험이 바꿔 끼운다)

def docker_logs_ts(container: str, since: datetime, until: datetime) -> str:
    return _docker(["logs", "--timestamps", "--since", since.isoformat(), "--until", until.isoformat(), container])


def docker_inspect_state(container: str) -> dict[str, Any]:
    try:
        return json.loads(_docker(["inspect", "--format", "{{json .State}}", container]).strip().splitlines()[0])
    except (ValueError, IndexError):
        raise ReadError("inspect 결과를 읽지 못함") from None


def docker_top(container: str) -> str:
    # Docker Desktop(Windows)에서도 된다(2026-12-14 확인): 호스트(VM)의 ps에 그대로 넘어가 etimes(시작한 지 몇 초)·pcpu를 읽는다
    return _docker(["top", container, "-eo", "pid,user,etimes,pcpu,args"])


def read_from(path: str, pos: int | None) -> tuple[bytes, int, int]:
    """(읽은 바이트, 읽기 시작 위치, 파일 크기). 처음이면 끝 64KB, 파일이 줄었으면(교체) 끝 64KB, 밀렸으면 끝 256KB."""
    try:
        size = os.stat(path).st_size
        start = max(0, size - FILE_FIRST) if pos is None or pos > size else max(pos, size - FILE_MAX)
        with open(path, "rb") as f:
            f.seek(start)
            return f.read(size - start), start, size
    except OSError as e:
        raise ReadError(type(e).__name__) from None


def read_config(path: str) -> tuple[str, datetime]:
    try:
        st = os.stat(path)
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(), datetime.fromtimestamp(st.st_mtime, KST)
    except OSError as e:
        raise ReadError(type(e).__name__) from None


@dataclass
class IO:
    fw: Callable[[str, datetime, datetime], str]  # 기록 파일 이름, 창 → 줄들
    remote_log: Callable[[datetime, datetime], str]  # `--timestamps` 붙은 게이트웨이 로그
    remote_history: Callable[[datetime, datetime], str]  # 계정 \t 주소 \t 시각(UTC 초)
    docker_logs: Callable[[str, datetime, datetime], str]
    inspect: Callable[[str], dict[str, Any]]
    top: Callable[[str], str]
    read_file: Callable[[str, int | None], tuple[bytes, int, int]]
    read_config: Callable[[str], tuple[str, datetime]]
    sql_cap: Callable[[Config], capacity.SqlSnap] = capacity.read_sql  # 용량: DB 로그·열린 트랜잭션
    scan_folder: Callable[[str, str, int, float], capacity.FolderScan] = capacity.scan_folder  # 용량: 폴더 크기


def default_io(cfg: Config) -> IO:
    return IO(fw=(firewall.docker_reader(cfg.fw_container) if cfg.fw_container else (lambda *_: "")),
              remote_log=lambda s, u: docker_logs_ts(cfg.remote_container, s, u),
              remote_history=remote.docker_history_reader(cfg.remote_db_container) if cfg.remote_db_container else (lambda *_: ""),
              docker_logs=docker_logs_ts, inspect=docker_inspect_state, top=docker_top,
              read_file=read_from, read_config=read_config)


def enabled(cfg: Config) -> bool:
    """기록을 보낼 설정이 하나라도 있는가. 하나도 없으면 수집기는 예전처럼 경보만 보낸다."""
    return bool(cfg.fw_container or cfg.remote_container or cfg.remote_db_container or cfg.dlp_container
                or cfg.rec_containers or cfg.rec_files or cfg.rec_configs or capacity_on(cfg))


def capacity_on(cfg: Config) -> bool:
    """용량 기록(`capacity.py`): SQL Server 로그인이 있거나 폴더를 적었으면 돈다."""
    return bool(cfg.mssql_host and cfg.mssql_password) or bool(cfg.folders)


# ---------------------------------------------------------------- 만들기

PREFIX = {"통신": "net", "로그인": "login", "로그": "log", "변경": "chg", "프로세스": "proc", "반출": "xfer", "용량": "cap"}


class Maker:
    """기록 한 줄을 허브 규칙에 맞춰 만든다. 시연 날짜가 있으면 at의 날짜도 옮긴다(`PLANTCOLLECT_DEMO_TODAY`)."""

    def __init__(self, cfg: Config, now: datetime):
        self.names = dict(cfg.fw_hosts)
        self.addr = {n: a for a, n in cfg.fw_hosts}
        self.delta = shift_to(now, cfg.demo_today) - now

    def make(self, kind: str, key: tuple, at: datetime, host: str, *, src: str | None = None, dst: str | None = None,
             port: int | None = None, action: str | None = None, user: str | None = None, service: str | None = None,
             level: str | None = None, text: str | None = None, values: dict[str, Any] | None = None) -> dict[str, Any]:
        digest = hashlib.sha1("|".join(str(k) for k in (kind, *key)).encode("utf-8")).hexdigest()[:24]
        r: dict[str, Any] = {"kind": kind, "source_id": f"{PREFIX[kind]}-{digest}", "at": iso(at + self.delta),
                             "host": word(host) or "unknown"}
        if src and (w := word(src)):
            r["src"] = w
            if n := word(self.names.get(src)):
                r["src_name"] = n
        if dst and (w := word(dst)):
            r["dst"] = w
            if n := word(self.names.get(dst)):
                r["dst_name"] = n
        if port is not None and 0 <= port <= 65535:
            r["port"] = port
        for k, v in (("action", action), ("service", service)):
            if v and (w := word(v)):
                r[k] = w
        if user and WORD.fullmatch(user):  # 맞지 않으면 바꾸지 않고 뺀다(다른 사람의 이름이 될 수 있다)
            r["user"] = user
        if level in LEVELS:
            r["level"] = level
        if text:
            r["text"] = mask(text)
        if values and (v := clean_values(values)):
            r["values"] = v
        return r


@dataclass
class Batch:
    records: list[dict[str, Any]] = field(default_factory=list)
    commit: dict[str, Any] = field(default_factory=dict)  # 허브가 받은 뒤에 커서로 옮길 값
    notes: list[str] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        return dict(Counter(r["kind"] for r in self.records))


class Ctx:
    def __init__(self, cfg: Config, cur: dict[str, Any], now: datetime, io: IO):
        self.cfg, self.cur, self.now, self.io = cfg, cur, now, io
        self.until = now.replace(microsecond=0)
        # 설정(`PLANTCOLLECT_FIRST_BACK_SEC`)이 기본(900초)이면 FIRST_BACK 그대로다
        self.first_back = FIRST_BACK if cfg.first_back_sec == 900 else timedelta(seconds=cfg.first_back_sec)
        self.mk = Maker(cfg, now)
        self.batch = Batch()

    def window(self, key: str) -> tuple[datetime, datetime] | None:
        """지난 커서(없으면 15분 전)부터 지금까지(지금 초는 다음 창에서 읽는다). 6시간보다 오래된 것은 읽지 않는다. 읽을 것이 없으면 None."""
        v = self.cur.get(key)
        since = datetime.fromisoformat(v).replace(tzinfo=self.now.tzinfo) if isinstance(v, str) else self.until - self.first_back
        since = max(since, self.until - BACK_MAX)
        if self.cfg.ignore_before:
            since = max(since, self.cfg.ignore_before)
        return (since, self.until) if since < self.until else None

    def done(self, key: str, rows: list[dict[str, Any]], value: Any = None) -> None:
        self.batch.records += rows
        self.batch.commit[key] = iso(self.until) if value is None else value

    def cut_note(self, host: str, since: datetime, what: str, total: int, kept: int, unit: str = "줄") -> dict[str, Any]:
        return self.mk.make("로그", ("cut", host, what, iso(since)), self.until, host, service="plantcollect", level="경고",
                            text=f"{what} {total}{unit} 중 {kept}{unit}만 보냄(상한)", values={"total": total, "kept": kept})

    @contextmanager
    def guard(self, what: str) -> Iterator[None]:
        """한 곳이 틀려도 다른 곳은 읽는다. 틀린 곳은 커서를 옮기지 않아 다음에 다시 읽는다."""
        try:
            yield
        except ReadError as e:
            self.batch.notes.append(f"{what}: 읽지 못함({e})")
        except Exception as e:  # noqa: BLE001
            self.batch.notes.append(f"{what}: 오류 {type(e).__name__}")
            log.exception("기록 %s 오류", what)


# ---------------------------------------------------------------- 통신

def flows(c: Ctx) -> None:
    w = c.window("net")
    if not w:
        return
    since, until = w
    with c.guard("통신"):
        rows: list[dict[str, Any]] = []
        for name, service in (("drops.log", "drops"), ("spoof.log", "spoof")):
            groups: dict[tuple, list] = {}  # (분, 출발지, 목적지, 포트) → [출발 포트들, 처음 시각, TCP/UDP]
            for line in c.io.fw(name, since, until).splitlines():
                m = firewall.LINE.match(line)
                if not m or m["rest"].startswith("Flags") and not m["rest"].startswith("Flags [S],"):  # 새 연결 시도만
                    continue
                try:
                    t = datetime.strptime(line[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(KST)
                except ValueError:
                    continue
                g = groups.setdefault((t.strftime("%Y-%m-%d %H:%M"), m["src"], m["dst"], int(m["dp"])),
                                      [set(), t, "tcp" if m["rest"].startswith("Flags") else "udp"])
                g[0].add(m["sp"])  # 재전송은 한 번으로 센다(출발 포트가 같다)
                g[1] = min(g[1], t)
            top = sorted(groups.items(), key=lambda kv: (-len(kv[1][0]), kv[1][1]))[:FLOW_CAP]
            for (_, src, dst, port), (sports, first, proto) in top:
                rows.append(c.mk.make("통신", ("fw", service, iso(first), src, dst, port), first, "fw", src=src, dst=dst, port=port,
                                      action="차단", service=service, values={"count": len(sports), "proto": proto}))
            if len(groups) > FLOW_CAP:
                rows.append(c.cut_note("fw", since, f"{name} 차단 묶음", len(groups), FLOW_CAP, "개"))
        c.done("net", rows)


# ---------------------------------------------------------------- 로그인

def logins(c: Ctx) -> None:
    host, dst = "remote", c.mk.addr.get("remote")
    if c.cfg.remote_container and (w := c.window("login-fail")):
        since, until = w
        with c.guard("로그인 실패"):
            groups: dict[tuple, list] = {}  # (분, 주소) → [실패 수, 막힌 수, 처음 시각]
            for raw in c.io.remote_log(since, until).splitlines():
                t, line, _ = stamp(raw, since, until, until)
                blocked = remote.BLOCKED.match(line)
                m = remote.FAILED.match(line) or blocked  # 로그의 계정명은 상대가 적은 글이라 읽지도 보내지도 않는다
                if not m:
                    continue
                g = groups.setdefault((t.strftime("%Y-%m-%d %H:%M"), m["ip"]), [0, 0, t])
                g[0] += 1
                g[1] += bool(blocked)
                g[2] = min(g[2], t)
            top = sorted(groups.items(), key=lambda kv: (-kv[1][0], kv[1][2]))[:LOGIN_CAP]
            rows = [c.mk.make("로그인", ("fail", host, iso(first), ip), first, host, src=ip, dst=dst, action="실패", service="guacamole",
                              values={"count": n, "blocked": b}) for (_, ip), (n, b, first) in top]
            if len(groups) > LOGIN_CAP:
                rows.append(c.cut_note(host, since, "로그인 실패 묶음", len(groups), LOGIN_CAP, "개"))
            c.done("login-fail", rows)
    if c.cfg.remote_db_container and (w := c.window("login-ok")):
        since, until = w
        with c.guard("로그인 성공"):
            rows = []
            lines = c.io.remote_history(since, until).splitlines()
            for line in lines:  # 계정 \t 주소 \t 시각(UTC 초)
                cols = line.split("\t")
                if len(cols) == 3 and cols[2].isdigit():
                    t = datetime.fromtimestamp(int(cols[2]), timezone.utc).astimezone(KST)
                    rows.append(c.mk.make("로그인", ("ok", host, cols[2], cols[0], cols[1]), t, host, src=cols[1] or None, dst=dst,
                                          action="성공", user=cols[0], service="guacamole"))
            if len(rows) > LOGIN_CAP:
                rows = rows[-LOGIN_CAP:] + [c.cut_note(host, since, "로그인 성공", len(rows), LOGIN_CAP)]
            c.done("login-ok", rows)


# ---------------------------------------------------------------- 로그

@dataclass
class Line:
    at: datetime
    level: str
    text: str
    key: str  # source_id를 만드는 값(시각 원문이나 파일 위치)


def log_rows(c: Ctx, host: str, service: str, items: list[Line], since: datetime) -> list[dict[str, Any]]:
    """같은 글은 마지막 것 한 줄로 묶고 횟수를 적는다. 오류·경고는 곳마다 최근 150줄, 그 밖은 최근 50줄. 넘으면 자른 만큼을 알린다."""
    same: dict[tuple[str, str], list] = {}  # (단계, 시각을 뺀 글) → [마지막 줄, 횟수, 처음 시각]
    for x in items:
        g = same.setdefault((x.level, LINE_TIME.sub("", x.text)), [x, 0, x.at])
        g[0], g[1] = x, g[1] + 1
    groups = sorted(same.values(), key=lambda g: g[0].at)
    bad = [g for g in groups if g[0].level != "정보"]
    ok = [g for g in groups if g[0].level == "정보"]
    keep = sorted(bad[-LOG_BAD_CAP:] + ok[-LOG_OK_CAP:], key=lambda g: g[0].at)
    rows = [c.mk.make("로그", (host, service, x.key, x.text), x.at, host, service=service, level=x.level, text=x.text,
                      values={"count": n, "first": iso(first + c.mk.delta)} if n > 1 else None) for x, n, first in keep]
    if len(keep) < len(groups):
        rows.append(c.cut_note(host, since, f"{service} 로그", len(groups), len(keep)))
    return rows


def container_logs(c: Ctx) -> None:
    for name, container in c.cfg.rec_containers:
        host, service = split_name(name)
        if not (w := c.window("log:" + name)):
            continue
        since, until = w
        with c.guard(f"로그 {name}"):
            items = []
            for raw in c.io.docker_logs(container, since, until).splitlines():
                t, line, key = stamp(raw, since, until, until)
                if line.strip():
                    items.append(Line(t, classify(line), mask(line), key))
            items.sort(key=lambda x: x.at)  # 표준 출력과 오류는 따로 읽혀 순서가 섞인다
            c.done("log:" + name, log_rows(c, host, service, items, since))


def file_logs(c: Ctx) -> None:
    for name, path in c.cfg.rec_files:
        host, service = split_name(name)
        key = "file:" + name
        pos = (c.cur.get(key) or {}).get("pos")
        with c.guard(f"로그 파일 {name}"):
            data, start, _ = c.io.read_file(path, pos)
            end = data.rfind(b"\n") + 1  # 다 쓴 줄까지만 읽는다
            skip = 0
            if start > 0 and start != pos:  # 중간부터 읽었으면 첫 줄은 잘렸다
                skip = data.find(b"\n") + 1
                if end == 0:
                    end = len(data)
            items, off = [], skip
            for raw in data[skip:end].split(b"\n"):
                text = raw.decode("utf-8", errors="replace").rstrip("\r")
                if text.strip():
                    items.append(Line(line_time(text, c.now), classify(text), mask(text), str(start + off)))
                off += len(raw) + 1
            rows = log_rows(c, host, service, items, c.until - c.first_back)
            c.done(key, rows, {"pos": start + max(end, skip)})


# ---------------------------------------------------------------- 변경

def norm_lines(text: str) -> list[str]:
    """비교할 줄: 비밀값을 가리고 줄 끝 공백·빈 줄을 뺀다. 상태 파일에는 이것만 둔다."""
    return [m[:CONFIG_LINE_LEN] for line in text.splitlines() if line.strip() and (m := mask(line))][:CONFIG_LINES]


def diff_lines(old: list[str], new: list[str]) -> list[tuple[str, str]]:
    """(추가|삭제, 줄). 최장 공통 부분열로 비교하므로 줄이 옮겨져도 바뀐 만큼만 나온다."""
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag in ("delete", "replace"):
            out += [("삭제", x) for x in old[i1:i2]]
        if tag in ("insert", "replace"):
            out += [("추가", x) for x in new[j1:j2]]
    return out


def configs(c: Ctx) -> None:
    for name, path in c.cfg.rec_configs:
        host, service = split_name(name)
        key = "cfg:" + name
        with c.guard(f"설정 파일 {name}"):
            text, mtime = c.io.read_config(path)
            new = norm_lines(text)
            old = (c.cur.get(key) or {}).get("lines")
            rows: list[dict[str, Any]] = []
            if old is not None:  # 첫 실행은 기준만 저장한다
                ops = diff_lines(old, new)
                seen: Counter = Counter()
                for action, line in ops[:CONFIG_CAP]:
                    seen[(action, line)] += 1
                    rows.append(c.mk.make("변경", (host, service, int(mtime.timestamp() * 1000), action, line, seen[(action, line)]),
                                          mtime, host, action=action, service=service, text=line))
                if len(ops) > CONFIG_CAP:
                    rows.append(c.mk.make("변경", (host, service, int(mtime.timestamp() * 1000), "cut"), mtime, host, action="수정",
                                          service=service, text=f"바뀐 줄 {len(ops)}줄 중 {CONFIG_CAP}줄만 보냄(상한)",
                                          values={"total": len(ops), "kept": CONFIG_CAP}))
            c.done(key, rows, {"lines": new})


def _docker_time(s: Any) -> datetime | None:
    if not isinstance(s, str) or s.startswith("0001"):
        return None
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?Z", s)
    return datetime.strptime(m[1], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).astimezone(KST) if m else None


def container_events(c: Ctx) -> None:
    for name, container in c.cfg.rec_containers:
        host, service = split_name(name)
        if not (w := c.window("evt:" + name)):
            continue
        since, until = w
        with c.guard(f"컨테이너 {name}"):
            st = c.io.inspect(container)
            rows = []
            if (t := _docker_time(st.get("StartedAt"))) and since <= t < until:
                rows.append(c.mk.make("변경", (host, service, "start", iso(t)), t, host, action="시작", service=service, text="컨테이너 시작"))
            if (t := _docker_time(st.get("FinishedAt"))) and since <= t < until:
                code = st.get("ExitCode")
                rows.append(c.mk.make("변경", (host, service, "stop", iso(t)), t, host, action="중지", service=service,
                                      text=f"컨테이너 중지(종료 코드 {code})", values={"exit_code": code, "oom": st.get("OOMKilled")}))
            c.done("evt:" + name, rows)


# ---------------------------------------------------------------- 프로세스

def parse_top(text: str) -> list[tuple[int, str, int, float, str]]:
    """`docker top -eo pid,user,etimes,pcpu,args` → (pid, 계정, 뜬 지 몇 초, CPU %, 명령줄)."""
    lines = [x for x in text.splitlines() if x.strip()]
    if not lines or lines[0].split()[:4] != ["PID", "USER", "ELAPSED", "%CPU"]:
        raise ReadError("docker top 머리글이 예상과 다름")
    out = []
    for line in lines[1:]:
        p = line.split(None, 4)
        if len(p) == 5 and p[0].isdigit() and p[2].isdigit():
            try:
                out.append((int(p[0]), p[1], int(p[2]), float(p[3]), p[4]))
            except ValueError:
                continue
    return out


def program(args: str) -> str:
    first = args.split(None, 1)[0] if args.strip() else ""
    return (PureWindowsPath(first) if "\\" in first else PurePosixPath(first)).name.strip("[]:") or "unknown"


def processes(c: Ctx) -> None:
    """서버마다 한 묶음(`at`이 같다). 허브는 그 서버의 가장 최근 묶음을 지금의 목록으로 본다. 그래서 한 서버에 컨테이너가 여럿이면 함께 보낸다.
    목록이 그대로면 `PROC_EVERY`마다 한 번만 보낸다. 컨테이너 하나라도 읽지 못하면 그 서버는 이번에 보내지 않는다."""
    hosts: dict[str, list[str]] = {}
    for name, container in c.cfg.rec_containers:
        hosts.setdefault(split_name(name)[0], []).append(container)
    at = iso(c.now)
    for host, containers in hosts.items():
        with c.guard(f"프로세스 {host}"):
            found = [x for k in containers for x in parse_top(c.io.top(k))[:PROC_CAP]]
            sig = hashlib.sha1("\n".join(sorted(f"{pid} {args}" for pid, _, _, _, args in found)).encode("utf-8")).hexdigest()[:16]
            key, old = "proc:" + host, c.cur.get("proc:" + host) or {}
            if old.get("sig") == sig and c.now - datetime.fromisoformat(old["at"]).replace(tzinfo=c.now.tzinfo) < PROC_EVERY:
                continue
            c.done(key, [c.mk.make("프로세스", (host, at, pid, args), c.now, host, service=program(args), text=args,
                                   values={"pid": pid, "run_as": user, "up_sec": up, "cpu": cpu}) for pid, user, up, cpu, args in found],
                   {"sig": sig, "at": at})


# ---------------------------------------------------------------- 반출(DLP 판정)

def _xfer_text(v: dlp.Verdict) -> str:
    """`첨부 <이름들> · 걸린 규칙 <…> · 문서 <번호들> · 승인 <번호 또는 어긋난 까닭 또는 없음>`. 이름은 바깥 사람이 정한 글이라 `mask`가 가린다."""
    names = [f["name"] for f in v.files if f["name"]]
    shown = ", ".join(names[:XFER_NAMES]) + (f" 외 {len(names) - XFER_NAMES}개" if len(names) > XFER_NAMES else "")
    return " · ".join([f"첨부 {shown or '없음'}", f"걸린 규칙 {', '.join(v.rules) or '없음'}", f"문서 {', '.join(v.docs) or '없음'}",
                       f"승인 {v.approval or v.approval_near or '없음'}"])


def transfers(c: Ctx) -> None:
    """DLP 판정 줄 → 기록 `반출`. source_id는 (메일 id, 받는 도메인)으로 만든다. 읽지 못한 줄·판정이 아닌 줄은 건너뛴다.
    한 번에 300줄을 넘으면 차단·보류를 먼저 남기고 나머지는 최근 것부터 채운 뒤 자른 만큼을 알린다."""
    if not (w := c.window("dlp")):
        return
    since, until = w
    with c.guard("반출"):
        items: list[tuple[datetime, dlp.Verdict]] = []
        for i, raw in enumerate(c.io.docker_logs(c.cfg.dlp_container, since, until).splitlines()):
            t, line, _ = stamp(raw, since, until, until)
            try:
                v = dlp.parse_line(line, i)
            except ValueError:
                continue
            if v is not None:
                items.append((v.at or t, v))
        seen: dict[tuple[str, str | None], tuple[datetime, dlp.Verdict]] = {}
        for t, v in items:  # 같은 (메일, 받는 도메인)은 한 줄
            seen.setdefault((v.id, v.rcpt_domain), (t, v))
        rows = sorted(seen.values(), key=lambda x: (x[0], x[1].order))
        keep = rows
        if len(rows) > XFER_CAP:
            bad = [x for x in rows if x[1].action != "허용"][-XFER_CAP:]
            room = XFER_CAP - len(bad)
            keep = sorted([*bad, *([x for x in rows if x[1].action == "허용"][-room:] if room > 0 else [])], key=lambda x: (x[0], x[1].order))
        out = []
        for t, v in keep:
            r = c.mk.make("반출", (v.id, v.rcpt_domain or ""), t, "relay", src=v.src, dst=v.rcpt_domain, action=v.action, user=v.sender,
                          service="mail", text=_xfer_text(v),
                          values={"files": len(v.files), "bytes": v.bytes, "grade": v.grade, "rcpt_count": v.rcpt_count,
                                  "internal": v.internal, "registered": bool(v.docs), "id": v.id})
            if v.partner and (n := word(v.partner)):  # 협력사 이름은 정책에 등록한 이름이다(미등록 도메인이면 비운다)
                r["dst_name"] = n
            out.append(r)
        if len(rows) > len(keep):
            out.append(c.cut_note("relay", since, "반출 판정", len(rows), len(keep)))
        c.done("dlp", out)


def collect(cfg: Config, rec: dict[str, Any], now: datetime, io: IO | None = None) -> Batch:
    """한 번 모은다. `rec`는 지난 커서(`state.data["rec"]`). 커서는 고치지 않고 `Batch.commit`에 담아 돌려준다.
    docker 명령이 컨테이너마다 여러 번이라(실습망 16개에 한 주기 10초) 단계를 나란히 돌리고 단계 순서대로 합친다."""
    io = io or default_io(cfg)
    steps = [fn for fn, on in [(flows, bool(cfg.fw_container)), (logins, bool(cfg.remote_container or cfg.remote_db_container)),
                               (container_logs, bool(cfg.rec_containers)), (file_logs, bool(cfg.rec_files)),
                               (configs, bool(cfg.rec_configs)), (container_events, bool(cfg.rec_containers)),
                               (processes, bool(cfg.rec_containers)), (transfers, bool(cfg.dlp_container)),
                               (capacity.capacity, capacity_on(cfg))] if on]

    def run(fn: Callable[[Ctx], None]) -> Batch:
        c = Ctx(cfg, rec, now, io)
        try:
            fn(c)
        except Exception as e:  # noqa: BLE001 - 기록 점검의 오류가 다른 점검을 막지 않는다
            c.batch.notes.append(f"{fn.__name__}: 오류 {type(e).__name__}")
            log.exception("기록 %s 오류", fn.__name__)
        return c.batch

    out = Batch()
    if steps:
        with ThreadPoolExecutor(max_workers=len(steps)) as pool:
            for b in pool.map(run, steps):
                out.records += b.records
                out.commit.update(b.commit)
                out.notes += b.notes
    return out
