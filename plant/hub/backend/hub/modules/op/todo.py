"""조사 기록의 "확인 순서"를 할 일 목록으로(AI 02 9.8절).

에이전트가 올린 확인 순서는 글이라, 담당자가 이미 조회된 답까지 기록에서 다시 찾아야 했다. 여기서 세 가지를 한다.

- 같은 일을 시키는 줄을 하나로 묶는다(계정 잠금, 본인 전화 확인처럼 대응 절차마다 되풀이되는 것).
- 그 조사에서 허브가 이미 조회한 기록에서 답과 대상을 찾아 붙인다. 답이 다 있으면 `조회`, 남은 일이 있으면 `사람`, 바꾸는 일이면 `조치`.
- 어느 줄도 버리지 않는다. 규칙에 없는 줄은 그 글 그대로 할 일이 되고, 묶인 줄의 원문은 `asks`에 남는다.

모델을 부르지 않는다. 붙이는 사실은 모두 저장된 기록(`refs`)에서 나오고, 모델의 글에서는 아무 값도 가져오지 않는다.
사실은 `이름: 값`의 짝으로 준다. 사람에게 물어볼 일에는 담당자의 연락처를 붙인다(`people`, `contacts.toml`).
주입 의심 표시가 있는 기록은 사실로도 조치 대상으로도 쓰지 않는다. 조치에는 화면에서 바로 실행할 대상을 붙인다(`acts`, 실행은 `actions.py`).
용량 부족(AI 11)의 `logbackup`·`session`·`clean`은 `rec.space` 기록 중 가장 최근 것으로 판단하고, 조치 대상은 그 기록의 이름만 쓴다.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from ipaddress import IPv4Address
from pathlib import Path

ANSWERED, HUMAN, ACTION = "조회", "사람", "조치"
STEPS = "확인 순서"
MODEL = "(모델 의견) "
MAX_NAMES = 6
REMOTE = "remote"  # 원격 접속 게이트웨이의 로그인 기록이 들어오는 이름. 여기 들어온 계정만 잠글 수 있다
BY_HAND = "이 화면에서는 실행할 수 없습니다. 서버에 접속해서 처리해 주세요."
CALL_FIRST = "메일은 이미 뚫렸을 수 있으니 전화로 먼저 확인해 주세요."
WRONG = {"기간 지남": "기간이 지났습니다.", "기간 아님": "기간이 아직 아닙니다.", "받는 곳 다름": "받는 곳이 다릅니다.", "문서 다름": "문서가 다릅니다.", "보내는 사람 다름": "보내는 사람이 다릅니다."}  # netlab/dlp rules.py
CONTACTS = Path(__file__).with_name("contacts.toml")


@dataclass
class Rec:
    ref: str
    v: dict

    def s(self, k: str) -> str:
        return "" if self.v.get(k) is None else str(self.v[k])

    @property
    def at(self) -> str:
        return self.s("at")

    @property
    def src(self) -> str:
        return _host(self.s("src_name"), self.s("src"))

    @property
    def count(self) -> int:
        v = self.v.get("values")
        try:
            return int((json.loads(v) if isinstance(v, str) else v or {}).get("count") or 1)
        except (ValueError, TypeError, AttributeError):  # 길어서 잘린 값
            return 1


@dataclass
class Ask:
    text: str
    model: bool


@dataclass
class Case:
    alerts: list[dict]
    recs: dict[str, list[Rec]]
    skipped: dict[str, int] = field(default_factory=dict)  # 도구마다 주입 의심으로 뺀 기록 수

    def of(self, tool: str) -> list[Rec]:
        return self.recs.get(tool, [])

    @property
    def assets(self) -> list[str]:
        return _uniq(_name(a.get("asset")) for a in self.alerts)

    def collected(self, host: str, kind: str) -> bool | None:
        """그 서버의 그 기록을 모으나. 수집 현황을 조회하지 않았으면 None."""
        rows = self.of("rec.sources")
        return any(r.s("host") == host and r.s("kind") == kind for r in rows) if rows else None


def _uniq(xs) -> list:
    return list(dict.fromkeys(x for x in xs if x))


def _name(asset) -> str:
    return re.sub(r"\(.*\)$", "", str(asset or "")).strip()


def _host(name: str, ip: str) -> str:
    return f"{name}({ip})" if name and ip and name != ip else name or ip


def _hm(at: str) -> str:
    """`2026-12-15T17:29:31` → `12월 15일 17:29:31`."""
    return f"{int(at[5:7])}월 {int(at[8:10])}일 {at[11:19]}" if len(at) >= 19 else at


def _span(rs: list[Rec]) -> str:
    ts = sorted(r.at for r in rs if r.at)
    if not ts:
        return ""
    return _hm(ts[0]) if ts[0] == ts[-1] else f"{_hm(ts[0])} ~ {ts[-1][11:19] if ts[0][:10] == ts[-1][:10] else _hm(ts[-1])}"


def _names(xs: list[str]) -> str:
    return ", ".join(xs[:MAX_NAMES]) + (f" 외 {len(xs) - MAX_NAMES}" if len(xs) > MAX_NAMES else "")


def _fact(label: str, text: str, rs: list[Rec] | None = None) -> dict:
    return {"label": label, "text": text, "refs": [r.ref for r in (rs or [])][:50]}


def _group(rs: list[Rec], key: Callable[[Rec], tuple]) -> dict[tuple, list[Rec]]:
    out: dict[tuple, list[Rec]] = {}
    for r in sorted(rs, key=lambda r: r.at):
        out.setdefault(key(r), []).append(r)
    return out


def _part(r: Rec, head: str) -> str:
    """반출 기록의 글(`첨부 … · 문서 … · 승인 …`)에서 한 칸."""
    return next((p[len(head):].strip() for p in r.s("text").split(" · ") if p.startswith(head + " ")), "")


# ---------------------------------------------------------------- 기록에서 사실 뽑기. (답이 다 나왔나, 사실들[, 이 경우의 제목])

Result = tuple


def _logged_in(c: Case) -> list[Rec]:
    return [r for r in c.of("rec.logins") if r.s("action") == "성공"]


def _accounts(rs: list[Rec]) -> list[dict]:
    return [_fact("계정", u, g) for (u,), g in _group(rs, lambda r: (r.s("user"),)).items() if u]


def nothing(c: Case, asks: list[Ask]) -> Result:
    return False, []


def lock(c: Case, asks: list[Ask]) -> Result:
    mails = _group(c.of("rec.transfers"), lambda r: (r.s("user"), r.src))
    return False, _accounts(_logged_in(c)) + [x for (u, src), rs in mails.items() if u for x in (_fact("계정", u, rs), _fact("보낸 컴퓨터", src))]


def reset(c: Case, asks: list[Ask]) -> Result:
    return False, _accounts(_logged_in(c))


def block(c: Case, asks: list[Ask]) -> Result:
    out = []
    for (src,), rs in _group(c.of("rec.logins"), lambda r: (r.src,)).items():
        if bad := sum(r.count for r in rs if r.s("action") == "실패"):  # 실패한 적 없는 주소는 막을 대상으로 적지 않는다
            out.append(_fact(src, f"로그인 {bad}번 실패", rs))
    return False, out


def isolate(c: Case, asks: list[Ask]) -> Result:
    hit = [a for a in c.alerts if a.get("source") == "방화벽"] or c.alerts
    return False, [_fact("서버", x) for x in _uniq(str(a.get("asset") or "") for a in hit)]


def _missing(c: Case, kind: str) -> list[Rec]:
    """그 종류의 기록을 모으지 않는 서버의 수집 현황."""
    return [r for h in c.assets if c.collected(h, kind) is False for r in c.of("rec.sources") if r.s("host") == h]


def _by_hand(c: Case, kind: str) -> list[dict]:
    rs = _missing(c, kind)
    return [_fact("서버", h, [r for r in rs if r.s("host") == h]) for h in _uniq(r.s("host") for r in rs)]


def _odd(c: Case) -> list[Rec]:
    """임시 폴더에서 돌고 있는 프로그램."""
    return [r for r in c.of("rec.processes") if r.s("host") in c.assets and re.search(r"(^|\s)/(tmp|var/tmp|dev/shm)/", r.s("text"))][:MAX_NAMES]


def process(c: Case, asks: list[Ask]) -> Result:
    have = {r.s("host") for r in c.of("rec.processes")}
    if not c.assets or not all(h in have for h in c.assets):
        return False, _by_hand(c, "프로세스")
    if any(re.search(r"최근 로그인|예약 작업", a.text) for a in asks):  # 프로그램은 이미 봤고 이 둘은 모으지 않는다
        return False, [_fact("서버", h) for h in c.assets], "최근 로그인과 예약 작업을 서버에서 확인해 주세요."
    rs = [r for r in c.of("rec.processes") if r.s("host") in c.assets]
    return True, [_fact("서버", ", ".join(c.assets)), _fact("프로그램", f"{len(rs)}개", rs)] + [_fact("의심 프로그램", r.s("text"), [r]) for r in _odd(c)]


def _run_info(r: Rec) -> tuple[str, str]:
    """실행한 계정과 시작 시각. 기록의 `at`은 수집한 시각이라 `up_sec`만큼 앞당긴다."""
    try:
        v = json.loads(r.v.get("values") or "{}")
        return v.get("run_as") or "", _hm((datetime.fromisoformat(r.at) - timedelta(seconds=int(v["up_sec"]))).isoformat(timespec="seconds"))
    except (ValueError, TypeError, KeyError):
        return "", ""


def kill(c: Case, asks: list[Ask]) -> Result:
    out = []
    for r in _odd(c):
        who, began = _run_info(r)
        out += [_fact("서버", r.s("host")), _fact("프로그램", r.s("text"), [r])] + [_fact(k, v) for k, v in (("실행 계정", who), ("시작", began)) if v]
    return False, out


def sample(c: Case, asks: list[Ask]) -> Result:
    return False, [x for r in _odd(c) for x in (_fact("서버", r.s("host")), _fact("파일", re.search(r"/(?:tmp|var/tmp|dev/shm)/\S+", r.s("text"))[0], [r]))]


def patch(c: Case, asks: list[Ask]) -> Result:
    return False, [_fact("서버", h) for h in c.assets]


def collect(c: Case, asks: list[Ask]) -> Result:
    out = []
    for h in c.assets:
        if kinds := [k for k in ("프로세스", "변경", "로그") if c.collected(h, k) is False]:
            out += [_fact("서버", h), _fact("빠진 기록", ", ".join(kinds), [r for r in c.of("rec.sources") if r.s("host") == h])]
    return False, out


def _typo(c: Case) -> list[Rec]:
    """승인과 받는 곳만 다른 메일."""
    return [r for r in c.of("rec.transfers") if _part(r, "승인").endswith("받는 곳 다름")]


def address(c: Case, asks: list[Ask]) -> Result:
    bad = _typo(c)
    good = [r for r in c.of("rec.transfers") if r.s("action") == "허용" and r.s("user") in {b.s("user") for b in bad}]
    return False, [_fact(k, _names(_uniq(r.s("dst") for r in rs)), rs) for k, rs in (("틀린 주소", bad), ("맞는 주소", good)) if rs]


def recording(c: Case, asks: list[Ask]) -> Result:
    out = []
    for r in _logged_in(c):
        later = [x for t in ("rec.flows", "rec.transfers") for x in c.of(t) if x.at >= r.at and x.s("src_name") in c.assets]
        out += [_fact("계정", r.s("user") or "기록에 없습니다.", [r]), _fact("볼 구간", _span([r, *later]) + ("" if later else "부터"), later)]
    return False, out


def reach(c: Case, asks: list[Ask]) -> Result:
    out = []
    for (src,), rs in _group([r for r in c.of("rec.flows") if r.s("src_name") in c.assets], lambda r: (r.src,)).items():
        ports = sorted({int(r.v["port"]) for r in rs if str(r.v.get("port") or "").isdigit()})
        out += [_fact("확인할 서버", _names(_uniq(_host(r.s("dst_name"), r.s("dst")) for r in rs)), rs), _fact("접속한 쪽", src)]
        out += [_fact("포트", _names([str(p) for p in ports]))] if ports else []
    return False, out


def leak(c: Case, asks: list[Ask]) -> Result:
    rs = c.of("rec.transfers")
    if not rs:
        return False, []
    return False, [_fact("확인할 컴퓨터", _names(_uniq(r.src for r in rs)), rs)]


def held(c: Case, asks: list[Ask]) -> Result:
    rs = c.of("rec.transfers")
    hold = [r for r in rs if r.s("action") == "보류"]
    if hold:
        return False, [x for r in hold[:MAX_NAMES] for x in (_fact("보낸 사람", r.s("user")), _fact("받는 곳", r.s("dst")), _fact("첨부", _part(r, "첨부") or r.s("text"), [r]))]
    return bool(rs), [_fact("결과", "보류된 메일이 없습니다.", rs)] if rs else []


def log(c: Case, asks: list[Ask]) -> Result:
    out, every = [], bool(c.assets)
    for h in c.assets:
        rs = sorted((r for r in c.of("rec.logs") if r.s("host") == h), key=lambda r: r.at)
        every &= bool(rs)
        if rs:
            bad = [r for r in rs if r.s("level") == "오류"]
            last = bad[-1] if bad else rs[-1]
            out += [_fact("서버", h), _fact("오류", (f"오류가 {len(bad)}건 있습니다." if len(bad) == len(rs) else f"로그 {len(rs)}건 중 {len(bad)}건입니다.") if bad else f"로그 {len(rs)}건 중 오류로 표시된 줄은 없습니다. 내용은 직접 봐 주세요.", bad or rs),
                    _fact("마지막 오류" if bad else "마지막 로그", f"{_hm(last.at)} {last.s('text')[:160]}", [last])]
    if n := c.skipped.get("rec.logs"):
        out.append(_fact("주입 의심", f"로그 {n}건은 믿을 수 없어 뺐습니다. 근거 자료에서 확인해 주세요."))
    return every, out + ([] if every else _by_hand(c, "로그"))


def changes(c: Case, asks: list[Ask]) -> Result:
    out, every = [], bool(c.assets)
    for h in c.assets:
        rs = sorted((r for r in c.of("rec.changes") if r.s("host") == h), key=lambda r: r.at)
        every &= bool(rs)
        out += [_fact(_hm(r.at), f"{h} {r.s('service')} {r.s('action')} {r.s('text')}".rstrip(), [r]) for r in rs[-MAX_NAMES:]]
    return every, out + ([] if every else _by_hand(c, "변경"))


def restart(c: Case, asks: list[Ask]) -> Result:
    return False, [_fact("서비스", x) for x in c.assets if x not in capacity_assets(c)]


CONF_FILE = re.compile(r"[\w-][\w.-]*\.(env|conf|cnf|ini|toml|ya?ml|json)")
CONF_DID = {"추가": "추가", "삭제": "삭제", "수정": "수정"}


def config_changes(c: Case) -> dict[str, list[Rec]]:
    """이상이 나기 전에 설정 파일이 바뀐 서비스 → 그 변경 기록. 응답이 멈춘 서비스 자신과, 보내는 메일의 인증이 깨졌을 때의 DNS만 본다.
    앞뒤만 맞으면 원인이라고 하지는 않는다: 되돌릴지는 사람이 누르고, 되돌린 뒤 정상인지는 조치 서버가 장비에서 확인한다."""
    out: dict[str, list[Rec]] = {}
    for a in c.alerts:
        host = _name(a.get("asset")) if a.get("source") == "서버점검" and not capacity_kind(a) else "dns" if a.get("source") == "메일보안" else ""
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", host):
            continue
        rs = sorted((r for r in c.of("rec.changes") if r.s("host") == host and r.s("action") in CONF_DID and CONF_FILE.fullmatch(r.s("service"))
                     and r.at <= str(a.get("occurred_at") or "9")), key=lambda r: r.at)
        if rs:
            out[host] = [r for r in rs if r.at == rs[-1].at]  # 마지막에 바뀐 것만. 한 번에 바꾼 줄은 시각이 같다(파일의 수정 시각)
    return out


def config_said(rs: list[Rec]) -> str:
    """바뀐 것을 한 문장으로. 한 줄이고 짧으면 그 줄을 그대로 적는다."""
    file, at = rs[-1].s("service"), _hm(rs[0].at)
    if len(rs) == 1 and 0 < len(rs[0].s("text")) <= 60:
        return f"{at}에 {file} 파일의 한 줄이 {CONF_DID[rs[0].s('action')]}됐습니다: {rs[0].s('text')}"
    n = {k: sum(1 for r in rs if r.s("action") == k) for k in CONF_DID}
    return f"{at}에 {file} 파일이 바뀌었습니다({', '.join(f'{v}줄 {k}' for k, v in n.items() if v)})."


def revert(c: Case, asks: list[Ask]) -> Result:
    return False, [_fact(h, config_said(rs), rs) for h, rs in config_changes(c).items()]


# ---------------------------------------------------------------- 용량 부족(AI 11)

CAP_ID = re.compile(r"(sql:[^|:]+:logused|disk:[^|]+)\|")  # 출처 사건 ID `점검ID|단계|시각`의 점검 ID
WAIT_BACKUP, WAIT_TRAN = "LOG_BACKUP", "ACTIVE_TRANSACTION"
LATE_MIN = 60  # 마지막 로그 백업이 이보다 오래돼야 "백업이 끊겼다"고 쓴다(수집기의 점검 기준과 같다)
WAIT_WORDS = {"NOTHING": "비워지지 않을 이유가 기록에 없습니다.", "REPLICATION": "복제가 아직 읽지 않았습니다.", "AVAILABILITY_REPLICA": "다른 복제본이 아직 받지 않았습니다.",
              "DATABASE_MIRRORING": "미러링 상대가 아직 받지 않았습니다.", "ACTIVE_BACKUP_OR_RESTORE": "백업이나 복원이 진행 중입니다.", "CHECKPOINT": "체크포인트를 기다립니다."}
OTHER_WAIT = "다른 이유로 비워지지 않습니다. 서버에서 확인해 주세요."
MAX_TRANS = 3  # DB마다 보이는 끝나지 않은 작업
MAX_TARGET = 64  # op_action.target 칸 길이


def capacity_kind(a: dict) -> str:
    """경보가 DB 로그(`dblog`)나 디스크(`disk`) 용량 경보인가. 출처 사건 ID로 가르고, 없으면 분류와 제목으로 가른다."""
    sid = str(a.get("source_event_id") or "")
    if m := CAP_ID.match(sid):
        return "dblog" if m[1].startswith("sql:") else "disk"
    if sid:  # 다른 점검(로그 백업·연결 등)은 용량 경보가 아니다
        return ""
    cat, title = str(a.get("category") or ""), str(a.get("title") or "")
    return "dblog" if cat == "SQL Server" and "로그 사용률" in title else "disk" if cat == "디스크" else ""


def capacity_assets(c: Case) -> set[str]:
    """용량 경보의 자산 이름(`erp`처럼 업무 시스템과 같은 이름일 수 있다)."""
    return {_name(a.get("asset")) for a in c.alerts if capacity_kind(a)} | {r.s("host") for r in c.of("rec.space") if r.s("host") in c.assets}


def _vals(r: Rec) -> dict:
    v = r.v.get("values")
    try:
        v = json.loads(v) if isinstance(v, str) else v
    except ValueError:  # 길어서 잘린 값
        return {}
    return v if isinstance(v, dict) else {}


def _num(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _space(c: Case, service: str) -> list[Rec]:
    return [r for r in c.of("rec.space") if r.s("service") == service]


def _newest(rs: list[Rec]) -> Rec | None:
    return max(rs, key=lambda r: r.at) if rs else None  # 같은 시각이면 먼저 나온 것(허브가 최근 순으로 준다)


def _db_logs(c: Case) -> dict[str, Rec]:
    """경보가 난 DB마다 가장 최근 `db-log` 기록."""
    return {h: n for h in c.assets if (n := _newest([r for r in _space(c, "db-log") if r.s("host") == h]))}


def _ago(m: float) -> str:
    m = int(m)
    return "방금" if m < 1 else f"{m}분 전" if m < 60 else f"{m // 60}시간 {m % 60}분 전" if m % 60 else f"{m // 60}시간 전"


def _size(mb: float) -> str:
    return f"{mb / 1024:.1f}GB" if mb >= 1024 else f"{mb:.0f}MB"


def _gb(g: float) -> str:
    return f"{g:.1f}GB"


def backup_late(v: dict) -> bool:
    """로그를 비우지 못하는 이유가 로그 백업이고, 마지막 로그 백업이 1시간을 넘었거나 이력이 없다. 방금 백업했는데도 찬 것은 자료가 한꺼번에 들어온 것이다."""
    m = _num(v.get("last_log_min_ago"))
    return v.get("wait") == WAIT_BACKUP and (m is None or m > LATE_MIN)


def logbackup(c: Case, asks: list[Ask]) -> Result:
    out = []
    for h, r in _db_logs(c).items():
        v = _vals(r)
        out.append(_fact("DB", h, [r]))
        if (u := _num(v.get("used_pct"))) is not None:
            out.append(_fact("로그 사용률", f"{u:.0f}%"))
        out.append(_fact("마지막 백업", _ago(m) if (m := _num(v.get("last_log_min_ago"))) is not None else "백업 이력이 없습니다."))
        if w := str(v.get("wait") or ""):
            out.append(_fact("원인", f"마지막 로그 백업이 {_ago(m)}이라 백업이 끊긴 것은 아닙니다. 그사이 자료가 많이 들어와 로그가 찼습니다." if w == WAIT_BACKUP and not backup_late(v) else {WAIT_BACKUP: "로그 백업이 오지 않았습니다.", WAIT_TRAN: "끝나지 않은 작업이 붙잡고 있습니다."}.get(w) or WAIT_WORDS.get(w, OTHER_WAIT)))
    return False, out


def logstate(c: Case, asks: list[Ask]) -> Result:
    """로그 상태를 확인하라는 줄. 기록에 있으면 답이 나온 것이다(백업한 뒤의 사용률은 조치 서버가 다시 읽어 화면에 적는다)."""
    return bool(_db_logs(c)), logbackup(c, asks)[1]


def logbackup_acts(c: Case) -> list[dict]:
    """끝나지 않은 작업이 붙잡고 있을 때도 붙인다. 지금 누를 수 있는지는 화면이 장비의 지금 상태로 정한다(작업이 끝나면 로그를 백업해야 비워진다)."""
    return [_act("로그백업", h) for h in _db_logs(c) if len(h) <= MAX_TARGET]


def logbackup_notes(c: Case) -> list[str]:
    ws = {h: str(_vals(r).get("wait") or "") for h, r in _db_logs(c).items()}
    out = []
    if any(w not in ("", WAIT_BACKUP, WAIT_TRAN) for w in ws.values()):
        out.append("다른 이유일 수 있어 실행한 뒤에도 로그가 비워졌는지 확인해 주세요.")
    return out


def _trans(c: Case) -> dict[str, list[Rec]]:
    """DB마다 가장 최근에 본 끝나지 않은 작업 목록(그때와 2분 안의 것). 로그를 많이 쓴 순서."""
    out = {}
    for h in c.assets:
        rs = [r for r in _space(c, "db-tran") if r.s("host") == h]
        if last := _newest(rs):
            try:
                t0 = datetime.fromisoformat(last.at)
                keep = [r for r in rs if abs((t0 - datetime.fromisoformat(r.at)).total_seconds()) <= 120]
            except ValueError:
                keep = [last]
            out[h] = sorted(keep, key=lambda r: -(_num(_vals(r).get("log_mb")) or 0))[:MAX_TRANS]
    return out


def session(c: Case, asks: list[Ask]) -> Result:
    out = []
    for h, rs in _trans(c).items():
        out.append(_fact("DB", h))
        for r in rs:
            v = _vals(r)
            for label, val in (("세션", v.get("session_id")), ("로그인", v.get("login")), ("프로그램", v.get("program")),
                               ("열린 시간", ("1분 미만" if v["open_min"] < 1 else f"{int(v['open_min'])}분") if _num(v.get("open_min")) is not None else None),
                               ("로그 크기", _size(_num(v.get("log_mb"))) if _num(v.get("log_mb")) is not None else None)):
                if val not in (None, ""):
                    out.append(_fact(label, str(val)[:60], [r] if label == "세션" else []))
    logs = _db_logs(c)
    if not out and logs and all(_vals(r).get("wait") not in (None, "", WAIT_TRAN) for r in logs.values()):  # 붙잡는 작업이 없다: 사람에게 묻지 않는다
        return True, [_fact("확인 결과", "로그를 붙잡고 있는 작업이 없습니다.", list(logs.values()))]
    return False, out


def db_owners(c: Case) -> list[dict]:
    """그 DB를 쓰는 시스템의 담당자. 붙잡는 작업이 없으면 물을 사람도 없다."""
    if session(c, [])[0]:
        return []
    return [{**contact_of("hosts", h), "ask": f"{h}에서 끝나지 않은 작업이 있는지", "refs": []} for h in _uniq([*_db_logs(c), *_trans(c)])]


def _folders(c: Case) -> dict[tuple[str, str], Rec]:
    """경보가 난 디스크의 폴더마다 가장 최근 `folder` 기록."""
    best: dict[tuple[str, str], Rec] = {}
    for r in _space(c, "folder"):
        if r.s("host") in c.assets and (f := str(_vals(r).get("folder") or "")):
            if (k := (r.s("host"), f)) not in best or r.at > best[k].at:
                best[k] = r
    return best


def clean(c: Case, asks: list[Ask]) -> Result:
    out = []
    for (h, f), r in _folders(c).items():
        v = _vals(r)
        old, gb = int(_num(v.get("old_files")) or 0), _num(v.get("old_gb"))
        out += [_fact("디스크", h), _fact("폴더", f, [r])]
        if (g := _num(v.get("gb"))) is not None:
            out.append(_fact("크기", _gb(g)))
        days = f"(보관 {int(_num(v['keep_days']))}일)" if _num(v.get("keep_days")) is not None else ""
        out.append(_fact("보관 기간이 지난 파일", f"{old}개{', ' + _gb(gb) if gb is not None else ''}{days}" if old else "없습니다."))
    return False, out


def folders(c: Case, asks: list[Ask]) -> Result:
    """큰 파일이 어디 있는지 찾으라는 줄. 폴더 기록이 있으면 답이 나온 것이다."""
    out = []
    for (h, f), r in _folders(c).items():
        v = _vals(r)
        out.append(_fact("폴더", f, [r]))
        if (g := _num(v.get("gb"))) is not None:
            out.append(_fact("크기", _gb(g)))
        if (g := _num(v.get("grew_gb"))) is not None and abs(g) >= 0.05:
            out.append(_fact("지난 기록보다", f"{_gb(abs(g))} {'늘었습니다' if g > 0 else '줄었습니다'}."))
    return bool(out), out


def _polite(x: str) -> str:
    """원문을 제목으로 보일 때 화면의 다른 문장과 말투를 맞춘다. `asks`의 원문은 그대로 둔다."""
    return re.sub(r"십시오(?=\.|$)", "세요", re.sub(r"하십시오(?=\.|$)", "해 주세요", x))


def dbfile(c: Case, asks: list[Ask]) -> Result:
    """DB 로그 파일이 커졌는지 보라는 줄. 조회한 DB마다 가장 최근 사용률."""
    best: dict[str, Rec] = {}
    for r in _space(c, "db-log"):
        if r.s("host") not in best or r.at > best[r.s("host")].at:
            best[r.s("host")] = r
    out = [_fact(h, f"로그 {_size(mb)} 중 {u:.0f}% 사용" if (mb := _num(v.get("log_mb"))) is not None else f"로그 {u:.0f}% 사용", [r])
           for h, r in sorted(best.items()) if (u := _num((v := _vals(r)).get("used_pct"))) is not None]
    return bool(out), out


def clean_acts(c: Case) -> list[dict]:
    return [_act("파일정리", f) for (h, f), r in _folders(c).items() if (_num(_vals(r).get("old_files")) or 0) > 0 and len(f) <= MAX_TARGET]


def clean_notes(c: Case) -> list[str]:
    return ["정리하기 전에 백업이 있는지 확인해 주세요."] if clean_acts(c) else []


def _approval(x: str) -> str:
    """반출 승인 칸: 번호, 없음, 또는 하나만 어긋난 `번호 까닭`."""
    no, _, why = x.partition(" ")
    return "승인받지 않았습니다." if x == "없음" else f"{no}, {WRONG[why]}" if why in WRONG else x


def mail(c: Case, asks: list[Ask]) -> Result:
    out = []
    for (src, dst, dname, action), rs in _group(c.of("rec.transfers"), lambda r: (r.src, r.s("dst"), r.s("dst_name"), r.s("action"))).items():
        docs, ok = _uniq(d.strip() for r in rs for d in _part(r, "문서").split(",")), _uniq(_part(r, "승인") for r in rs)
        out += [_fact({"차단": "차단한 메일", "허용": "보낸 메일", "보류": "보류한 메일"}.get(action, action), f"{len(rs)}통, 받는 곳 {dname or dst}", rs)]
        out += [_fact(k, _names(v)) for k, v in (("보낸 컴퓨터", [src]), ("문서", docs), ("반출 승인", [_approval(x) for x in ok])) if v]
    return bool(out), out


# ---------------------------------------------------------------- 물어볼 사람의 연락처


def contact_of(key: str, name: str) -> dict:
    """`key`는 accounts(계정) 또는 hosts(서버). 목록에 없으면 이름 칸이 빈다."""
    rows = tomllib.loads(CONTACTS.read_text(encoding="utf-8")).get("contact", [])
    row = next((r for r in rows if name in r.get(key, [])), {})
    return {"id": name, **{k: row.get(k, "") for k in ("name", "dept", "tel", "email")}}


def callers(c: Case) -> list[dict]:
    """원격 접속에 성공한 계정과 메일을 보낸 계정의 주인, 물어볼 것."""
    ask: dict[str, list[str]] = {}
    refs: dict[str, list[Rec]] = {}
    for (u, host), rs in _group(_logged_in(c), lambda r: (r.s("user"), r.s("host"))).items():
        ask.setdefault(u, []).append(f"{_hm(rs[0].at)[:-3]}에 {'원격 접속' if host == REMOTE else host + '에 로그인'}했는지")
        refs.setdefault(u, []).extend(rs)
    for (u,), rs in _group(c.of("rec.transfers"), lambda r: (r.s("user"),)).items():
        ask.setdefault(u, []).append(f"{_hm(rs[0].at)[:-3]}에 메일 {len(rs)}통을 보냈는지")
        refs.setdefault(u, []).extend(rs)
    return [{**contact_of("accounts", u), "ask": ", ".join(a), "refs": [r.ref for r in refs[u]][:50]} for u, a in ask.items() if u]


def owners(c: Case) -> list[dict]:
    """경보가 난 서버의 담당자."""
    return [{**contact_of("hosts", n), "ask": f"{_hm(str(a.get('occurred_at') or ''))[:-3]}에 {n} 서버에서 점검 도구를 실행했는지", "refs": []}
            for n, a in {_name(a.get("asset")): a for a in reversed(c.alerts)}.items() if n]


def typists(c: Case) -> list[dict]:
    return [{**contact_of("accounts", u), "ask": "", "refs": []} for u in _uniq(r.s("user") for r in _typo(c))]


PEOPLE: dict[str, Callable[[Case], list[dict]]] = {"call": callers, "owner": owners, "address": typists, "session": db_owners}


# ---------------------------------------------------------------- 바로 실행할 조치의 대상


def _ip(x: str) -> str:
    try:
        return str(IPv4Address(x))
    except ValueError:
        return ""


def _act(kind: str, target: str, name: str = "") -> dict:
    return {"kind": kind, "target": target, "name": name if name != target else ""}


def block_acts(c: Case) -> list[dict]:
    bad = {r.s("src") for r in c.of("rec.logins") if r.s("action") == "실패"}
    return [_act("주소차단", ip, n) for ip, n in dict((r.s("src"), r.s("src_name")) for r in c.of("rec.logins") if r.s("src") in bad).items() if _ip(ip)]


def isolate_acts(c: Case) -> list[dict]:
    """경보의 자산에 주소가 적혀 있으면 그것, 아니면 조회한 기록에서 그 이름의 주소."""
    seen = {r.s(k + "_name"): r.s(k) for t in ("rec.flows", "rec.transfers", "rec.logins") for r in c.of(t) for k in ("dst", "src")}
    out = {}
    for a in [a for a in c.alerts if a.get("source") == "방화벽"] or c.alerts:
        asset, name = str(a.get("asset") or ""), _name(a.get("asset"))
        m = re.search(r"\(([\d.]+)\)$", asset)
        if ip := _ip(m[1] if m else seen.get(name, "")):
            out[ip] = name
    return [_act("서버분리", ip, n) for ip, n in out.items()]


KEEP_POWER = "메모리 증거가 사라지므로 전원은 끄지 마십시오."  # 확인 순서 글에서 오는 주의와 같은 말(분리가 기록으로 나올 때도 보인다)


def scan_isolate(c: Case) -> bool:
    """방화벽의 포트 탐색 경보가 묶였고 분리할 서버를 정할 수 있다. 대상은 방화벽 경보의 자산뿐이다(다른 경보로 넓히지 않는다)."""
    return any(a.get("source") == "방화벽" for a in c.alerts) and bool(isolate_acts(c))


def lock_acts(c: Case) -> list[dict]:
    return [_act("계정잠금", u) for u in _uniq(r.s("user") for r in _logged_in(c) if r.s("host") == REMOTE)]


def restart_acts(c: Case) -> list[dict]:
    """응답이 없다는 점검 경보의 서비스. 다시 시작할 수 있는 이름인지는 조치 서버가 정한다."""
    skip = capacity_assets(c)  # 용량 경보의 자산은 `erp`처럼 서비스 이름과 같지만 응답이 멈춘 것이 아니다
    skip = skip | set(config_changes(c))  # 설정이 바뀌어 멈춘 것은 다시 시작해도 살아나지 않는다. 되돌리기가 다시 시작까지 한다
    return [_act("서비스재시작", n) for n in _uniq(_name(a.get("asset")) for a in c.alerts if a.get("source") == "서버점검" and not capacity_kind(a))
            if n not in skip and re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", n)]


def revert_acts(c: Case) -> list[dict]:
    return [_act("설정복구", h) for h in config_changes(c)]


def revert_notes(c: Case) -> list[str]:
    return [config_said(rs) for rs in config_changes(c).values()]


ACTS: dict[str, Callable[[Case], list[dict]]] = {"revert": revert_acts, "block": block_acts, "isolate": isolate_acts, "lock": lock_acts, "restart": restart_acts,
                                                 "logbackup": logbackup_acts, "clean": clean_acts}
NOTES: dict[str, Callable[[Case], list[str]]] = {"logbackup": logbackup_notes, "clean": clean_notes, "revert": revert_notes}  # 기록에서 나오는 주의


@dataclass(frozen=True)
class Topic:
    key: str
    kind: str  # 답이 다 나오지 않았을 때의 갈래
    title: str
    pattern: str
    find: Callable[[Case, list[Ask]], Result]
    answered: str = ""  # 답이 다 나왔을 때의 제목
    cap: str = ""  # 용량 경보뿐일 때 더 보는 글. pattern이 비어 있으면 용량 경보에서만 쓰는 주제다
    skip: str = ""  # 이 글이 든 줄은 이 주제로 보지 않는다(DB 작업을 끝내라는 줄이 계정 잠금으로 들어가지 않게)


TRAN = r"트랜잭션(?! ?로그)|TRANSACTION|끝나지 않은 작업|열려 있는 작업|열린 작업|오래 열린"  # DB의 끝나지 않은 작업을 말하는 줄

RESTART = r"재기동|재시작|다시 시작하"

# 위에서부터 할 차례다. 한 줄이 여러 일을 시키면 해당하는 곳마다 들어간다
TOPICS = (
    Topic("call", HUMAN, "본인에게 전화로 확인해 주세요.", r"전화로", nothing),
    Topic("owner", HUMAN, "서버 담당자에게 점검 작업이었는지 확인해 주세요.", r"담당자가 있는지", nothing),
    Topic("lock", ACTION, "본인이 한 일이 아니면 계정을 잠가 주세요.", r"계정.{0,40}(잠그|비활성|정지)|세션.{0,10}종료", lock, skip=TRAN),
    Topic("reset", HUMAN, "계정을 다시 쓰기 전에 비밀번호와 2단계 인증을 새로 등록해 주세요.", r"비밀번호.{0,20}(재설정|다시 등록)", reset),
    Topic("block", ACTION, "접속한 주소를 방화벽에서 차단해 주세요.", r"방화벽에서 (즉시 )?차단(하|합)", block),
    Topic("isolate", ACTION, "서버를 네트워크에서 분리해 주세요.", r"격리|네트워크에서 분리", isolate),
    Topic("kill", ACTION, "의심 프로그램을 종료해 주세요.", r"프로세스.*강제 종료", kill, skip=TRAN),
    Topic("sample", HUMAN, "의심 파일을 보관해 분석한 뒤 지워 주세요.", r"파일.{0,40}수집하(여|고)", sample),
    Topic("process", HUMAN, "실행 중인 프로그램을 서버에서 확인해 주세요.", r"실행 중인 프로세스|프로세스 상태|프로세스의 생존", process, "실행 중이던 프로그램"),
    Topic("recording", HUMAN, "로그인한 뒤에 무엇을 했는지 화면 녹화로 확인해 주세요.", r"화면 녹화", recording),
    Topic("reach", HUMAN, "아래 서버에 들어간 접속이 있는지 확인해 주세요.", r"탐색 대상", reach),
    Topic("leak", HUMAN, "메일 말고 다른 경로로 나간 자료가 있는지 확인해 주세요.", r"다른 경로로", leak),
    Topic("address", HUMAN, "주소록의 틀린 메일 주소를 고치도록 안내해 주세요.", r"자동 완성|주소록|수신처.{0,60}안내", address),
    Topic("patch", HUMAN, "들어온 경로를 찾아 취약점을 막아 주세요.", r"취약점", patch),
    Topic("collect", HUMAN, "빠진 기록이 수집되도록 설정해 주세요.", r"수집되도록", collect),
    Topic("held", HUMAN, "보류된 메일을 확인하고 풀거나 지워 주세요.", r"보류된 메일", held, "보류된 메일"),
    Topic("logbackup", ACTION, "로그 백업을 실행해 주세요.", r"로그 ?백업을? ?(?:즉시 |바로 |수동으로 )*(실행|수행|시도|진행)(하십시오|하세요|하고|하여|하면|해야|한다|합니다|해 주)|로그 ?백업을 (하|해|받)|트랜잭션 로그 백업", logbackup),
    Topic("session", HUMAN, "끝나지 않은 작업을 확인하고 끝내 주세요.", TRAN, session, "끝나지 않은 작업", cap=r"세션.{0,12}(종료|끝)"),
    Topic("logstate", HUMAN, "로그 사용률을 확인해 주세요.", r"로그 사용률과|로그.{0,20}비워지지 않는 이유|사용률이? .{0,30}(감소|내려|낮아|정상|확보).{0,14}(확인|점검)", logstate, "로그 상태"),
    Topic("clean", ACTION, "보관 기간이 지난 파일을 정리해 주세요.", r"보관 기간이 지난|오래된 (파일|로그|백업).{0,12}(정리|삭제|지우)|파일.{0,10}(정리|삭제)(하|해)", clean,
          cap=r"보관 기(간|한)이? ?(이 )?(지난|경과|넘)|삭제하기 전에|(삭제|정리|이동)하(거나|여|고).{0,24}(공간|용량)"),
    Topic("folders", HUMAN, "큰 파일이 있는 폴더를 서버에서 찾아 주세요.", "", folders, "커진 폴더", cap=r"큰 파일을 찾|대용량 파일을?.{0,10}(점검|확인)|용량 점유|파일 목록|(폴더|디렉터리)별"),
    Topic("dbfile", HUMAN, "DB 로그 파일이 커졌는지 확인해 주세요.", "", dbfile, "DB 로그", cap=r"DB 로그 파일"),
    Topic("revert", ACTION, "설정을 바뀌기 전으로 되돌려 주세요.", r"(설정|변경|레코드|파일).{0,30}(되돌리|되돌려|원복|복원|원래대로)|(되돌리|원복).{0,20}(설정|변경)", revert),
    Topic("restart", ACTION, "서비스를 다시 시작해 주세요.", RESTART, restart),
    Topic("mail", HUMAN, "메일을 보낸 내역을 확인해 주세요.", r"메일의 보낸 컴퓨터|보낸 사람과 받는 곳|승인된 .{0,6}반출|승인 번호", mail, "메일을 보낸 내역"),
    Topic("log", HUMAN, "마지막 오류 로그를 서버에서 확인해 주세요.", r"마지막 오류|오류 로그나", log, "마지막 로그"),
    Topic("changes", HUMAN, "최근 배포와 설정 변경을 서버에서 확인해 주세요.", r"최근 배포|설정 변경을 확인", changes, "최근 배포와 설정 변경"),
)


def asks_of(sections: list) -> list[Ask]:
    """확인 순서 구역의 줄. 번호와 모델 표시를 떼고, 모델 글인지 남긴다."""
    out = []
    for sec in sections:
        if not isinstance(sec, dict) or sec.get("title") != STEPS:
            continue
        for ln in sec.get("lines") or []:
            t = re.sub(r"^\d+\. ", "", str(ln)).strip()
            model = t.startswith(MODEL)
            if model:
                t = re.sub(r"^\d+[.)] ", "", t[len(MODEL):].strip())
            if t:
                out.append(Ask(t, model))
    return out


def case_of(alerts: list[dict], items: list[dict]) -> Case:
    recs: dict[str, dict[str, Rec]] = {}
    skipped: dict[str, set[str]] = {}
    for e in items:
        v, tool = e.get("value"), e.get("tool_cd") or ""
        if not e.get("available") or not isinstance(v, dict):
            continue
        same = json.dumps(v, sort_keys=True, ensure_ascii=False)  # 두 번 조회한 같은 기록은 하나로
        if e.get("suspect"):
            skipped.setdefault(tool, set()).add(same)
        else:
            recs.setdefault(tool, {}).setdefault(same, Rec(str(e.get("ref") or ""), v))
    return Case(alerts, {t: list(x.values()) for t, x in recs.items()}, {t: len(x) for t, x in skipped.items()})


def _cautions(asks: list[Ask]) -> list[str]:
    """대응 절차의 줄은 첫 문장이 할 일이고 뒤 문장은 주의할 점이다."""
    return [s for s in _uniq(s.strip() for a in asks if not a.model for s in re.split(r"(?<=\.)\s+", a.text)[1:]) if not s.startswith("이 에이전트는")]


def build(sections: list, alerts: list[dict], items: list[dict]) -> list[dict]:
    """`[{key, kind, title, people[{id, name, dept, tel, email, ask, refs[]}], facts[{label, text, refs[]}], notes[], acts[{kind, target, name}], asks[{text, model}], model}]`. 바로 실행할 것, 직접 할 일(할 차례대로), 기록으로 답한 것 차례."""
    asks, c = asks_of(sections), case_of(alerts, items)
    cap = bool(c.alerts) and all(capacity_kind(a) for a in c.alerts)  # 용량 경보뿐이면 "세션을 끝내라"는 계정 도용이 아니라 DB 작업이다
    out, used, reverts = [], set(), config_changes(c)
    for t in TOPICS:
        if cap and t.key in ("lock", "kill"):
            continue
        pattern = "|".join(x for x in (t.pattern, t.cap if cap else "") if x)
        if not pattern:
            continue
        mine = [a for a in asks if re.search(pattern, a.text) and not (t.skip and re.search(t.skip, a.text))]
        if t.key == "revert":  # 조사 글이 되돌리라고 적지 않았어도 바뀐 기록이 있으면 바로 실행할 수 있게 보인다
            if not reverts:
                continue
            mine += [a for a in asks if a not in mine and re.search(RESTART, a.text)]
        elif t.key == "restart" and reverts and not restart_acts(c):
            continue
        if t.key == "isolate" and not mine and scan_isolate(c):  # revert처럼 기록으로 정한다: 방화벽의 포트 탐색 경보가 묶였고 분리할 대상이 있으면 글에 그 말이 없어도 보인다
            pass
        elif not mine and t.key != "revert":
            continue
        used |= {a.text for a in mine}
        done, facts, *own = t.find(c, mine)
        people = PEOPLE[t.key](c) if t.key in PEOPLE else []
        acts = ACTS[t.key](c) if t.key in ACTS else []
        title = own[0] if own else t.answered if done else t.title
        if not (facts or people or acts) and len(mine) == 1:  # 붙일 것이 없으면 줄이지 않고 원문을 보인다
            title = mine[0].text
        notes = [CALL_FIRST] if t.key == "call" and people else [] if t.key == "revert" or (mine and title == mine[0].text) else _cautions(mine)
        notes = (NOTES[t.key](c) if t.key in NOTES else []) + notes + ([KEEP_POWER] if t.key == "isolate" and not mine else [])
        out.append({"key": t.key, "kind": ANSWERED if done else t.kind, "title": _polite(title), "people": people, "facts": facts,
                    "notes": notes + ([BY_HAND] if t.kind == ACTION and t.key not in ACTS else []),
                    "acts": acts, "asks": [a.__dict__ for a in mine], "model": bool(mine) and all(a.model for a in mine)})
    for a in asks:
        if a.text not in used:
            used.add(a.text)
            out.append({"key": "x:" + hashlib.sha256(a.text.encode()).hexdigest()[:12], "kind": HUMAN, "title": _polite(a.text), "people": [], "facts": [], "notes": [], "acts": [],
                        "asks": [a.__dict__], "model": a.model})
    return sorted(out, key=lambda x: 0 if x["acts"] else 2 if x["kind"] == ANSWERED else 1)
