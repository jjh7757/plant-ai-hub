"""조사 기록의 "앞 경보와의 관계" (AI 20 6절). `op/hypotheses.py`(AI 19)와 같은 길이다:
구역과 화면 칸은 **허브가 저장한 결론**(`lg_invest_turn.conclusion`)의 `relations`·`link_paths`·`link_gaps`로 만들고, 에이전트가 올린 글은 믿지 않는다.

`[lg.investigate] link_check`가 꺼져 있거나 앞 경보 후보가 없으면 결론에 `relations` 칸이 없다. 그러면 이 모듈은 구역도 줄도 더하지 않는다
(에이전트가 허브가 준 적 없는 같은 이름의 구역이나 줄을 올렸다면 그것만 지운다. 지금 글에는 없는 것이라 글은 지금과 같다).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

SECTION_TITLE = "[모델 의견] 앞 경보와의 관계"
HYPO_TITLE = "[모델 의견] 가설과 확인"
PROCESS_TITLE = "[모델 의견] 조사 과정"
CAUSE_TITLE = "[모델 의견] 원인"
MAX_SECTIONS = 12  # `op.investigate.MAX_SECTIONS`와 같다(순환을 피하려고 값을 둔다)
COLUMNS = ["경보", "판정", "잇는 기록", "길 위의 기록", "까닭"]

VERDICTS = ("이어짐", "별개", "판단 못함")
UNSURE = "판단 못함"
STATES = ("안 봄", "봤음", "봤음·비어 있음", "수집 안 함", "차단만", "모름")
UNSEEABLE = ("수집 안 함", "모름")
# 머리 구역의 "허브 확인" 줄. 에이전트 `plant/agents/incident/incident/compose.py`의 `hub_notes`와 같은 글이다(시험이 맞춘다)
GAPS_PREFIX = "허브 확인: 앞 경보와의 길에서 보지 않은 기록"
GAPS_LINE = GAPS_PREFIX + " {n}개"


def _str(v: Any, limit: int) -> str | None:
    return " ".join(v.split())[:limit] if isinstance(v, str) and v.strip() else None


def _refs(v: Any) -> list[str]:
    return [x[:60] for x in v if isinstance(x, str) and x][:5] if isinstance(v, list) else []


def _int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def counts(items: list[dict]) -> dict:
    """길 위의 항목 상태를 센다(`op/hypotheses.counts`와 같은 규칙): `볼 수 없음`은 수집 안 함 + 모름, `차단만`은 따로."""
    st = [x["state"] for x in items]
    return {"seen": st.count("봤음"), "empty": st.count("봤음·비어 있음"), "unseen": st.count("안 봄"),
            "unseeable": sum(st.count(k) for k in UNSEEABLE), "blocked_only": st.count("차단만")}


def counts_text(c: dict) -> str:
    """`봤음 n · 비어 있음 n · 안 봄 n · 볼 수 없음 n`(차단만은 있을 때만). 에이전트 `compose.relations_section`과 같은 글이다."""
    return (f"봤음 {c['seen']} · 비어 있음 {c['empty']} · 안 봄 {c['unseen']} · 볼 수 없음 {c['unseeable']}"
            + (f" · 차단만 {c['blocked_only']}" if c["blocked_only"] else ""))


def stored_view(s: Session, scope: str) -> dict | None:
    """허브가 저장한 결론의 앞 경보 관계. `relations` 칸이 없으면(스위치가 꺼졌거나 후보가 없던 조사) None.
    값은 모양만 다시 본다(허브가 이미 검사한 값이다): 번호가 겹치거나 판정·상태가 정해진 말이 아니면 그 줄을 뺀다."""
    from .works import stored_conclusion

    raw = stored_conclusion(s, scope) or {}
    rows = raw.get("relations")
    if not isinstance(rows, list):
        return None
    paths_of: dict[int, dict] = {}
    for p in raw.get("link_paths") if isinstance(raw.get("link_paths"), list) else []:
        a = _int(p.get("alert")) if isinstance(p, dict) else None
        if a is None or a in paths_of:
            continue
        items = [{"host": _str(x.get("host"), 60) or "-", "record": _str(x.get("record"), 20) or "-", "tool": _str(x.get("tool"), 40), "state": x["state"],
                  "refs": _refs(x.get("refs")), "note": _str(x.get("note"), 200)}
                 for x in p.get("items") or [] if isinstance(x, dict) and x.get("state") in STATES]
        routes = [[t for t in (_str(h, 100) for h in route) if t] for route in p.get("paths") or [] if isinstance(route, list)][:2]
        paths_of[a] = {"alert": a, "from": _str(p.get("from"), 60), "to": _str(p.get("to"), 60), "paths": routes, "items": items}
    relations, seen = [], set()
    for x in rows[:10]:
        a = _int(x.get("alert")) if isinstance(x, dict) else None
        if a is None or a in seen or x.get("verdict") not in VERDICTS:
            continue
        seen.add(a)
        mine = paths_of.get(a)
        relations.append({"alert": a, "verdict": x["verdict"], "refs": _refs(x.get("refs")), "why": _str(x.get("why"), 200) or "",
                          "from": mine["from"] if mine else None, "to": mine["to"] if mine else None, "counts": counts(mine["items"] if mine else [])})
    return {"relations": relations, "link_paths": [paths_of[r["alert"]] for r in relations if r["alert"] in paths_of],
            "link_gaps": _int(raw.get("link_gaps")) or 0, "reasked": raw.get("reasked") is True}


def relation_row(r: dict) -> list[str]:
    """표 한 줄. 에이전트 `compose.relations_section`과 같은 글이다."""
    return [f"경보 {r['alert']}", r["verdict"], ", ".join(r["refs"]) or "-", counts_text(r["counts"]), r["why"] or "-"]


def section(view: dict | None) -> dict | None:
    """조사 기록 본문의 "앞 경보와의 관계" 구역(표 하나). 후보가 없으면 None. 링크·주소는 넣지 않는다."""
    if not view or not view["relations"]:
        return None
    return {"title": SECTION_TITLE, "lines": [], "table": {"columns": list(COLUMNS), "rows": [relation_row(r) for r in view["relations"]]}, "model": True}


def head_lines(view: dict | None) -> list[str]:
    """머리 구역의 "허브 확인" 줄. 되물었는데도 `판단 못함`이 남았고 그 길에 `안 봄`이 남았을 때만 쓴다(n은 결론의 `link_gaps`)."""
    if not view or not view["reasked"] or view["link_gaps"] <= 0:
        return []
    if not any(r["verdict"] == UNSURE and r["counts"]["unseen"] > 0 for r in view["relations"]):
        return []
    return [GAPS_LINE.format(n=view["link_gaps"])]


def enforce_head(s: Session, scope: str, sections: list[dict]) -> list[dict]:
    """머리 구역(본문의 첫 구역)에서 에이전트가 쓴 "허브 확인: 앞 경보" 줄을 지우고, 허브가 저장한 결론에서 다시 쓴다(맨 끝에)."""
    if not sections:
        return sections
    head = dict(sections[0])
    lines = [ln for ln in head.get("lines") or [] if not (isinstance(ln, str) and ln.startswith(GAPS_PREFIX))]
    head["lines"] = lines + head_lines(stored_view(s, scope))
    return [head, *sections[1:]]


def enforce_section(s: Session, scope: str, sections: list[dict]) -> list[dict]:
    """에이전트가 올린 본문의 "앞 경보와의 관계" 구역을 허브가 저장한 결론으로 바꾼다. 저장된 관계가 없으면 그 구역만 버린다(허브가 준 적 없는 글).
    있으면 "가설과 확인" 구역 다음에 둔다(없으면 조사 과정 뒤, 그것도 없으면 원인 뒤). 구역 수가 상한이면 넣지 않는다.
    머리 구역의 "허브 확인" 줄도 허브가 다시 쓴다(`enforce_head`)."""
    sections = enforce_head(s, scope, sections)
    mine = section(stored_view(s, scope))
    out = [x for x in sections if x.get("title") != SECTION_TITLE]
    if mine is None or len(out) >= MAX_SECTIONS:
        return out if len(out) != len(sections) else sections
    at = next((i + 1 for i, x in enumerate(out) if x.get("title") == HYPO_TITLE),
              next((i + 1 for i, x in enumerate(out) if x.get("title") == PROCESS_TITLE), next((i + 1 for i, x in enumerate(out) if x.get("title") == CAUSE_TITLE), len(out))))
    out.insert(at, mine)
    return out


def screen_fields(s: Session, scope: str) -> dict:
    """조사 상세 화면의 칸. 관계가 없으면 빈 목록·0(칸을 그리지 않는다). `link_gaps`는 머리 줄과 같은 조건일 때만 값이 있다."""
    v = stored_view(s, scope)
    if not v or not v["relations"]:
        return {"relations": [], "link_paths": [], "link_gaps": 0}
    return {"relations": v["relations"], "link_paths": v["link_paths"], "link_gaps": v["link_gaps"] if head_lines(v) else 0}
