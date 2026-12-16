"""원인 판정(AI 02 9.4절): `playbooks.toml`의 신호를 허브가 준 자료로 확인한다. 같은 자료면 늘 같은 판정이 나온다.
신호의 `check` 패턴에 든 `{asset}`은 이 경보의 대상 이름으로 바뀐다(같은 DB의 점검만 보게 하려고, AI 11).

신호의 결과는 셋이다: 맞음(True)·아님(False)·모름(None). 모름은 점수에 넣지 않고 "추가 확인 필요"으로 돌려준다.
경보보다 앞서 점검한 "정상"은 경보 뒤에도 정상이라는 근거가 아니므로 모름으로 본다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from fnmatch import fnmatchcase
from typing import Any

RANK = {"정상": 0, "정보": 0, "하": 1, "중": 2, "상": 3}
HIGH, SOME, LOW = "높음", "있음", "낮음"


def parse_time(v: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(v) if isinstance(v, str) else None
    except ValueError:
        return None


def num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def check_of(alert: dict) -> str:
    """출처 사건 ID(`점검ID|단계|시각`)에서 점검 ID. 수집기가 보낸 것이 아니면 빈 글."""
    parts = str(alert.get("source_event_id") or "").split("|")
    return parts[0] if len(parts) == 3 else ""


def recovered(alert: dict) -> bool:
    return alert.get("severity") == "정보"


@dataclass
class Case:
    """한 조사 건의 자료. `alerts`는 견본과 하루 요약을 뺀 것이다."""

    triggers: list[dict]
    alerts: list[dict]
    checks: dict[str, dict]  # 점검 ID → ops.history 한 줄
    logins: list[dict]  # 업무 시스템의 로그인 실패·잠김·관리자 로그인
    start: datetime
    now: datetime
    lag: timedelta
    history_ok: bool = True


@dataclass
class Signal:
    hit: bool | None
    checks: set[str] = field(default_factory=set)
    refs: list[str] = field(default_factory=list)
    why_unknown: str = ""


@dataclass
class Cause:
    name: str
    score: int
    likelihood: str
    pros: list[str]
    cons: list[str]
    checks: set[str]
    refs: list[str]
    dig: bool = False  # 어디인지는 알지만 왜인지는 모르는 원인(playbooks.toml). 단계별 조사의 대상이다


@dataclass
class Finding:
    """경보 하나(playbook 하나)의 판정."""

    playbook: dict | None
    trigger: dict
    causes: list[Cause]
    unknowns: list[str]


def _segments(c: Case, cid: str) -> list[tuple[datetime, str, str | None]]:
    """점검 하나의 (그때부터, 단계, 근거 ref). 점검 이력과 경보를 합쳐 시간 순으로."""
    out: list[tuple[datetime, str, str | None]] = []
    if row := c.checks.get(cid):
        out.append((c.start, row.get("level_first") or "정상", row.get("ref")))
        out += [(t, x.get("to") or "정상", row.get("ref")) for x in row.get("changes") or [] if (t := parse_time(x.get("at")))]
    out += [(t, "정상" if recovered(a) else a["severity"], a.get("ref"))
            for a in c.alerts if check_of(a) == cid and (t := parse_time(a.get("occurred_at")))]
    return sorted(out, key=lambda x: x[0])


def _known(c: Case, pattern: str) -> set[str]:
    ids = set(c.checks) | {check_of(a) for a in c.alerts}
    return {i for i in ids if i and fnmatchcase(i, pattern)}


def _bad_ids(c: Case, t0: datetime, pattern: str, level: str, before_min: int) -> dict[str, list[str]]:
    """경보 `before_min`분 전부터 지금까지 한 번이라도 그 단계 이상이었던 점검 → 근거 ref."""
    since = t0 - timedelta(minutes=before_min)
    out: dict[str, list[str]] = {}
    for cid in _known(c, pattern):
        seg = _segments(c, cid)
        for i, (_, lv, ref) in enumerate(seg):
            end = seg[i + 1][0] if i + 1 < len(seg) else c.now
            if RANK.get(lv, 0) >= RANK[level] and end >= since:
                out.setdefault(cid, []).extend([ref] if ref else [])
    return out


def _unchecked(c: Case, t0: datetime, ids: set[str]) -> str:
    """이 점검들을 "정상이었다"고 할 수 없는 까닭. 모두 경보 무렵이나 그 뒤에 점검했으면 빈 글."""
    if not c.history_ok:
        return "점검 이력을 조회하지 못했습니다."
    if not ids:
        return "점검 기록이 없습니다."
    for cid in sorted(ids):
        last = parse_time((c.checks.get(cid) or {}).get("last_at"))
        if last is None:
            return "점검 기록이 없습니다."
        if last < t0 - c.lag:
            return f"마지막 점검({last:%H:%M})이 경보보다 이릅니다."
    return ""


def _op(v: float, op: str, limit: float) -> bool:
    return v >= limit if op == ">=" else v < limit


def check_pattern(sig: dict, trigger: dict) -> str:
    """`{asset}`을 이 경보의 대상 이름으로 바꾼 점검 ID 패턴. 이름 속의 `*?[`는 글자 그대로 본다."""
    asset = "".join(f"[{ch}]" if ch in "*?[" else ch for ch in str(trigger.get("asset") or ""))
    return str(sig.get("check", "")).replace("{asset}", asset)


def check_signal(sig: dict, c: Case, trigger: dict) -> Signal:
    kind, t0, own = sig["test"], parse_time(trigger.get("occurred_at")) or c.now, check_of(trigger)
    pat = check_pattern(sig, trigger)
    if kind == "bad":
        bad = _bad_ids(c, t0, pat, sig.get("level", "중"), sig.get("before_min", 60))
        if len(bad) >= sig.get("min", 1):
            return Signal(True, set(bad), [r for refs in bad.values() for r in refs])
        why = _unchecked(c, t0, _known(c, pat))
        return Signal(None, why_unknown=why) if why else Signal(False)
    if kind in ("ok", "ok_others"):
        ids = _known(c, pat) - ({own} if kind == "ok_others" else set())
        if _bad_ids(c, t0, pat, "중", 60).keys() & ids:
            return Signal(False)
        if why := _unchecked(c, t0, ids):
            return Signal(None, why_unknown=why)
        return Signal(True, set(), [r for i in sorted(ids) if (r := c.checks[i].get("ref"))])
    if kind == "metric":
        m = trigger.get("metrics") or {}
        v, total = num(m.get(sig["key"])), num(m.get(sig["of"])) if sig.get("of") else 1.0
        if v is None or not total:
            return Signal(None)
        return Signal(_op(v / total, sig["op"], sig["value"]))
    if kind == "asset":
        name = str(trigger.get("asset") or "").lower()
        return Signal(any(name.startswith(x) for x in sig["any"]))
    if kind == "change":
        row = c.checks.get(own) or {}
        v = (row.get("values") or {}).get(sig["key"]) or {}
        a, b = num(v.get("first")), num(v.get("last"))
        if a is None or b is None:
            return Signal(None, why_unknown="점검 기록이 없습니다.")
        if row.get("samples") == 1:  # 처음과 마지막이 같은 점검이다. 변하지 않은 것이 아니라 알 수 없다
            return Signal(None, why_unknown="점검 기록이 한 번뿐이라 변화를 알 수 없습니다.")
        return Signal(_op(abs(b - a), sig["op"], sig["value"]), refs=[row["ref"]] if row.get("ref") else [])
    if kind == "login":
        user = trigger.get("user")
        rows = [x for x in c.logins if user and x.get("user_id") == user]
        # 성공한 일반 로그인은 이 자료에 없다. 나오지 않았다고 "로그인하지 않았다"는 뜻은 아니다
        return Signal(True, refs=[x["ref"] for x in rows if x.get("ref")]) if rows else Signal(None)
    if kind == "bad_user":
        # `bad`와 같지만 이 경보와 **같은 계정**의 경보만 본다(가명 토큰이 같으면 같은 계정). 같은 때 다른 사람에게 일어난 일을 근거로 삼지 않는다
        user = trigger.get("user")
        if not user:
            return Signal(None, why_unknown="이 경보에 계정이 없습니다.")
        since = t0 - timedelta(minutes=sig.get("before_min", 60))
        hits = [a for a in c.alerts if fnmatchcase(check_of(a), pat) and not recovered(a) and a.get("user") == user
                and RANK.get(a.get("severity"), 0) >= RANK[sig.get("level", "중")] and (t := parse_time(a.get("occurred_at"))) and t >= since]
        if hits:
            return Signal(True, {check_of(a) for a in hits}, [a["ref"] for a in hits if a.get("ref")])
        why = _unchecked(c, t0, _known(c, pat))
        return Signal(None, why_unknown=why) if why else Signal(False)
    raise ValueError(f"모르는 신호: {kind}")


def judge(c: Case, trigger: dict, pb: dict, score: dict) -> Finding:
    causes: list[Cause] = []
    unknowns: list[str] = []
    for spec in pb.get("cause") or []:
        total = spec["base"]
        pros: list[str] = []
        cons: list[str] = []
        checks: set[str] = set()
        refs: list[str] = []
        for side, sign, texts in (("for", 1, pros), ("against", -1, cons)):
            for sig in spec.get(side) or []:
                r = check_signal(sig, c, trigger)
                if r.hit:
                    total += sign * sig["weight"]
                    texts.append(sig["text"])
                    checks |= r.checks
                    refs += r.refs
                elif r.hit is None and sig.get("unknown"):
                    unknowns.append(f"{sig['unknown']}: {r.why_unknown or '자료가 없습니다.'}")
        likelihood = HIGH if total >= score["high"] else SOME if total >= score["some"] else LOW
        causes.append(Cause(spec["name"], total, likelihood, pros, cons, checks, list(dict.fromkeys(refs)), bool(spec.get("dig"))))
    causes.sort(key=lambda x: -x.score)  # 같은 점수는 적힌 순서 그대로
    return Finding(pb, trigger, causes, list(dict.fromkeys(unknowns)))


def find_playbook(alert: dict, playbooks: list[dict]) -> tuple[int, dict | None]:
    cid = check_of(alert)
    for i, pb in enumerate(playbooks):
        if cid and any(fnmatchcase(cid, m) for m in pb["match"]):
            return i, pb
    return len(playbooks), None


def evaluate(c: Case, rules: dict) -> list[Finding]:
    """경보마다 판정한다. 앞 경보의 가장 가능성 높은 원인이 이미 설명하는 경보와, 같은 표의 둘째 경보는 따로 내지 않는다."""
    books = rules.get("playbook") or []
    ranked = sorted(c.triggers, key=lambda a: (find_playbook(a, books)[0], str(a.get("occurred_at")), a.get("alert_seq") or 0))
    out: list[Finding] = []
    explained: set[str] = set()
    used: set[str] = set()
    for a in ranked:
        pb = find_playbook(a, books)[1]
        if pb is None:
            out.append(Finding(None, a, [], []))
            continue
        if pb["key"] in used or check_of(a) in explained:
            continue
        used.add(pb["key"])
        f = judge(c, a, pb, rules["score"])
        out.append(f)
        if f.causes and f.causes[0].likelihood != LOW:
            explained |= f.causes[0].checks
    return out
