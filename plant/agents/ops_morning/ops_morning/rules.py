"""규칙 판정(AI 02 3.2절): 허브 도구 결과 → 항목(상·중·하, 정해진 문장, 근거 참조 ID).

**숫자는 여기서만 만든다.** 건수·시각·대상은 모두 도구 결과에서 규칙이 세고, 모델은 이 결과를 문장으로 묶을 뿐이다.
기준 숫자와 문구는 `rules.toml`에 있다. 식별자(사용자 ID 등)는 허브가 준 가명 토큰(P001)이다. 사람에게 보이는 되돌림은 허브가 한다.
시간 비교는 자료의 시각(시연에서는 날짜를 옮긴 시각) 그대로 하고, 문장에 넣는 시각만 실제 날짜로 바꾼다(`_at`, `clock.to_real`).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from plant_common import clock

HIGH, MID, LOW = "상", "중", "하"
ORDER = {HIGH: 0, MID: 1, LOW: 2}
SYSTEM_LABEL = {"erp": "ERP", "pms": "PMS", "mes": "MES", "gw": "그룹웨어"}


@dataclass
class Finding:
    severity: str
    area: str
    text: str
    system: str | None = None
    refs: list[str] = field(default_factory=list)


def parse_time(v: Any) -> datetime | None:
    if not isinstance(v, str):
        return None
    try:
        t = datetime.fromisoformat(v)
    except ValueError:
        return None
    return t.replace(tzinfo=None) if t.tzinfo else t


def _at(t: datetime | None, raw: Any = "-") -> str:
    """문장에 넣는 시각 `MM-DD HH:MM`(실제 날짜). 읽지 못한 값은 글 안의 날짜만 실제로 바꿔 그대로 쓴다."""
    return clock.to_real(t).strftime("%m-%d %H:%M") if t else clock.real_text(str(raw or "-"))


def _fmt(rules: dict, key: str, **kw: Any) -> str:
    return rules["text"][key].format(**kw)


def _join(vals: list[str], n: int = 4) -> str:
    uniq = list(dict.fromkeys(str(v) for v in vals if v))
    return ", ".join(uniq[:n]) + (f" 외 {len(uniq) - n}" if len(uniq) > n else "") if uniq else "-"


def _refs(items: list[dict]) -> list[str]:
    return [i["ref"] for i in items if isinstance(i.get("ref"), str)]


def _num(v: Any) -> int:
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


def section_counts(summary: dict | None, system: str, section: str) -> dict:
    try:
        c = summary["counts"]["systems"][system]["sections"][section]
        return c if isinstance(c, dict) else {}
    except (KeyError, TypeError):
        return {}


def summary_items(summary: dict | None) -> dict[tuple[str, str, str], list[dict]]:
    out: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    for it in (summary or {}).get("items") or []:
        out[(it.get("system"), it.get("section"), it.get("list") or "items")].append(it)
    return out


# ---------------------------------------------------------------- 네 시스템 운영 요약


def judge_summary(summary: dict | None, rules: dict, now: datetime) -> list[Finding]:
    if not summary:
        return []
    out: list[Finding] = []
    items = summary_items(summary)
    systems = list((summary.get("counts") or {}).get("systems") or {}) or sorted({k[0] for k in items})
    for sys_ in systems:
        label = SYSTEM_LABEL.get(sys_, sys_)
        out += _queue(sys_, label, items, summary, rules, now)
        out += _if_log(sys_, label, items, summary, rules)
        out += _jobs(sys_, label, items, summary, rules)
        out += _zero(sys_, label, summary, rules, now)
        out += _logins(sys_, label, items, summary, rules)
        out += _access(sys_, label, items, summary, rules)
        out += _mail(sys_, label, items, summary, rules)
        out += _keys(sys_, label, items, rules)
    return out


def _queue(sys_, label, items, summary, rules, now) -> list[Finding]:
    rows = items.get((sys_, "if_queue", "items"), [])
    by_state = section_counts(summary, sys_, "if_queue").get("by_state") or {}
    q = rules["queue"]
    out = []
    failed = [r for r in rows if r.get("state") == "실패"]
    n = max(_num(by_state.get("실패")), len(failed))
    if n:
        out.append(Finding(HIGH, "연동", _fmt(rules, "queue_failed", system=label, n=n, if_nos=_join([r.get("if_no") for r in failed])),
                           sys_, _refs(failed)))
    hold = [r for r in rows if r.get("state") == "보류"]
    old, fresh = [], []
    for r in hold:
        t = parse_time(r.get("created_at"))
        (old if t and (now - t).total_seconds() > q["hold_stale_hours"] * 3600 else fresh).append(r)
    if old:
        out.append(Finding(MID, "연동", _fmt(rules, "queue_hold_old", system=label, n=len(old), hours=q["hold_stale_hours"],
                                           if_nos=_join([r.get("if_no") for r in old])), sys_, _refs(old)))
    n_hold = max(_num(by_state.get("보류")), len(hold)) - len(old)
    if n_hold > 0:
        out.append(Finding(LOW, "연동", _fmt(rules, "queue_hold", system=label, n=n_hold), sys_, _refs(fresh)))
    wait = [r for r in rows if r.get("state") == "대기"]  # 시스템이 24시간 넘은 대기만 싣는다
    if wait:
        out.append(Finding(MID, "연동", _fmt(rules, "queue_wait_old", system=label, n=len(wait), hours=q["hold_stale_hours"],
                                           if_nos=_join([r.get("if_no") for r in wait])), sys_, _refs(wait)))
    return out


def _if_log(sys_, label, items, summary, rules) -> list[Finding]:
    c = rules["if_log"]
    out = []
    per: dict[str, list[dict]] = defaultdict(list)
    for r in items.get((sys_, "if_log", "items"), []):
        if r.get("http_status") == 401:
            per[str(r.get("account_id"))].append(r)
    for acct, rows in sorted(per.items()):
        if len(rows) >= c["unauthorized_high"]:
            out.append(Finding(HIGH, "연동", _fmt(rules, "if_401", system=label, account=acct, n=len(rows)), sys_, _refs(rows)))
    n5 = _num((section_counts(summary, sys_, "if_log").get("by_result") or {}).get("5xx"))
    if n5 >= c["server_error_mid"]:
        rows = [r for r in items.get((sys_, "if_log", "items"), []) if isinstance(r.get("http_status"), int) and r["http_status"] >= 500]
        out.append(Finding(MID, "연동", _fmt(rules, "if_5xx", system=label, n=n5), sys_, _refs(rows)))
    return out


def _jobs(sys_, label, items, summary, rules) -> list[Finding]:
    rows = items.get((sys_, "jobs", "items"), [])
    cnt = section_counts(summary, sys_, "jobs")
    out = []
    for result, sev, key, ckey in (("실패", MID, "job_failed", "failed"), ("경고", LOW, "job_warned", "warned")):
        sel = [r for r in rows if r.get("result") == result]
        n = max(_num(cnt.get(ckey)), len(sel))
        if n:
            out.append(Finding(sev, "작업", _fmt(rules, key, system=label, n=n, jobs=_join([r.get("job_code") for r in sel])), sys_, _refs(sel)))
    return out


def _window_mid(summary: dict, sys_: str, rules: dict, now: datetime) -> datetime:
    """조회 창의 가운데 시각. 허브가 준 시스템의 창(`window.since·until`)을 쓰고, 없으면 `now`에서 기본 기간만큼 거슬러 올라간 창이다.
    아침에 도는 점검의 창은 어제 아침부터 오늘 아침까지라 가운데가 어제 저녁이다. 그날이 무슨 요일인지를 이것으로 본다."""
    try:
        w = summary["counts"]["systems"][sys_]["window"]
        since, until = parse_time(w.get("since")), parse_time(w.get("until"))
    except (KeyError, TypeError, AttributeError):
        since = until = None
    if since is None or until is None or until < since:
        until = now
        since = now - timedelta(hours=rules["window"]["default_since_hours"])
    return since + (until - since) / 2


def _zero(sys_, label, summary, rules, now) -> list[Finding]:
    """오류 없는 0건(AI 22): 시스템이 응답했고 칸이 있는데 업무 연동 기록 합계(`if_log.biz_total`, 없으면 `if_log.total`)나 작업 실행 수(`jobs.runs`)가 0이면 중.
    칸이 없거나 숫자가 아니면(응답하지 않았거나 모르는 값) 0건으로 세지 않는다. 토·일은 설정(`zero_weekdays_only`)이 정한다."""
    z = rules.get("zero") or {}
    if not z.get("enabled", False):
        return []
    if z.get("zero_weekdays_only", True) and _window_mid(summary, sys_, rules, now).weekday() >= 5:
        return []
    out = []
    for section, key, text, area in (("if_log", "total", "zero_if_log", "연동"), ("jobs", "runs", "zero_jobs", "작업")):
        c = section_counts(summary, sys_, section)
        v = c.get(key)
        if section == "if_log" and isinstance(c.get("biz_total"), int) and not isinstance(c.get("biz_total"), bool):
            v = c["biz_total"]  # 허브가 부른 IF-AI- 행을 뺀 업무 연동 수(AI 28 1.2절). 없으면 total
        if isinstance(v, int) and not isinstance(v, bool) and v == 0:
            out.append(Finding(MID, area, _fmt(rules, text, system=label), sys_, []))
    return out


def _logins(sys_, label, items, summary, rules) -> list[Finding]:
    c = rules["logins"]
    lo, hi = c["business_hours"]
    cnt = section_counts(summary, sys_, "logins")
    out = []
    for r in items.get((sys_, "logins", "fail_top"), []):
        if _num(r.get("count")) >= c["fail_per_account_mid"]:
            out.append(Finding(MID, "로그인", _fmt(rules, "login_fail", system=label, user=r.get("user_id"), n=r["count"]), sys_, _refs([r])))
    for r in items.get((sys_, "logins", "items"), []):
        t = parse_time(r.get("at"))
        at = _at(t, r.get("at"))
        if r.get("kind") == "2단계인증실패":
            out.append(Finding(MID, "로그인", _fmt(rules, "login_mfa_fail", system=label, user=r.get("user_id"), at=at), sys_, _refs([r])))
        elif r.get("kind") == "관리자로그인":
            if cnt.get("mfa_supported") is False or r.get("mfa") is False and sys_ == "mes":
                out.append(Finding(MID, "로그인", _fmt(rules, "login_mes_admin", system=label, user=r.get("user_id"), at=at), sys_, _refs([r])))
            elif t is not None and not (lo <= t.hour < hi):
                out.append(Finding(MID, "로그인", _fmt(rules, "login_admin_off", system=label, user=r.get("user_id"), at=at,
                                                      start=lo, end=hi), sys_, _refs([r])))
    locked = items.get((sys_, "logins", "locked"), [])
    n = max(_num(cnt.get("locked_accounts")), len(locked))
    if n:
        out.append(Finding(LOW, "로그인", _fmt(rules, "login_locked", system=label, n=n), sys_, _refs(locked)))
    return out


def _access(sys_, label, items, summary, rules) -> list[Finding]:
    cnt = section_counts(summary, sys_, "access")
    if cnt.get("not_recorded"):
        return []
    rows = items.get((sys_, "access", "items"), [])
    out = []
    n = _num(cnt.get("grade4_downloaded"))
    if n:
        out.append(Finding(HIGH, "열람", _fmt(rules, "access_g4_down", system=label, n=n), sys_, []))
    n = _num(cnt.get("grade4_denied"))
    if n:
        out.append(Finding(MID, "열람", _fmt(rules, "access_g4_denied", system=label, n=n), sys_, []))
    per: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if r.get("user_id"):
            per[str(r["user_id"])].append(r)
    flagged: set[str] = set()
    for user, rs in sorted(per.items()):
        if len(rs) >= rules["access"]["denied_per_user_mid"]:
            flagged.add(user)
            out.append(Finding(MID, "열람", _fmt(rules, "access_user_denied", system=label, user=user, n=len(rs)), sys_, _refs(rs)))
    denied = _num(cnt.get("denied"))
    if denied:
        rest = [r for r in rows if str(r.get("user_id")) not in flagged]
        out.append(Finding(LOW, "열람", _fmt(rules, "access_denied", system=label, n=denied), sys_, _refs(rest)))
    return out


def _mail(sys_, label, items, summary, rules) -> list[Finding]:
    cnt = section_counts(summary, sys_, "mail")
    if cnt.get("not_recorded"):
        return []
    out = []
    failed = items.get((sys_, "mail", "items"), [])
    n = _num(cnt.get("failed"))
    if n:
        out.append(Finding(MID, "메일", _fmt(rules, "mail_failed", system=label, n=n), sys_, _refs(failed)))
    n = _num(cnt.get("recorded_only") or cnt.get("log_only"))
    if n:
        out.append(Finding(LOW, "메일", _fmt(rules, "mail_log_only", system=label, n=n), sys_, []))
    return out


def _keys(sys_, label, items, rules) -> list[Finding]:
    k = rules["keys"]
    out = []
    for r in items.get((sys_, "keys", "items"), []):
        d = r.get("days_left")
        if not isinstance(d, int):
            continue
        sev = HIGH if d <= k["high_days"] else MID if d <= k["mid_days"] else LOW if d <= k["low_days"] else None
        if sev:
            out.append(Finding(sev, "연동 키", _fmt(rules, "key_expiring", system=label, account=r.get("account_id"), days=d), sys_, _refs([r])))
    return out


# ---------------------------------------------------------------- 운영 경보(서버·메일 중계·보안 제품)


def judge_alerts(alerts: dict | None, rules: dict) -> list[Finding]:
    out = []
    for r in (alerts or {}).get("items") or []:
        sev = r.get("severity")
        if sev not in ORDER:
            continue  # 정보(복구·요약)는 판정하지 않는다
        source = str(r.get("source") or "")
        area = "서버" if source == "서버점검" else "메일" if source == "메일중계" else "보안 경보"
        sample = " (견본)" if r.get("sample") else ""
        if r.get("suspect"):
            text = _fmt(rules, "alert_suspect", source=source, category=r.get("category") or "-", sample=sample)
        else:
            who = _fmt(rules, "alert_who", user=r["user"]) if r.get("user") else ""
            text = _fmt(rules, "alert", source=source, title=clock.real_text(str(r.get("title") or r.get("category") or "-")), who=who,
                        sample=sample)
        out.append(Finding(sev, area, text, None, _refs([r])))
    return out


# ---------------------------------------------------------------- 백업


def judge_backups(backups: dict | None, rules: dict, now: datetime) -> list[Finding]:
    if backups is None:
        return []
    b = rules["backup"]
    rows = backups.get("items") or []
    out = []
    full_ok: set[str] = set()
    # 로그 백업은 30분마다라 같은 대상의 실패·경고가 여러 번 나올 수 있다. (대상, 종류, 결과)가 같으면 한 항목으로 묶는다.
    # 복구 시험은 한 건 한 건이 의미 있어 묶지 않는다.
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        kind, result, target = r.get("kind"), r.get("result"), r.get("target")
        if result == "실패" and kind == "복구시험":
            out.append(Finding(HIGH, "백업", _fmt(rules, "restore_failed", target=target, kind=kind, result=result), None, _refs([r])))
        elif result in ("실패", "경고"):
            groups.setdefault((target, kind, result), []).append(r)
        t = parse_time(r.get("ended_at"))
        if kind == "전체" and result == "성공" and t and (now - t).total_seconds() <= b["full_within_hours"] * 3600:
            full_ok.add(str(target))
    for (target, kind, result), grp in groups.items():
        grp.sort(key=lambda r: str(r.get("ended_at") or ""), reverse=True)  # 최근 것이 앞
        refs = _refs(grp)[: b["refs_per_group"]]
        if len(grp) == 1:
            text = _fmt(rules, "backup_failed", target=target, kind=kind, result=result)
        else:
            t = parse_time(grp[0].get("ended_at"))
            text = _fmt(rules, "backup_failed_many", target=target, kind=kind, result=result, n=len(grp),
                        at=_at(t))
        out.append(Finding(HIGH if result == "실패" else MID, "백업", text, None, refs))
    for target in b["targets"]:
        if target not in full_ok:
            out.append(Finding(HIGH, "백업", _fmt(rules, "backup_no_full", target=target, hours=b["full_within_hours"]), None, []))
    tests = [r for r in rows if r.get("kind") == "복구시험"]
    tests.sort(key=lambda r: str(r.get("ended_at") or ""))
    if not tests:
        out.append(Finding(MID, "백업", _fmt(rules, "restore_none"), None, []))
    else:
        last = tests[-1]
        t = parse_time(last.get("ended_at"))
        if last.get("result") != "실패" and t and (now - t).days > b["restore_test_max_days"]:
            out.append(Finding(MID, "백업", _fmt(rules, "restore_old", days=(now - t).days, at=_at(t)), None, _refs([last])))
    return out


# ---------------------------------------------------------------- 허브 자신


def run_suspects(data: dict[str, dict | None]) -> list[dict]:
    """이 실행에서 받은 도구 결과 중 주입 의심 표시(`suspect`)가 붙은 항목(참조 ID로 겹침 없이).

    허브 `hub.status`의 24시간 집계는 에이전트가 그것을 먼저 부르므로 이 실행의 의심 항목을 아직 세지 못한다(실연동 점검 4.9, S5).
    """
    seen: dict[str, dict] = {}
    for key in ("summary", "backups", "alerts"):
        for it in (data.get(key) or {}).get("items") or []:
            if isinstance(it, dict) and it.get("suspect"):
                seen.setdefault(str(it.get("ref") or id(it)), it)
    return list(seen.values())


def judge_hub(hub: dict | None, rules: dict, suspects: list[dict] | None = None) -> list[Finding]:
    """허브 자신. `suspects`는 이 실행의 도구 결과에서 찾은 주입 의심 항목(`run_suspects`)."""
    items = (hub or {}).get("items") or []
    suspects = suspects or []
    if not items:
        if suspects:  # hub.status를 못 받아도 이 실행에서 본 의심은 적는다
            return [Finding(MID, "허브", _fmt(rules, "hub_suspect", n=len(suspects)), None, _refs(suspects))]
        return []
    h = items[0]
    ref = _refs([h])
    out = []
    v = h.get("last_verify")
    if isinstance(v, dict) and v.get("result") not in (None, "성공", "통과"):
        out.append(Finding(HIGH, "허브", _fmt(rules, "hub_verify_failed", at=clock.real_text(str(v.get("at") or "-"))), None, ref))
    if h.get("anchor_uncollected_over_1h"):
        out.append(Finding(HIGH, "허브", _fmt(rules, "hub_anchor"), None, ref))
    fails = h.get("job_failures") or []
    if _num(h.get("job_failure_count")) or fails:
        out.append(Finding(HIGH, "허브", _fmt(rules, "hub_job_failed", n=max(_num(h.get("job_failure_count")), len(fails)),
                                              jobs=_join([f.get("job") for f in fails if isinstance(f, dict)])), None, ref))
    g = h.get("gateway_24h") or {}
    # 이 실행에서 본 것과 허브 24시간 집계(앞선 실행·다른 에이전트)는 같은 경보를 가리킬 수 있어 더하지 않고 큰 쪽을 쓴다
    n_susp = max(len(suspects), _num(g.get("suspect")), _num(g.get("llm_suspect")))
    if n_susp:
        out.append(Finding(MID, "허브", _fmt(rules, "hub_suspect", n=n_susp), None, _refs(suspects) + ref))
    if _num(g.get("leak_suspect")):
        out.append(Finding(MID, "허브", _fmt(rules, "hub_leak", n=_num(g["leak_suspect"])), None, ref))
    if _num(g.get("quota_exhausted")):
        out.append(Finding(MID, "허브", _fmt(rules, "hub_quota", n=_num(g["quota_exhausted"])), None, ref))
    if h.get("llm_breaker") not in (None, "닫힘"):
        out.append(Finding(MID, "허브", _fmt(rules, "hub_breaker", state=h["llm_breaker"]), None, ref))
    if h.get("llm_enabled") is False:
        out.append(Finding(MID, "허브", _fmt(rules, "hub_switch"), None, ref))
    if h.get("suspended_agents"):
        out.append(Finding(MID, "허브", _fmt(rules, "hub_suspended", names=_join(h["suspended_agents"])), None, ref))
    if _num(g.get("excluded")):
        out.append(Finding(LOW, "허브", _fmt(rules, "hub_excluded", n=_num(g["excluded"])), None, ref))
    return out


def evaluate(data: dict[str, dict | None], rules: dict, now: datetime) -> list[Finding]:
    """도구 결과 → 항목 전체. 상·중·하 순, 같은 심각도는 영역 순으로 정렬한다."""
    found = (judge_summary(data.get("summary"), rules, now) + judge_alerts(data.get("alerts"), rules)
             + judge_backups(data.get("backups"), rules, now) + judge_hub(data.get("hub"), rules, run_suspects(data)))
    return sorted(found, key=lambda f: (ORDER[f.severity], f.area))
