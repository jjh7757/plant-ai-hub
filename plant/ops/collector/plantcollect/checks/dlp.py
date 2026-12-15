"""자료 유출 방지(DLP) 판정 기록(최근 1시간): 막힌 반출, 우회 시도, 허용된 대량 반출, 검사 서버 이상. 허브에는 출처 `DLP`로 보낸다.

중계 서버의 메일 검사기(`plant/netlab/dlp`)가 메일 한 통·받는 도메인마다 남기는 JSON 한 줄을 컨테이너 표준 출력에서 읽는다.
줄 모양은 설계 AI 07 3절이 정한 계약이다(`{"dlp": 1, "at", "id", "action", "src", "sender", …}`). 여기서는 읽기만 한다.

판정(AI 07 4절). 창은 최근 1시간이고 **밖으로 나가는 것**(`internal`이 거짓)만 본다. 묶는 단위는 보낸 사람이다:
정책의 계정 목록에 있는 `sender`, 없으면(보낸 사람 칸은 상대가 적는 값이다) 보낸 컴퓨터 주소.
- `dlp:send:<계정 또는 주소>`: 통제기술 차단 1통 이상, 차단·보류 3통 이상, 또는 차단 뒤 우회로 보이는 일이 있으면 상. 차단·보류 1~2통이면 중
- `dlp:volume:<계정 또는 주소>`: 허용된 것이라도 파일 20개 이상 또는 50MB 이상이면 상
- `dlp:scanner`: 판정 기록을 읽지 못함(2회 연속) 또는 검사 오류 줄이 있으면 상

"차단 뒤 우회"는 **판정 줄만으로 알 수 있는 범위**에서 이렇게 정했다(같은 묶음 안에서, 첫 차단보다 뒤의 줄):
1. `보류`가 나왔다. 2절의 보류는 `위장`(확장자와 실제 형식이 다름)과 `검사불가`(암호 압축 등)뿐이라, 막힌 사람이 모양을 바꿔 다시 보냈다는 뜻이다
2. `허용`인데 차단된 메일과 **같은 문서 번호**(`docs`)가 들어 있고 **승인이 없다**(`approval`이 비었다). 승인이 있으면 승인된 반출을
   받는 곳을 바로잡아 다시 보낸 것(주소 오타)이라 우회가 아니다
내용을 열어 같은지 보는 것은 검사기의 일이라 여기서 추측하지 않는다(파일 크기나 이름이 비슷하다는 것만으로는 우회로 보지 않는다).

창이 지나 조건이 사라지면 그 점검은 정상으로 돌아가 복구 알림이 간다(`prev`: 지난번에 정상이 아니던 점검 ID).
파일 이름·받는 도메인은 바깥 사람이 정할 수 있는 글이라 제목에는 넣지 않고, 내용에는 링크·메일 주소·`www.`를 뗀 짧은 글로만 넣는다.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from ..config import Config
from ..model import KST, SRC_DLP, CheckResult
from .mail import ReadError, docker_log_reader

SEND_HIGH_COUNT = 3  # 차단·보류가 이만큼(통) 이상이면 상
VOLUME_FILES = 20
VOLUME_BYTES = 50 * 1024 * 1024
MAX_KEYS = 40  # 한 번에 만드는 동적 점검 수의 상한(허브 지금 상태 보고는 200개까지)
KEY_MAX = 40  # 점검 ID에 쓰는 이름의 길이(출처 사건 ID가 100자 안에서 `|` 셋으로 나뉘어야 한다)
ACTIONS = ("허용", "차단", "보류")
SHOW_NAMES, SHOW_DOMAINS, SHOW_DOCS = 3, 3, 5
NAME_SHOW = 40

DOCKER_TS = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z ")
# 판정 줄이 아닌 줄이 오류인가. 시작 줄은 아니다. (계약에 오류 줄 모양이 없어 흔한 낱말로 본다)
ERROR_LINE = re.compile(r"(?i)\b(?:error|fatal|critical|traceback|exception|tempfail|panic)\b|오류|예외")
_KEYCHARS = re.compile(r"[^A-Za-z0-9._@\-]")
_WWW = re.compile(r"(?i)\bwww\.")
_NAME_OK = re.compile(r"[\w가-힣.:/@\-]{1,100}")


@dataclass
class Verdict:
    """판정 줄 하나. 모르는 칸은 비워 둔다(칸이 빠진 줄에도 죽지 않는다)."""

    id: str
    action: str
    at: datetime | None = None
    src: str | None = None
    sender: str | None = None  # 정책의 계정 목록에 있을 때만(`sender_known`)
    rcpt_domain: str | None = None
    rcpt_count: int = 1
    partner: str | None = None
    internal: bool = False
    grade: str = "없음"
    rules: list[str] = field(default_factory=list)
    docs: list[str] = field(default_factory=list)
    files: list[dict[str, Any]] = field(default_factory=list)
    bytes: int = 0
    approval: str | None = None
    approval_near: str | None = None
    order: int = 0  # 읽은 순서(시각이 같을 때)

    @property
    def key(self) -> str:
        """묶는 단위: 보낸 계정, 없으면 보낸 컴퓨터 주소. 점검 ID에 들어가도 되는 글자만 남긴다."""
        return (_KEYCHARS.sub("_", self.sender or self.src or "unknown"))[:KEY_MAX] or "unknown"

    @property
    def when(self) -> tuple[datetime, int]:
        return (self.at or datetime.min.replace(tzinfo=KST), self.order)


@dataclass
class Parsed:
    verdicts: list[Verdict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)  # 판정 줄이 아닌 오류 줄(앞 몇 개만)
    error_count: int = 0
    broken: int = 0  # 판정 줄 같지만 읽지 못한 줄


def _str(v: Any, n: int = 100) -> str | None:
    return v.strip()[:n] or None if isinstance(v, str) else None


def _strs(v: Any, n: int = 100) -> list[str]:
    return [s for x in v if (s := _str(x, n))] if isinstance(v, list) else []


def _int(v: Any) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0


def _time(v: Any) -> datetime | None:
    try:
        t = datetime.fromisoformat(v) if isinstance(v, str) else None
    except ValueError:
        return None
    return t if t is None or t.tzinfo else t.replace(tzinfo=KST)  # 시간대가 없으면 한국 표준시


def parse_line(raw: str, order: int = 0) -> Verdict | None:
    """판정 줄 하나. 판정 줄이 아니면 None, 판정 줄 같은데 읽을 수 없으면 `ValueError`."""
    line = DOCKER_TS.sub("", raw.strip(), count=1).lstrip()
    if not line.startswith("{"):
        return None
    try:
        d = json.loads(line)
    except ValueError:
        if line.startswith('{"dlp"'):
            raise ValueError("깨진 판정 줄") from None
        return None
    if not isinstance(d, dict) or "dlp" not in d:
        return None
    if d.get("dlp") != 1 or d.get("action") not in ACTIONS:  # 모르는 판 번호나 처리는 읽지 않는다
        raise ValueError("모르는 판정 줄")
    files = []
    for f in d.get("files") if isinstance(d.get("files"), list) else []:
        if isinstance(f, dict):
            files.append({"name": _str(f.get("name")) or "", "bytes": _int(f.get("bytes")), "type": _str(f.get("type"), 20) or ""})
    known = d.get("sender_known") is True
    sender = _str(d.get("sender")) if known else None
    sender = sender if sender and _NAME_OK.fullmatch(sender) else None
    rid = _str(d.get("id"), 40) or f"x{hashlib.sha1(line.encode()).hexdigest()[:11]}"  # id가 빠진 줄: 줄 내용으로(같은 줄은 같은 값)
    total = _int(d.get("bytes")) or sum(f["bytes"] for f in files)
    domain = _str(d.get("rcpt_domain"), 100)
    return Verdict(id=rid, action=d["action"], at=_time(d.get("at")), src=_str(d.get("src"), 60), sender=sender,
                   rcpt_domain=domain.lower() if domain else None, rcpt_count=_int(d.get("rcpt_count")) or 1,
                   partner=_str(d.get("partner")), internal=d.get("internal") is True, grade=_str(d.get("grade"), 20) or "없음",
                   rules=_strs(d.get("rules"), 30), docs=_strs(d.get("docs"), 60), files=files, bytes=total,
                   approval=_str(d.get("approval"), 60), approval_near=_str(d.get("approval_near"), 100), order=order)


def parse(text: str) -> Parsed:
    """로그 전체. 판정 줄은 모으고, 깨진 줄·모르는 줄은 세기만 하고, 판정 줄이 아닌 오류 줄은 따로 센다."""
    out = Parsed()
    for i, raw in enumerate(text.splitlines()):
        if not raw.strip():
            continue
        try:
            v = parse_line(raw, i)
        except ValueError:
            out.broken += 1
            continue
        if v is not None:
            out.verdicts.append(v)
        elif ERROR_LINE.search(DOCKER_TS.sub("", raw, count=1)) and not _is_other_json(raw):
            out.error_count += 1
            if len(out.errors) < 3:
                out.errors.append(raw)
    return out


def _is_other_json(raw: str) -> bool:
    """판정 줄이 아닌 JSON 줄. 오류 단계(`level`)가 오류인 것만 오류 줄로 센다."""
    line = DOCKER_TS.sub("", raw.strip(), count=1).lstrip()
    if not line.startswith("{"):
        return False
    try:
        d = json.loads(line)
    except ValueError:
        return False
    return not (isinstance(d, dict) and str(d.get("level", "")).lower() in ("error", "fatal", "critical", "오류"))


# ---------------------------------------------------------------- 글 다듬기(바깥 사람이 정하는 글)

def clean(text: Any, n: int = NAME_SHOW) -> str:
    """경보 내용에 넣는 글. 비밀값·링크·메일 주소·제어 문자를 정리하고(`records.mask`), `www.`를 떼고 n자로 자른다.
    허브는 글에 링크가 있으면 주입 의심으로 보고 제목까지 가린다."""
    from ..records import mask  # records가 이 모듈을 읽어서 함수 안에서 가져온다

    t = " ".join(_WWW.sub("", mask(str(text))).split())
    return t if len(t) <= n else t[: n - 1] + "…"


def _mb(n: int) -> str:
    return f"{n / (1024 * 1024):.1f}MB"


# ---------------------------------------------------------------- 판정

def evasion(rows: list[Verdict]) -> list[Verdict]:
    """첫 차단 뒤에 나온 우회로 보이는 줄(위 모듈 설명의 기준 1·2)."""
    rows = sorted(rows, key=lambda v: v.when)
    first = next((i for i, v in enumerate(rows) if v.action == "차단"), None)
    if first is None:
        return []
    blocked_docs = {d for v in rows[: first + 1] if v.action == "차단" for d in v.docs}
    out = []
    for v in rows[first + 1:]:
        if v.action == "보류" or (v.action == "허용" and not v.approval and blocked_docs & set(v.docs)):
            out.append(v)
        elif v.action == "차단":  # 차단이 이어지면 더 많은 문서를 모은다
            blocked_docs |= set(v.docs)
    return out


def _is_control(v: Verdict) -> bool:
    return v.action == "차단" and (v.grade == "통제기술" or "통제기술" in v.rules)


def _unique(rows: Iterable[Verdict]) -> list[Verdict]:
    """같은 (메일, 받는 도메인)은 한 줄로."""
    seen: dict[tuple[str, str | None], Verdict] = {}
    for v in rows:
        seen.setdefault((v.id, v.rcpt_domain), v)
    return list(seen.values())


def _computers(rows: list[Verdict], names: dict[str, str]) -> list[str]:
    seen = dict.fromkeys(v.src for v in rows if v.src)
    return [names.get(s, s) for s in seen]


def _send(key: str, rows: list[Verdict], cfg: Config, minutes: float) -> CheckResult | None:
    span = f"최근 {round(minutes)}분: "
    names = dict(cfg.fw_hosts)
    bad = [v for v in rows if v.action in ("차단", "보류")]
    if not bad:
        return None
    mails = len({v.id for v in bad})
    blocked, held = len({v.id for v in bad if v.action == "차단"}), len({v.id for v in bad if v.action == "보류"})
    control = len({v.id for v in bad if _is_control(v)})
    evade = evasion(rows)
    high = bool(control or mails >= SEND_HIGH_COUNT or evade)
    computers = _computers(bad, names)
    domains = list(dict.fromkeys(v.rcpt_domain for v in bad if v.rcpt_domain))
    unregistered = sum(1 for d in domains if not any(v.partner for v in bad if v.rcpt_domain == d))
    rules = list(dict.fromkeys(r for v in bad for r in v.rules))
    docs = list(dict.fromkeys(d for v in bad for d in v.docs))
    files = [f["name"] for v in bad for f in v.files if f["name"]]
    near = [v.approval_near for v in bad if v.approval_near]
    sender_label = clean(key, KEY_MAX)
    reasons = ([f"통제기술 자료 {control}통 차단"] if control else []) + ([f"차단·보류 {mails}통"] if mails >= SEND_HIGH_COUNT else []) \
        + (["차단 뒤 우회 의심"] if evade else [])
    title = f"{sender_label}의 회사 밖 메일 차단·보류 {mails}통" + (f": {', '.join(reasons)}" if reasons else "")
    parts = [span + f"밖으로 나가려던 메일 {len({v.id for v in rows})}통 중 차단 {blocked}통·보류 {held}통",
             f"보낸 컴퓨터 {', '.join(clean(c, 30) for c in computers[:SHOW_DOMAINS])}" if computers else "",
             f"받는 곳 {', '.join(clean(d, 30) for d in domains[:SHOW_DOMAINS])}" + (f"(등록되지 않은 곳 {unregistered}곳)" if unregistered else "") if domains else "",
             f"걸린 규칙 {', '.join(clean(r, 20) for r in rules[:SHOW_DOCS])}" if rules else "",
             f"문서 {', '.join(clean(d, 30) for d in docs[:SHOW_DOCS])}" if docs else "",
             f"파일 {', '.join(clean(f) for f in files[:SHOW_NAMES])}" + (f" 외 {len(files) - SHOW_NAMES}개" if len(files) > SHOW_NAMES else "") if files else "",
             f"승인 확인: {', '.join(clean(x, 60) for x in dict.fromkeys(near))}" if near else "",
             f"차단 뒤 우회로 보이는 일 {len(evade)}건(보류 {sum(v.action == '보류' for v in evade)}·승인 없이 같은 문서 허용 "
             f"{sum(v.action == '허용' for v in evade)})" if evade else ""]
    return CheckResult(
        check_id=f"dlp:send:{key}", source=SRC_DLP, category="자료 반출 차단", level="상" if high else "중", title=title,
        ok_title=f"{sender_label}의 회사 밖 메일 차단·보류", detail=". ".join(p for p in parts if p),
        asset=clean(computers[0], 100) if computers else None, user=next((v.sender for v in bad if v.sender), None),
        metrics={"blocked": blocked, "held": held, "mails": mails, "control_blocked": control, "evasion": len(evade),
                 "domains": len(domains), "unregistered_domains": unregistered, "computers": len(computers), "docs": len(docs),
                 "wrong_target": sum("받는 곳 다름" in x for x in near), "expired": sum("기간 지남" in x for x in near),
                 "resent_approved": sum(1 for v in rows if v.action == "허용" and v.approval and set(v.docs) & set(docs)),
                 "window_min": round(minutes, 1)})


def _volume(key: str, rows: list[Verdict], cfg: Config, minutes: float) -> CheckResult | None:
    span = f"최근 {round(minutes)}분: "
    names = dict(cfg.fw_hosts)
    ok = _unique(v for v in rows if v.action == "허용")
    n_files, n_bytes = sum(len(v.files) for v in ok), sum(v.bytes for v in ok)
    if n_files < VOLUME_FILES and n_bytes < VOLUME_BYTES:
        return None
    approved = [v for v in ok if v.approval]
    computers = _computers(ok, names)
    domains = list(dict.fromkeys(v.rcpt_domain for v in ok if v.rcpt_domain))
    docs = list(dict.fromkeys(d for v in ok for d in v.docs))
    label = clean(key, KEY_MAX)
    parts = [span + f"허용된 반출 메일 {len({v.id for v in ok})}통, 파일 {n_files}개·{_mb(n_bytes)}",
             f"승인 번호가 있는 것 파일 {sum(len(v.files) for v in approved)}개" if approved else "승인 번호가 없는 반출",
             f"보낸 컴퓨터 {', '.join(clean(c, 30) for c in computers[:SHOW_DOMAINS])}" if computers else "",
             f"받는 곳 {', '.join(clean(d, 30) for d in domains[:SHOW_DOMAINS])}" if domains else "",
             f"문서 {', '.join(clean(d, 30) for d in docs[:SHOW_DOCS])}" if docs else ""]
    return CheckResult(
        check_id=f"dlp:volume:{key}", source=SRC_DLP, category="대량 반출", level="상",
        title=f"{label}의 허용된 반출이 많음: 파일 {n_files}개·{_mb(n_bytes)}", ok_title=f"{label}의 허용된 반출량",
        detail=". ".join(p for p in parts if p), asset=clean(computers[0], 100) if computers else None,
        user=next((v.sender for v in ok if v.sender), None),
        metrics={"files": n_files, "bytes_mb": round(n_bytes / (1024 * 1024), 1), "mails": len({v.id for v in ok}), "domains": len(domains),
                 "approved_files": sum(len(v.files) for v in approved), "unapproved_files": n_files - sum(len(v.files) for v in approved),
                 "computers": len(computers), "window_min": round(minutes, 1)})


def evaluate(p: Parsed, cfg: Config, window_min: float, prev: Iterable[str] = ()) -> list[CheckResult]:
    outgoing: dict[str, list[Verdict]] = {}
    for v in p.verdicts:
        if not v.internal:
            outgoing.setdefault(v.key, []).append(v)
    found: list[CheckResult] = []
    for key, rows in outgoing.items():
        for fn in (_send, _volume):
            if r := fn(key, rows, cfg, window_min):
                found.append(r)
    rank = {"상": 0, "중": 1}
    found.sort(key=lambda r: (rank[r.level], -r.metrics.get("mails", 0), r.check_id))
    found = found[:MAX_KEYS]
    live = {r.check_id for r in found}
    out = list(found)
    for cid in sorted(set(prev) - live):  # 지난번에 정상이 아니었는데 이번 창에는 없다: 복구
        kind, _, key = cid.removeprefix("dlp:").partition(":")
        if kind in ("send", "volume"):
            out.append(CheckResult(check_id=cid, source=SRC_DLP, category="자료 반출 차단" if kind == "send" else "대량 반출", level="정상",
                                   title="", ok_title=f"{clean(key, KEY_MAX)}의 회사 밖 메일 차단·보류" if kind == "send" else f"{clean(key, KEY_MAX)}의 허용된 반출량"))
    return out


def scanner(p: Parsed, window_min: float, container: str) -> CheckResult:
    """검사 서버 점검. 오류 줄이 창 안에 있으면 상."""
    n = p.error_count
    first = clean(p.errors[0], 120) if p.errors else ""
    return CheckResult(
        check_id="dlp:scanner", source=SRC_DLP, category="DLP 검사 서버", level="상" if n else "정상", asset="dlp",
        title=f"DLP 검사 서버 오류 {n}건", ok_title="DLP 검사 서버",
        detail=f"최근 {round(window_min)}분: 판정 {len(p.verdicts)}줄, 오류 줄 {n}줄" + (f", 읽지 못한 판정 줄 {p.broken}줄" if p.broken else "")
               + (f". 첫 오류: {first}" if first else ""),
        metrics={"errors": n, "verdicts": len(p.verdicts), "unreadable": p.broken, "window_min": round(window_min, 1)})


def check_dlp(cfg: Config, since: datetime, until: datetime, *, reader: Callable[[datetime, datetime], str] | None = None,
              prev: Iterable[str] = ()) -> tuple[list[CheckResult], dict[str, int] | None]:
    """(판정 결과, 이 창의 건수). 기록을 못 읽으면 건수는 None이다(메일 중계 점검과 같은 규칙)."""
    reader = reader or docker_log_reader(cfg.dlp_container)
    minutes = (until - since).total_seconds() / 60
    read = CheckResult(check_id="dlp:scanner", source=SRC_DLP, category="DLP 검사 서버", level="정상", asset="dlp",
                       title="DLP 판정 기록 조회 실패(2회 연속)", ok_title="DLP 검사 서버")
    try:
        text = reader(since, until)
    except ReadError as e:
        read.level, read.failed, read.fail_threshold, read.detail = "상", True, 2, f"컨테이너 {cfg.dlp_container}: {e}"
        return [read], None
    p = parse(text)
    results = [*evaluate(p, cfg, minutes, prev), scanner(p, minutes, cfg.dlp_container)]
    out = [v for v in p.verdicts if not v.internal]
    return results, {"verdicts": len(p.verdicts), "outgoing": len(out), "blocked": sum(v.action == "차단" for v in out),
                     "held": sum(v.action == "보류" for v in out)}
