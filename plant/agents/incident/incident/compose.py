"""조사 기록 조립(AI 02 9절): 머리 → 원인 후보 → 시간 순서 → 확인 순서 → 추가 확인 필요 → 모델 요약.
단계별 조사를 했으면(AI 06 5절): 머리 → 원인([모델 의견]) → 조사 과정 → 버린 가설 → 규칙 판정 → 시간 순서 → 확인 순서 → 추가 확인 필요.

구역 모양은 허브 `bf/services.py`가 읽는 것과 같다: `{title, lines[], table?{columns[], rows[][]}, model?}`.
원인·가능성·근거는 규칙이 만들고 모델은 그것을 두세 문장으로 옮긴다. 모델을 쓰지 못해도 기록은 완성된다.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from .hubclient import HubClient, HubError
from .judge import LOW, Case, Finding, check_of, parse_time, recovered

SLOW_SOURCES = ("방화벽", "메일보안", "VPN", "메일중계", "DLP")  # 15분마다 읽는 기록
WHY_NO_MODEL = {"llm_disabled": "모델 사용 중지", "quota_exceeded": "한도 소진", "llm_unavailable": "모델 공급자 장애",
                "leak_suspect": "허브의 유출 검사에서 차단", "scope_local_only": "사내 모델 사용 불가",
                "investigate_disabled": "단계별 조사 사용 중지", "investigation_concluded": "이미 끝난 조사",
                "call_mismatch": "모델이 고른 조회와 달라 허브가 거절", "run_not_open": "조사 건이 닫힘", "connection_error": "허브 연결 실패"}
TOOL_NAME = {"rec.flows": "통신 기록", "rec.logins": "로그인 기록", "rec.logs": "로그", "rec.changes": "변경 기록", "rec.processes": "프로세스 목록", "rec.transfers": "반출 기록", "rec.space": "용량 기록",
             "rec.sources": "수집 현황", "ops.alerts": "경보", "ops.history": "점검 이력", "kb.search": "지식 검색",
             "kb.related": "기록 확인 방법"}
ARG_NAME = {"host": "서버", "src": "출발지", "dst": "목적지", "port": "포트", "user": "계정", "service": "서비스", "level": "", "action": "", "result": "",
            "contains": "내용", "min_severity": "심각도", "since": "시작", "until": "끝"}  # 이름이 빈 것은 값 자체가 뜻을 말한다(차단·실패·오류)
TOOL_ARG_NAME = {"rec.transfers": {"src": "보낸 컴퓨터", "dst": "받는 곳"}, "kb.search": {"query": "검색어", "area": "영역"}, "kb.related": {"id": "기법"}}  # 도구마다 다르게 부르는 칸


def alert_text(a: dict) -> str:
    """경보 한 줄. 주입 의심 글은 옮기지 않는다(원문은 허브 화면에서만 본다)."""
    if a.get("suspect"):
        return f"주입 의심 경보({a.get('category') or '-'}). 원문은 허브에서 확인"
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
        return f"복구({_hm(min(back), c.now)})"
    row = c.checks.get(cid)
    last = parse_time((row or {}).get("last_at"))
    if row is None or last is None:
        return "현재 상태 확인 불가"
    if row.get("level_last") == "정상":
        return "복구" if t0 and last > t0 else f"현재 상태 확인 불가(마지막 점검 {_hm(last, c.now)})"
    return f"진행 중(마지막 점검 {_hm(last, c.now)})"


def _changes_text(groups: list[dict]) -> str:
    """변경 묶음 목록을 한 줄로: `fw/nft 2건, web/nginx 1건`. 많으면 앞의 다섯 묶음만."""
    shown = ", ".join(f"{g['host']}/{g['service'] or '-'} {g['count']}건" for g in groups[:5])
    return shown + (f" 외 {len(groups) - 5}묶음" if len(groups) > 5 else "")


def hub_notes(done: dict | None) -> list[str]:
    """머리 구역에 더하는 줄(AI 12 5.1·5.2절): 모델이 따로 확인하라고 한 것의 건수, 허브가 센 변경 확인 결과. 허브가 새 칸을 주지 않았으면 없다."""
    if not done:
        return []
    out = []
    if done.get("findings"):
        out.append(f"따로 확인할 것 {len(done['findings'])}건(원인과 별개로 모델이 짚은 것, 아래 [모델 의견] 원인)")
    parts = [f"{label} {_changes_text(done[k])}" for k, label in (("changes_unaddressed", "결론이 다루지 않은 것"), ("changes_unseen", "조사에서 보지 않은 것"))
             if done.get(k)]
    if "changes_unaddressed" in done or "changes_unseen" in done:
        out.append("허브 확인: 경보 앞뒤 변경 가운데 " + (", ".join(parts) + "." if parts else "결론이 다루지 않은 것과 조사에서 보지 않은 것이 없습니다."))
    if isinstance(done.get("check_gaps"), int) and done["check_gaps"] > 0:  # AI 19: 채택한 가설의 확인 목록 가운데 보지 않은 것
        out.append(f"허브 확인: 채택한 가설의 확인 목록 가운데 보지 않은 것 {done['check_gaps']}개")
    if done.get("no_hypotheses") is True:  # AI 19: 가설을 세우지 않고 낸 결론(허브가 저장한 결론의 값으로 다시 쓴다)
        out.append("허브 확인: 가설을 세우지 않고 낸 결론이다.")
    if _link_gaps_open(done):  # AI 20: 되물었는데도 판단 못함이고 길에 안 본 기록이 남았다(허브 `op/relations.py`의 head_lines와 같은 조건)
        out.append(f"허브 확인: 앞 경보와의 길에서 보지 않은 기록 {done['link_gaps']}개")
    return out


def _link_gaps_open(done: dict) -> bool:
    if not done.get("reasked") or not isinstance(done.get("link_gaps"), int) or done["link_gaps"] <= 0:
        return False
    unseen = {p["alert"] for p in done.get("link_paths") or [] if any(i.get("state") == "안 봄" for i in p.get("items") or [])}
    return any(r.get("verdict") == "판단 못함" and r.get("alert") in unseen for r in done.get("relations") or [])


def header(c: Case, findings: list[Finding], conclusion: dict | None = None, notes: dict | None = None) -> dict:
    """`conclusion`은 근거가 남은 단계별 조사의 결론. 규칙의 원인과 출처를 구분해 적는다. `notes`는 근거가 없어도 허브가 센 값을 알리려고 받는 결론 전체."""
    top = findings[0]
    t0 = parse_time(top.trigger.get("occurred_at"))
    best = top.causes[0] if top.causes and top.causes[0].likelihood != LOW else None
    if conclusion and conclusion["likelihood"] != LOW:
        cause = f"가장 유력한 원인: {conclusion['cause']} (단계별 조사, 가능성 {conclusion['likelihood']})"
    else:
        cause = (f"가장 유력한 원인: {best.name} (가능성 {best.likelihood})" if best
                 else "유력한 원인을 찾지 못했습니다. 시간 순서를 보고 판단하십시오.")
    lines = [f"경보 {len(c.triggers)}건 · {_hm(t0, c.now)} 발생 · {state_now(c, top.trigger)}", cause]
    if others := [subject(f) for f in findings[1:]]:
        lines.append("함께 조사한 경보: " + " / ".join(others))
    lines += hub_notes(notes)
    return {"title": subject(top), "lines": lines}


def cause_section(f: Finding, many: bool, head: str = "원인 후보") -> dict:
    title = f"{head}: {subject(f)}" if many else head
    if not f.causes:
        return {"title": title, "lines": ["등록된 원인 후보가 없습니다."]}
    lines = []
    bare = [x for x in f.causes if not x.pros and not x.cons and x.likelihood == LOW]
    for i, x in enumerate((x for x in f.causes if x not in bare), start=1):
        lines.append(f"{i}. {x.name} (가능성 {x.likelihood})")
        lines += [f"· 근거: {t}" for t in x.pros] + [f"· 반론: {t}" for t in x.cons]
        if not x.pros and not x.cons:
            lines.append("· 확인된 근거가 없습니다.")
    if bare:
        lines.append(f"근거가 없는 후보: {', '.join(x.name for x in bare)}")
    return {"title": title, "lines": lines}


def timeline(c: Case, limit: int) -> dict:
    mine = {a.get("alert_seq") for a in c.triggers}
    t0 = min((t for a in c.triggers if (t := parse_time(a.get("occurred_at")))), default=c.now)
    rows = [(t, a) for a in c.alerts if (t := parse_time(a.get("occurred_at")))]
    near = sorted(rows, key=lambda x: (x[1].get("alert_seq") not in mine, abs((x[0] - t0).total_seconds())))[:limit]
    near.sort(key=lambda x: (x[0], x[1].get("alert_seq") or 0))
    sec = {"title": "시간 순서", "lines": ["수집 시각 기준입니다. 방화벽·메일·원격 접속은 최대 15분 늦을 수 있습니다."],
           "table": {"columns": ["시각", "출처", "심각도", "내용"],
                     "rows": [[_hm(t, c.now), a.get("source"), str(a.get("severity")) + (" (조사 대상)" if a.get("alert_seq") in mine else ""),
                               alert_text(a)] for t, a in near]}}
    if len(rows) > limit:
        sec["lines"].append(f"전체 {len(rows)}건 중 가까운 {limit}건입니다.")
    return sec


def same_cycle(c: Case, f: Finding) -> str | None:
    """같은 수집 주기에 함께 알아챈 근거는 앞뒤를 모른다."""
    t0 = parse_time(f.trigger.get("occurred_at"))
    if t0 is None or f.trigger.get("source") not in SLOW_SOURCES or not f.causes:
        return None
    ids = f.causes[0].checks - {check_of(f.trigger)}
    names = sorted({str(a.get("category")) for a in c.alerts if check_of(a) in ids and a.get("source") in SLOW_SOURCES and not recovered(a)
                    and (t := parse_time(a.get("occurred_at"))) and abs(t - t0) < timedelta(minutes=15)})
    return f"'{f.trigger.get('category')}' 경보와 '{'·'.join(names)}' 경보의 선후 관계: 같은 주기에 수집되어 알 수 없습니다." if names else None


def unknown_section(c: Case, findings: list[Finding], errors: list[str], extra: list[str] | None = None) -> dict:
    out = [f"조회 실패: {e}" for e in errors]
    for f in findings:
        out += f.unknowns + list((f.playbook or {}).get("unknowns") or [])
        if x := same_cycle(c, f):
            out.append(x)
    stale = sorted(cid for cid, r in c.checks.items() if r.get("stale"))
    if stale:
        out.append(f"수집이 중단된 점검 {len(stale)}개: {', '.join(stale[:8])}{' 등' if len(stale) > 8 else ''}")
    out += [f"(모델 의견) {x}" for x in extra or []]
    return {"title": "추가 확인 필요", "lines": [f"- {x}" for x in dict.fromkeys(out)] or ["- 추가로 확인할 항목이 없습니다."]}


def step_section(findings: list[Finding], extra: list[str] | None = None) -> dict:
    """`extra`는 단계별 조사에서 모델이 쓴 확인 순서. 규칙이 쓴 것과 구분해 앞에 둔다."""
    steps = [f"(모델 의견) {x}" for x in extra or []]
    steps += [x for f in findings for x in (f.playbook or {}).get("steps") or []] or ["경보 원문과 담당 시스템의 기록을 확인하십시오."]
    return {"title": "확인 순서", "lines": [f"{i}. {x}" for i, x in enumerate(dict.fromkeys(steps), start=1)]}


def model_section(client: HubClient, run_id: str, findings: list[Finding], unknowns: dict, refs: list[str],
                  skip: str | None = None) -> tuple[dict, str | None]:
    f = findings[0]
    if skip:  # 마감이 코앞이거나 허브에 닿지 않을 때는 부르지 않는다
        return _no_model(skip), None
    if not refs or not f.causes:
        return _no_model("원인 후보 또는 근거 자료 부족"), None
    say = [f"경보: {subject(f)}"]
    say += [f"원인 후보 {i}: {x.name}, 가능성 {x.likelihood}. 맞는 근거: {' '.join(x.pros) or '-'} 반대 근거: {' '.join(x.cons) or '-'}"
            for i, x in enumerate(f.causes, start=1)]
    say.append(f"먼저 할 일: {f.playbook['steps'][0]}")
    say.append("추가 확인 필요: " + " ".join(x[2:] for x in unknowns["lines"][:4]))
    try:
        out = client.converse({"purpose": "incident.compose", "template_id": "alert.investigate", "messages": ["\n".join(say)[:1900]],
                               "data_refs": refs}, run_id)
    except HubError as e:
        return _no_model(WHY_NO_MODEL.get(e.code, f"{e.status or '연결 실패'} {e.code}")), None
    text = str(out.get("text") or "").strip()
    if not text:
        return _no_model("빈 응답"), None
    title = "[모델 의견] 요약" + (" (사내 모델)" if out.get("tier") == "사내" else "")
    return ({"title": title, "lines": text.splitlines() + ["(모델이 작성한 요약입니다. 원인 판정은 규칙을 따릅니다.)"], "model": True},
            f"{out.get('provider')}/{out.get('model')}")


def _no_model(why: str) -> dict:
    return {"title": "[모델 의견]", "lines": [f"모델 요약을 생략했습니다({why})."]}


# ---------------------------------------------------------------- 단계별 조사(AI 06 5절)


def fit(text: str, limit: int) -> str:
    """길면 문장 끝에서 끊는다. 첫 문장부터 넘치면 그때만 글자 수에서 자르고 `…`를 붙인다."""
    if len(text) <= limit:
        return text
    ends = [m.end() for m in re.finditer(r"[.!?](?=\s)", text[: limit + 1])]
    return text[: ends[-1]] if ends else text[: limit - 1].rstrip() + "…"


def _cut(v: object, n: int = 300) -> str:
    t = " ".join(str(v or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"


def _arg_time(v: object) -> str:
    t = parse_time(v)
    return f"{t:%m-%d %H:%M}" if t else _cut(v, 20)


def tool_text(tool: str, args: dict) -> str:
    """조회를 사람이 읽을 말로: `rec.flows {src: app, action: 차단}` → "통신 기록 · 출발지 app · 차단"."""
    parts = [TOOL_NAME.get(tool, tool)]
    for k in [*ARG_NAME, *(k for k in args if k not in ARG_NAME)]:
        v = args.get(k)
        if v is None or v == "":
            continue
        val = _arg_time(v) if k in ("since", "until") else f"'{_cut(v, 40)}'" if k == "contains" else _cut(v, 40)
        parts.append(f"{TOOL_ARG_NAME.get(tool, {}).get(k, ARG_NAME.get(k, k))} {val}".strip())
    return " · ".join(parts)


def _result_text(step) -> str:
    if step.error:
        return f"조회 실패({step.error})"
    return "기록 없음(0건)" if not step.matched else f"{step.matched}건"


def _mark_conclusion(conclusion: dict) -> str | None:
    """허브가 근거를 빼거나 가능성을 낮췄으면 한 줄로 알린다."""
    out = []
    if conclusion["evidence_dropped"]:
        out.append(f"허브가 이 조사에서 보여 주지 않은 자료를 가리킨 근거 {conclusion['evidence_dropped']}개를 뺐습니다.")
    claim = conclusion.get("work_claim")
    if isinstance(claim, dict) and claim.get("state") != "확인":  # AI 17: 승인된 작업이라는 주장을 허브가 목록으로 확인하지 못했다
        out.append("승인된 작업이라는 결론을 허브가 등록된 작업 목록으로 확인하지 못해 가능성을 낮췄습니다.")
    pc = conclusion.get("program_check")
    pc = pc if isinstance(pc, dict) else {}
    if pc.get("lowered"):  # AI 18: 구성에 없는 프로그램이 있는데 장애·오탐으로 결론 냈다
        out.append("시스템 구성에 없는 프로그램이 있는데 장애나 오탐으로 결론 내 허브가 가능성을 낮췄습니다.")
    if not (isinstance(claim, dict) and claim.get("state") != "확인") and not pc.get("lowered") and conclusion["likelihood_lowered"]:
        out.append("근거가 부족해 허브가 가능성을 낮췄습니다.")
    for h in pc.get("hosts") or []:  # 허브의 대조 결과(이름은 허브가 사실 값 뽑기를 거쳐 준 것)
        if h.get("state") == "밖 있음":
            names = ", ".join(h.get("outside") or []) + (f" 외 {h['count'] - len(h['outside'])}개" if h.get("count", 0) > len(h.get("outside") or []) else "")
            out.append(f"허브의 프로그램 대조: {h['host']}에서 시스템 구성에 없는 프로그램 {h.get('count', 0)}개({names})를 보았습니다.")
    if conclusion.get("findings_dropped"):
        out.append(f"허브가 이 조사에서 보여 주지 않은 자료를 가리킨 별개의 발견 {conclusion['findings_dropped']}개를 뺐습니다.")
    if conclusion.get("cause_cut"):
        out.append("원인 글이 100자를 넘었습니다.")
    if conclusion.get("reasked"):
        out.append("허브가 이 결론을 한 번 되물은 뒤 받았습니다.")
    return " ".join(out) or None


def model_cause_section(conclusion: dict) -> dict:
    """모델의 결론과 근거(근거마다 한 줄). 근거가 하나도 없으면 판정에 쓰지 않는다고 적는다."""
    lines = [f"{conclusion['cause']} (가능성 {conclusion['likelihood']})"]
    if conclusion["target"]:
        lines.append(f"손댈 대상: {conclusion['target']}")
    lines += [_cut(x, 590) for x in conclusion["summary"].splitlines() if x.strip()]
    lines += [f"· 근거: {_cut(e['says'], 520)} [{e['ref']}]" for e in conclusion["evidence"]]
    if conclusion.get("findings"):  # 원인과 별개로 담당자가 따로 확인할 것(AI 12 5.1절)
        lines.append("원인과 별개로 확인할 것:")
        lines += [f"· {_cut(x['what'], 520)} [{x['ref']}]" for x in conclusion["findings"]]
    if note := _mark_conclusion(conclusion):
        lines.append(note)
    if not conclusion["evidence"]:
        lines.append("남은 근거가 없어 이 결론은 판정에 쓰지 않았습니다. 규칙 판정의 원인을 첫째로 둡니다.")
    lines.append("(모델이 작성한 의견입니다. 원인 판정과 조치는 담당자가 합니다.)")
    return {"title": "[모델 의견] 원인", "lines": lines, "model": True}


def references_section(conclusion: dict) -> dict | None:
    """참고한 자료(AI 16 4.5절). 번호와 제목만 싣고 링크는 넣지 않는다(긴급 메일을 흉내 낸 피싱과 구분하려고 링크를 지우는 규칙). 없으면 None."""
    refs = conclusion.get("references") or []
    if not refs:
        return None
    return {"title": "[모델 의견] 참고한 자료", "lines": [f"· {x['id']} {_cut(x['title'], 100)}" for x in refs[:5]], "model": True}


def process_section(res, stopped_without_conclusion: bool = False) -> dict:
    """조사 과정 표: 순서, 확인한 이유, 조회, 결과. 모델 호출 횟수와 공급자도 적는다."""
    who = f" ({res.provider}/{res.model})" if res.provider or res.model else ""
    lines = [f"모델 {res.turns}차례{who}, 조회 {len(res.steps)}건. 조회는 허브가 실행했고 결과는 허브가 모델에 전달했습니다."]
    if res.graph:  # 조사 기록에 본 판을 한 줄 적는다(AI 10 5.3절)
        g = res.graph
        lines.append(f"시스템 구성 자료(설계) 판 {g.get('hash')}, 만든 시각 {g.get('generated_at') or '-'}, 적용 {g.get('applied_at') or '-'}. 기록이 아니라 정의 파일에서 만든 구성입니다.")
    if stopped_without_conclusion:
        lines.append(f"결론 없이 멈췄습니다({res.stopped}). 아래는 멈추기 전까지의 조회이고, 원인은 규칙 판정을 따릅니다.")
    sec: dict = {"title": "[모델 의견] 조사 과정", "lines": lines, "model": True}
    if res.steps:
        sec["table"] = {"columns": ["순서", "확인한 이유", "조회", "결과"],
                        "rows": [[str(i), _cut(x.why) or "-", _cut(tool_text(x.tool, x.args)), _result_text(x)] for i, x in enumerate(res.steps, start=1)]}
    return sec


UNSEEABLE = ("수집 안 함", "모름")  # 이 기록은 모으지 않거나 구성 정보에 없어 볼 수 없다


def check_counts(items: list[dict]) -> str:
    """가설 하나의 확인 목록을 센 글: `봤음 n · 비어 있음 n · 안 봄 n · 볼 수 없음 n`. 차단만(허용된 통신은 기록에 없다)은 있을 때만 덧붙인다."""
    st = [x.get("state") for x in items]
    out = f"봤음 {st.count('봤음')} · 비어 있음 {st.count('봤음·비어 있음')} · 안 봄 {st.count('안 봄')} · 볼 수 없음 {sum(st.count(k) for k in UNSEEABLE)}"
    return out + (f" · 차단만 {st.count('차단만')}" if st.count("차단만") else "")


def hypotheses_section(conclusion: dict) -> dict | None:
    """허브가 준 가설·확인 목록을 모양만 맞춰 옮긴 구역(AI 19 6절). 가설이 없으면 None. 버린 가설은 끝에 지금처럼 싣는다.
    에이전트는 판단하지 않는다. 허브가 저장한 결론의 값으로 다시 쓰므로(`op/hypotheses.py`) 이 글은 모델 없이 읽는 메일 초안의 모양이다."""
    rows = conclusion.get("hypotheses") or []
    if not rows:
        return None
    items = conclusion.get("checklist") or []
    lines = []
    for h in rows[:10]:
        mine = [x for x in items if x.get("hypothesis") == h["id"]]
        lines.append(f"{h['id']} · {h.get('nature') or '-'} · {_cut(h['name'], 100)} → {h['verdict']} · 확인: {check_counts(mine)}" + (f" · 까닭: {_cut(h['why'], 200)}" if h.get("why") else ""))
    if conclusion.get("rejected_unchecked"):
        lines.append("· 하나도 확인하지 않고 버린 가설: " + ", ".join(conclusion["rejected_unchecked"]))
    lines += [f"· 버린 가설: {_cut(x['name'], 100)}: {_cut(x['why'], 300)}" for x in conclusion["rejected"][:10]]
    return {"title": "[모델 의견] 가설과 확인", "lines": lines, "model": True}


def relations_section(conclusion: dict) -> dict | None:
    """허브가 준 앞 경보와의 관계를 모양만 맞춰 옮긴 구역(AI 20 6절). 표 한 줄: 경보, 판정, 잇는 기록, 길 위의 기록, 까닭. 후보가 없으면 None.
    에이전트는 판단하지 않는다. 허브가 저장한 결론의 값으로 다시 쓰므로(`op/relations.py`) 이 글은 모델 없이 읽는 메일 초안의 모양이다."""
    rows = conclusion.get("relations") or []
    if not rows:
        return None
    items = {p["alert"]: p.get("items") or [] for p in conclusion.get("link_paths") or []}
    return {"title": "[모델 의견] 앞 경보와의 관계", "lines": [], "model": True,
            "table": {"columns": ["경보", "판정", "잇는 기록", "길 위의 기록", "까닭"],
                      "rows": [[f"경보 {r['alert']}", r["verdict"], ", ".join(r["refs"]) or "-", check_counts(items.get(r["alert"], [])), _cut(r["why"], 200) or "-"] for r in rows[:10]]}}


def rejected_section(conclusion: dict) -> dict | None:
    """버린 가설 구역. 허브가 가설과 확인 목록을 줬으면 그 구역이 이 자리를 차지한다(구역 수는 늘지 않는다)."""
    if hypo := hypotheses_section(conclusion):
        return hypo
    if not conclusion["rejected"]:
        return None
    return {"title": "[모델 의견] 버린 가설", "lines": [f"· {_cut(x['name'], 100)}: {_cut(x['why'], 480)}" for x in conclusion["rejected"][:10]], "model": True}


def merge_causes(findings: list[Finding], conclusion: dict | None) -> list[dict]:
    """허브에 올릴 원인 목록. 근거가 남은 모델 결론이 첫째, 근거가 없으면 규칙의 첫째 원인이 먼저다. 이름이 같으면 한 번만, 10개까지."""
    rule = [{"name": x.name, "likelihood": x.likelihood} for x in findings[0].causes]
    mine = [{"name": conclusion["cause"], "likelihood": conclusion["likelihood"]}] if conclusion else []
    ordered = mine + rule if conclusion and conclusion["evidence"] else rule[:1] + mine + rule[1:]
    out: dict[str, dict] = {}
    for x in ordered:
        name = fit(x["name"], 100)
        out.setdefault(name, {"name": name, "likelihood": x["likelihood"]})
    return list(out.values())[:10]
