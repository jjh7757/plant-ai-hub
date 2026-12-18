"""조사 기록의 "가설과 확인" (AI 19 6절). 지식 검색의 참고한 자료(`kb/invest.py`)와 같은 길이다:
구역과 화면 칸은 **허브가 저장한 결론**(`lg_invest_turn.conclusion`)의 값으로 만들고, 에이전트가 올린 글은 믿지 않는다.

`[lg.investigate] hypotheses`가 꺼져 있으면 결론에 `hypotheses` 칸이 없다. 그러면 이 모듈은 아무것도 하지 않고
구역은 지금과 같다(버린 가설 구역은 에이전트가 올린 대로 둔다).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

SECTION_TITLE = "[모델 의견] 가설과 확인"
REJECTED_TITLE = "[모델 의견] 버린 가설"
CAUSE_TITLE = "[모델 의견] 원인"
PROCESS_TITLE = "[모델 의견] 조사 과정"
MAX_SECTIONS = 12  # `op.investigate.MAX_SECTIONS`와 같다(순환을 피하려고 값을 둔다)

NATURES = ("침해", "장애·실수", "승인된 작업", "오탐")
VERDICTS = ("채택", "버림", "판단 못함")
STATES = ("안 봄", "봤음", "봤음·비어 있음", "수집 안 함", "차단만", "모름")
UNSEEABLE = ("수집 안 함", "모름")
# 머리 구역의 "허브 확인" 줄. 에이전트 `plant/agents/incident/incident/compose.py`의 `hub_notes`와 같은 글이다(시험이 맞춘다)
GAPS_PREFIX = "허브 확인: 채택한 가설의 확인 목록 가운데 보지 않은 것"
GAPS_LINE = GAPS_PREFIX + " {n}개"
NO_HYPO_LINE = "허브 확인: 가설을 세우지 않고 낸 결론이다."


def _str(v: Any, limit: int) -> str | None:
    return " ".join(v.split())[:limit] if isinstance(v, str) and v.strip() else None


def _refs(v: Any) -> list[str]:
    return [x[:60] for x in v if isinstance(x, str) and x][:5] if isinstance(v, list) else []


def counts(items: list[dict]) -> dict:
    """항목 상태를 센다. `볼 수 없음`은 수집 안 함 + 모름이다. `차단만`은 따로 센다(기록에 허용된 통신이 없다는 뜻이라 본 것도 못 본 것도 아니다)."""
    st = [x["state"] for x in items]
    return {"seen": st.count("봤음"), "empty": st.count("봤음·비어 있음"), "unseen": st.count("안 봄"),
            "unseeable": sum(st.count(k) for k in UNSEEABLE), "blocked_only": st.count("차단만")}


def stored_view(s: Session, scope: str) -> dict | None:
    """허브가 저장한 결론의 가설과 확인 목록. 가설 칸이 없으면(스위치가 꺼진 조사) None.
    값은 모양만 다시 본다(허브가 이미 검사한 값이다): 번호가 겹치거나 판정·상태가 정해진 말이 아니면 그 줄을 뺀다."""
    from .works import stored_conclusion

    raw = stored_conclusion(s, scope) or {}
    rows = raw.get("hypotheses")
    if not isinstance(rows, list):
        return None
    items_of: dict[str, list[dict]] = {}
    for x in raw.get("checklist") if isinstance(raw.get("checklist"), list) else []:
        if not isinstance(x, dict) or not _str(x.get("hypothesis"), 20) or x.get("state") not in STATES:
            continue
        items_of.setdefault(x["hypothesis"], []).append({
            "hypothesis": x["hypothesis"], "id": _str(x.get("id"), 20) or "-", "record": _str(x.get("record"), 20), "tool": _str(x.get("tool"), 40),
            "host": _str(x.get("host"), 60), "needs": [t for t in (_str(n, 200) for n in x.get("needs") or [] if isinstance(n, str)) if t][:5],
            "state": x["state"], "refs": _refs(x.get("refs")), "note": _str(x.get("note"), 200)})
    hypotheses, seen = [], set()
    for x in rows[:10]:
        hid = _str(x.get("id"), 20) if isinstance(x, dict) else None
        if not hid or hid in seen or x.get("verdict") not in VERDICTS or not _str(x.get("name"), 100):
            continue
        seen.add(hid)
        hypotheses.append({"id": hid, "name": _str(x["name"], 100), "nature": x["nature"] if x.get("nature") in NATURES else _str(x.get("nature"), 20),
                           "host": _str(x.get("host"), 60), "card": _str(x.get("card"), 20), "verdict": x["verdict"],
                           "why": _str(x.get("why"), 200) or "", "link": _str(x.get("link"), 60), "counts": counts(items_of.get(hid, []))})
    checklist = [i for h in hypotheses for i in items_of.get(h["id"], [])]
    gaps = raw.get("check_gaps")
    gaps = gaps if isinstance(gaps, int) and not isinstance(gaps, bool) and gaps >= 0 else 0
    rej = raw.get("rejected_unchecked")
    rejected = raw.get("rejected")
    return {"hypotheses": hypotheses, "checklist": checklist, "check_gaps": gaps,
            "rejected_unchecked": [x for x in rej if isinstance(x, str) and x in seen][:10] if isinstance(rej, list) else [],
            "rejected": [{"name": _str(x.get("name"), 100), "why": _str(x.get("why"), 300) or ""} for x in rejected
                         if isinstance(x, dict) and _str(x.get("name"), 100)][:10] if isinstance(rejected, list) else []}


def hypothesis_line(h: dict) -> str:
    """가설 한 줄. 에이전트 `compose.hypotheses_section`과 같은 글이다."""
    c = h["counts"]
    seen = f"봤음 {c['seen']} · 비어 있음 {c['empty']} · 안 봄 {c['unseen']} · 볼 수 없음 {c['unseeable']}" + (f" · 차단만 {c['blocked_only']}" if c["blocked_only"] else "")
    line = f"{h['id']} · {h['nature'] or '-'} · {h['name']} → {h['verdict']} · 확인: {seen}"
    return line + (f" · 까닭: {h['why']}" if h["why"] else "")


def section(view: dict | None) -> dict | None:
    """조사 기록 본문의 "가설과 확인" 구역. 버린 가설(`rejected`)은 지금처럼 끝에 싣는다. 링크·주소는 넣지 않는다."""
    if not view or not view["hypotheses"]:
        return None
    lines = [hypothesis_line(h) for h in view["hypotheses"]]
    if view["rejected_unchecked"]:
        lines.append("· 하나도 확인하지 않고 버린 가설: " + ", ".join(view["rejected_unchecked"]))
    lines += [f"· 버린 가설: {x['name']}: {x['why']}" for x in view["rejected"]]
    return {"title": SECTION_TITLE, "lines": lines, "model": True}


def head_lines(stored: dict | None) -> list[str]:
    """머리 구역의 "허브 확인" 줄. 허브가 저장한 결론의 값으로만 쓴다(에이전트 `compose.hub_notes`와 같은 글)."""
    raw = stored or {}
    out = []
    gaps = raw.get("check_gaps")
    if isinstance(gaps, int) and not isinstance(gaps, bool) and gaps > 0:
        out.append(GAPS_LINE.format(n=gaps))
    if raw.get("no_hypotheses") is True:
        out.append(NO_HYPO_LINE)
    return out


def enforce_head(s: Session, scope: str, sections: list[dict]) -> list[dict]:
    """머리 구역(본문의 첫 구역)에서 에이전트가 쓴 가설의 "허브 확인" 줄을 지우고, 허브가 저장한 결론에서 다시 쓴다(맨 끝에).
    저장된 결론에 그 값이 없으면(스위치 꺼짐·보지 않은 것 없음) 줄이 없다."""
    from .works import stored_conclusion

    if not sections:
        return sections
    head = dict(sections[0])
    lines = [ln for ln in head.get("lines") or [] if not (isinstance(ln, str) and (ln.startswith(GAPS_PREFIX) or ln == NO_HYPO_LINE))]
    head["lines"] = lines + head_lines(stored_conclusion(s, scope))
    return [head, *sections[1:]]


def enforce_section(s: Session, scope: str, sections: list[dict]) -> list[dict]:
    """에이전트가 올린 본문의 "가설과 확인"·"버린 가설" 구역을 허브가 저장한 결론으로 바꾼다.
    저장된 가설이 없으면 에이전트가 만든 "가설과 확인"만 버리고(허브가 준 적 없는 글) 나머지는 그대로 둔다.
    있으면 버린 가설 구역이 있던 자리에 넣는다(없으면 조사 과정 뒤, 그것도 없으면 원인 뒤). 구역 수는 늘리지 않는다.
    머리 구역의 "허브 확인" 줄도 허브가 다시 쓴다(`enforce_head`)."""
    sections = enforce_head(s, scope, sections)
    mine = section(stored_view(s, scope))
    if mine is None:
        return [x for x in sections if x.get("title") != SECTION_TITLE]
    at = next((i for i, x in enumerate(sections) if x.get("title") in (REJECTED_TITLE, SECTION_TITLE)), None)
    out = [x for x in sections if x.get("title") not in (REJECTED_TITLE, SECTION_TITLE)]
    if at is None:
        at = next((i + 1 for i, x in enumerate(out) if x.get("title") == PROCESS_TITLE), next((i + 1 for i, x in enumerate(out) if x.get("title") == CAUSE_TITLE), len(out)))
        if len(out) >= MAX_SECTIONS:
            return out
    else:
        at = min(at, len(out))
    out.insert(at, mine)
    return out


def screen_fields(s: Session, scope: str) -> dict:
    """조사 상세 화면의 칸. 가설이 없으면 빈 목록·0(칸을 그리지 않는다)."""
    v = stored_view(s, scope)
    if not v or not v["hypotheses"]:
        return {"hypotheses": [], "checklist": [], "check_gaps": 0, "rejected_unchecked": []}
    return {k: v[k] for k in ("hypotheses", "checklist", "check_gaps", "rejected_unchecked")}
