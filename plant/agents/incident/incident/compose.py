"""조사 기록 조립(AI 02 9절): 머리 → 원인 후보 → 시간 순서 → 확인 순서 → 확인하지 못한 것 → 모델 요약.

구역 모양은 허브 `bf/services.py`가 읽는 것과 같다: `{title, lines[], table?{columns[], rows[][]}, model?}`.
원인·가능성·근거는 규칙이 만들고 모델은 그것을 두세 문장으로 옮긴다. 모델을 쓰지 못해도 기록은 완성된다.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from .hubclient import HubClient, HubError
from .judge import LOW, Case, Finding, check_of, parse_time, recovered

SLOW_SOURCES = ("방화벽", "메일보안", "VPN", "메일중계")  # 15분마다 읽는 기록
WHY_NO_MODEL = {"llm_disabled": "차단 스위치가 꺼져 있음", "quota_exceeded": "한도 소진", "llm_unavailable": "모델 공급자를 쓸 수 없음",
                "leak_suspect": "허브가 글을 거름", "scope_local_only": "사내 전용 실행인데 사내 모델을 쓸 수 없음"}


def alert_text(a: dict) -> str:
    """경보 한 줄. 주입 의심 글은 옮기지 않는다(원문은 허브 화면에서만 본다)."""
    if a.get("suspect"):
        return f"주입 의심 문구가 든 경보({a.get('category') or '-'}). 원문은 허브 화면에서만 봅니다"
    if a.get("withheld"):
        return f"{a.get('category') or '-'}(대외비 경보)"
    return str(a.get("title") or a.get("category") or "-")


def subject(f: Finding) -> str:
    if f.playbook is None:
        return alert_text(f.trigger)
    asset = "" if f.trigger.get("withheld") or f.trigger.get("suspect") else str(f.trigger.get("asset") or "")
    return f"{asset}: {f.playbook['title']}" if asset else f.playbook["title"]


def _hm(t: datetime | None, day: datetime) -> str:
    return "-" if t is None else f"{t:%H:%M}" if t.date() == day.date() else f"{t:%m-%d %H:%M}"


def state_now(c: Case, a: dict) -> str:
    """그 경보가 지금도 이어지나."""
    cid, t0 = check_of(a), parse_time(a.get("occurred_at"))
    back = [t for x in c.alerts if cid and check_of(x) == cid and recovered(x) and (t := parse_time(x.get("occurred_at"))) and t0 and t >= t0]
    if back:
        return f"복구됨({_hm(min(back), c.now)})"
    row = c.checks.get(cid)
    last = parse_time((row or {}).get("last_at"))
    if row is None or last is None:
        return "지금 상태를 모름(점검 이력 없음)"
    if row.get("level_last") == "정상":
        return "복구됨" if t0 and last > t0 else f"지금 상태를 모름(마지막 점검 {_hm(last, c.now)})"
    return f"이어지는 중(마지막 점검 {_hm(last, c.now)})"


def header(c: Case, findings: list[Finding]) -> dict:
    top = findings[0]
    t0 = parse_time(top.trigger.get("occurred_at"))
    best = top.causes[0] if top.causes and top.causes[0].likelihood != LOW else None
    lines = [f"경보 {len(c.triggers)}건 · 알아챈 때 {_hm(t0, c.now)} · {state_now(c, top.trigger)}",
             f"가장 가능성 높은 원인: {best.name} (가능성 {best.likelihood})" if best
             else "뚜렷한 원인 후보가 없습니다. 아래 시간 순서를 보고 사람이 판단해야 합니다."]
    if others := [subject(f) for f in findings[1:]]:
        lines.append("따로 본 경보: " + " / ".join(others))
    return {"title": subject(top), "lines": lines}


def cause_section(f: Finding, many: bool) -> dict:
    title = f"원인 후보: {subject(f)}" if many else "원인 후보"
    if not f.causes:
        return {"title": title, "lines": ["이 종류의 경보는 원인 후보가 정해져 있지 않습니다."]}
    lines = []
    bare = [x for x in f.causes if not x.pros and not x.cons and x.likelihood == LOW]
    for i, x in enumerate((x for x in f.causes if x not in bare), start=1):
        lines.append(f"{i}. {x.name} (가능성 {x.likelihood})")
        lines += [f"· 맞음: {t}" for t in x.pros] + [f"· 반대: {t}" for t in x.cons]
        if not x.pros and not x.cons:
            lines.append("· 따로 확인한 근거 없음(이 경보에 흔한 원인이라 남겨 둠)")
    if bare:
        lines.append(f"맞는 근거가 없는 후보: {', '.join(x.name for x in bare)}")
    return {"title": title, "lines": lines}


def timeline(c: Case, limit: int) -> dict:
    mine = {a.get("alert_seq") for a in c.triggers}
    t0 = min((t for a in c.triggers if (t := parse_time(a.get("occurred_at")))), default=c.now)
    rows = [(t, a) for a in c.alerts if (t := parse_time(a.get("occurred_at")))]
    near = sorted(rows, key=lambda x: (x[1].get("alert_seq") not in mine, abs((x[0] - t0).total_seconds())))[:limit]
    near.sort(key=lambda x: (x[0], x[1].get("alert_seq") or 0))
    sec = {"title": "시간 순서", "lines": ["시각은 수집기가 알아챈 때입니다. 실제 일은 그보다 앞섭니다(방화벽·메일·원격 접속은 최대 15분)."],
           "table": {"columns": ["시각", "출처", "심각도", "내용"],
                     "rows": [[_hm(t, c.now), a.get("source"), str(a.get("severity")) + (" (조사한 경보)" if a.get("alert_seq") in mine else ""),
                               alert_text(a)] for t, a in near]}}
    if len(rows) > limit:
        sec["lines"].append(f"가까운 {limit}건만 적었습니다(전체 {len(rows)}건).")
    return sec


def same_cycle(c: Case, f: Finding) -> str | None:
    """같은 수집 주기에 함께 알아챈 근거는 앞뒤를 모른다."""
    t0 = parse_time(f.trigger.get("occurred_at"))
    if t0 is None or f.trigger.get("source") not in SLOW_SOURCES or not f.causes:
        return None
    ids = f.causes[0].checks - {check_of(f.trigger)}
    names = sorted({str(a.get("category")) for a in c.alerts if check_of(a) in ids and a.get("source") in SLOW_SOURCES and not recovered(a)
                    and (t := parse_time(a.get("occurred_at"))) and abs(t - t0) < timedelta(minutes=15)})
    return f"'{f.trigger.get('category')}' 경보와 '{'·'.join(names)}' 경보는 같은 수집 주기에 알아채서 어느 것이 먼저인지 모릅니다." if names else None


def unknown_section(c: Case, findings: list[Finding], errors: list[str]) -> dict:
    out = [f"조회하지 못함: {e}" for e in errors]
    for f in findings:
        out += f.unknowns + list((f.playbook or {}).get("unknowns") or [])
        if x := same_cycle(c, f):
            out.append(x)
    stale = sorted(cid for cid, r in c.checks.items() if r.get("stale"))
    if stale:
        out.append(f"수집이 끊긴 점검 {len(stale)}개: {', '.join(stale[:8])}{' 등' if len(stale) > 8 else ''}")
    return {"title": "확인하지 못한 것", "lines": [f"- {x}" for x in dict.fromkeys(out)] or ["- 없음"]}


def step_section(findings: list[Finding]) -> dict:
    steps = [x for f in findings for x in (f.playbook or {}).get("steps") or []] or ["경보 원문을 보고 담당 시스템의 기록을 확인한다."]
    return {"title": "확인 순서", "lines": [f"{i}. {x}" for i, x in enumerate(dict.fromkeys(steps), start=1)]}


def model_section(client: HubClient, run_id: str, findings: list[Finding], unknowns: dict, refs: list[str]) -> tuple[dict, str | None]:
    f = findings[0]
    if not refs or not f.causes:
        return _no_model("원인 후보나 근거 자료가 없음"), None
    say = [f"경보: {subject(f)}"]
    say += [f"원인 후보 {i}: {x.name}, 가능성 {x.likelihood}. 맞는 근거: {'; '.join(x.pros) or '없음'}. 반대 근거: {'; '.join(x.cons) or '없음'}"
            for i, x in enumerate(f.causes, start=1)]
    say.append(f"먼저 할 일: {f.playbook['steps'][0]}")
    say.append("확인하지 못한 것: " + " ".join(x[2:] for x in unknowns["lines"][:4]))
    try:
        out = client.converse({"purpose": "incident.compose", "template_id": "alert.investigate", "messages": ["\n".join(say)[:1900]],
                               "data_refs": refs}, run_id)
    except HubError as e:
        return _no_model(WHY_NO_MODEL.get(e.code, f"{e.status or '연결 실패'} {e.code}")), None
    text = str(out.get("text") or "").strip()
    if not text:
        return _no_model("모델이 빈 답을 줌"), None
    title = "[모델 의견] 요약" + (" (사내 모델)" if out.get("tier") == "사내" else "")
    return ({"title": title, "lines": text.splitlines() + ["(모델이 쓴 글입니다. 원인과 가능성은 위 규칙 판정이 기준입니다.)"], "model": True},
            f"{out.get('provider')}/{out.get('model')}")


def _no_model(why: str) -> dict:
    return {"title": "[모델 의견]", "lines": [f"모델을 쓰지 않았음({why}). 위 규칙 판정이 전부입니다."]}
