"""단계별 조사(`lg/investigate.py`)에 지식 검색을 붙이는 곳 (AI 16 4절). `investigate.py`에는 부르는 줄만 둔다.

`prepare`가 None을 돌려주면(`[kb]` 꺼짐, 적용된 판 없음) 조사는 이 모듈 전과 바이트까지 같다: 도구·지침·결론 양식·결론 칸·감사 칸이 그대로다.

허브가 강제하는 것(4.4절, 모델이 지키기를 기대하지 않는다):
- `kb.*`는 근거가 아니다. `evidence`에 적힌 `kb.*` ref는 `references`로 옮긴다(그래서 근거 수에 들지 않는다: 지식만이면 `낮음`,
  기록 도구 하나 + 지식이면 `높음`이 안 된다).
- `references`는 이 조사에서 모델에게 보여 준 카드만, 다섯 개까지. 제목·번호·판·원문 주소는 **허브가 저장된 카드에서** 붙인다.
- 결론 글의 기법 번호(`T1110`, `T1110.001`)가 이 조사에서 모델에게 보여 준 글(첫 자료·기록·카드)에 없으면 번호만 지우고 건수(`kb_ids_removed`)를 적는다.
- 검색은 조사 한 건에 `[kb] max_searches`번. 넘는 것은 에이전트에게 주지 않고 `too_many_searches`로 모델에 돌려준다(조회 30번에도 함께 센다).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..lg import kb_guide, sanitize
from ..lg.models import LgInvestTurn
from . import config as kbconfig
from . import release as kbrel
from . import tools as kbtools
from .models import KbDoc, KbRelease

ID_RE = re.compile(r"(?<![A-Za-z0-9])T\d{4}(?:\.\d{3})?(?![0-9])", re.I)
_HASH12 = re.compile(r"[0-9a-f]{12}")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_SOURCE = re.compile(r"^[\w가-힣 .&:()/\-]{1,120}$")


def ids_in(text: str) -> set[str]:
    """글 속의 기법 번호. 하위 기법(`T1110.001`)이 있으면 상위 번호(`T1110`)도 보인 것으로 친다."""
    out = set()
    for m in ID_RE.findall(text or ""):
        t = m.upper()
        out.add(t)
        out.add(t.split(".", 1)[0])
    return out


@dataclass
class KbTurn:
    """한 차례에서 지식 검색이 모델에 보인다. `release`는 이 조사가 이미 찾은 판(없으면 None), `left`는 남은 검색 수."""

    release: dict | None
    left: int
    cards: dict[str, dict] = field(default_factory=dict)  # 보여 준 카드 ref → 저장된 카드의 제목·번호·판·원문 주소
    allowed: frozenset[str] = frozenset()  # 보여 준 글에 있던 기법 번호

    # ---- ⑦ 모델이 고른 조회
    def limit(self, c: dict) -> dict:
        """`check_call`을 통과한 `kb.search` 조회에 검색 횟수를 세고 검색어를 다른 모델 글처럼 정리한다."""
        if c.get("tool") != kbtools.TOOL or c.get("status") != "대기":
            return c
        if self.left <= 0:
            return c | {"status": "거절", "error": "too_many_searches", "message": "이 조사의 지식 검색 횟수를 다 썼다. 기록으로 확인한다."}
        q = sanitize.clean_output(c["args"].get("query") or "", 200)[0]
        if not q:
            return c | {"status": "거절", "error": "invalid_args", "message": "query가 비었다."}
        self.left -= 1
        return c | {"args": {**c["args"], "query": q}}

    # ---- 결론
    def split(self, raw: Any, known: dict[str, str]) -> Any:
        """`evidence`에 적힌 `kb.*` ref를 `references`로 옮긴다(근거 셈보다 먼저)."""
        if not isinstance(raw, dict) or not isinstance(raw.get("evidence"), list):
            return raw
        keep, moved = [], []
        for e in raw["evidence"]:
            ref = e.get("ref").strip() if isinstance(e, dict) and isinstance(e.get("ref"), str) else None
            if ref is not None and known.get(ref, "").startswith("kb."):
                moved.append({"ref": ref, "why": e.get("says")})
            else:
                keep.append(e)
        if not moved:
            return raw
        refs = raw.get("references") if isinstance(raw.get("references"), list) else []
        return {**raw, "evidence": keep, "references": [*refs, *moved]}

    def finish(self, out: dict, raw: dict, known: dict[str, str], text) -> None:
        """`references`를 허브의 카드 정보로 채우고, 보여 준 적 없는 기법 번호를 결론 글에서 지운다. `text`는 결론 글 정리(지운 곳을 센다)."""
        refs, dropped = [], 0
        rows = raw.get("references") if isinstance(raw.get("references"), list) else []
        for x in rows[:30]:
            ref = x.get("ref").strip() if isinstance(x, dict) and isinstance(x.get("ref"), str) else None
            if ref in self.cards and ref in known and ref not in {r["ref"] for r in refs} and len(refs) < kb_guide.MAX_REFERENCES:
                refs.append({"ref": ref, "why": text(x.get("why"), 200), **self.cards[ref]})
            else:
                dropped += 1
        out["references"] = refs
        out["references_dropped"] = dropped + max(0, len(rows) - 30)
        out["kb_ids_removed"] = self._scrub(out)
        out["kb_release"] = self.release

    def _scrub(self, out: dict) -> int:
        n = 0

        def fix(v: Any) -> Any:
            nonlocal n
            if not isinstance(v, str):
                return v

            def sub(m: re.Match) -> str:
                nonlocal n
                if m.group(0).upper() in self.allowed:
                    return m.group(0)
                n += 1
                return ""

            t = ID_RE.sub(sub, v)
            if t != v:  # 번호를 지운 자리의 빈 괄호와 남은 쉼표
                t = re.sub(r"\s*[,/·]\s*(?=[)\]])", "", t)
                t = re.sub(r"(?<=[(\[])\s*[,/·]\s*", "", t)
                t = re.sub(r"\s*,\s*(?=,)", "", t)
                t = re.sub(r"\(\s*\)|\[\s*\]", "", t)
                t = re.sub(r"[ \t]{2,}", " ", t).strip()
            return t

        for k in ("cause", "target", "summary"):
            out[k] = fix(out.get(k))
        if not out["cause"]:
            out["cause"] = "판단할 근거 부족"
        for e in out.get("evidence") or []:
            e["says"] = fix(e.get("says"))
        for r in out.get("rejected") or []:
            r["name"], r["why"] = fix(r.get("name")), fix(r.get("why"))
        for k in ("unknowns", "steps"):
            out[k] = [t for t in (fix(x) for x in out.get(k) or []) if t]
        for f in out.get("findings") or []:
            f["what"] = fix(f.get("what"))
        for r in out.get("references") or []:
            r["why"] = fix(r.get("why"))
        return n

    def audit(self, shown: dict | None) -> dict:
        d: dict[str, Any] = {"guide_sha": kb_guide.GUIDE_SHA, "release": (self.release or {}).get("hash"), "searches_left": self.left}
        if shown:
            d |= {"references": len(shown.get("references") or []), "ids_removed": shown.get("kb_ids_removed", 0)}
        return d


def _release_info(row: KbRelease) -> dict:
    return {"hash": row.pack_hash[:12], "sources": kbrel.source_names(row)}


def prepare(s: Session, scope: str, m: Any, entries: list[dict], refs: list[str]) -> KbTurn | None:
    """이 차례에 `kb.search`를 모델에 보일 수 있으면 `KbTurn`, 아니면 None(`[kb]` 꺼짐·적용된 판 없음).
    `m`은 조사 자료(`investigate.Material`), `entries`는 이번에 보낼 대화 기록, `refs`는 지금까지 모델에게 보여 준 ref."""
    row = kbtools.release_for(s, scope)
    if row is None:
        return None
    c = kbconfig.current()
    given = 0
    for raw in s.scalars(select(LgInvestTurn.calls).where(LgInvestTurn.scope == scope)):
        given += sum(x.get("tool") == kbtools.TOOL and x.get("status") != "거절" for x in json.loads(raw or "[]"))
    pin = kbtools.pinned(s, scope)
    allowed = set()
    for h in entries:
        if h.get("role") != "model":
            allowed |= ids_in(h.get("text") or "")
    cards: dict[str, dict] = {}
    rows: dict[str, KbRelease | None] = {}
    for r in refs:
        item = m.items.get(r)
        if item is None or item.agent_view is None:
            continue
        allowed |= ids_in(item.agent_view)
        if item.tool_cd != kbtools.TOOL or not (item.section or "").startswith("kb@"):
            continue
        h = item.section.split("@", 1)[1]
        if h not in rows:
            rows[h] = s.scalars(select(KbRelease).where(KbRelease.pack_hash.like(h + "%"))).first() if _HASH12.fullmatch(h) else None
        rel = rows[h]
        doc_id = json.loads(item.agent_view).get("id")
        doc = s.scalars(select(KbDoc).where(KbDoc.pack_hash == rel.pack_hash, KbDoc.doc_id == doc_id)).first() if rel and doc_id else None
        if doc is None:
            continue
        src = next((x for x in kbrel.sources_of(rel) if isinstance(x, dict) and x.get("key") == doc.source), {})
        cards[r] = {"id": doc.doc_id, "title": doc.title, "source": src.get("name") or doc.source, "version": src.get("version"),
                    "url": doc.url, "release": rel.pack_hash[:12]}
    return KbTurn(_release_info(pin) if pin else None, max(0, c.max_searches - given), cards, frozenset(allowed))


def counts_meta(raw: Any) -> dict | None:
    """도구 결과의 `counts.kb`에서 조사 글에 쓸 것만(허브가 만든 값이지만 모양을 다시 본다)."""
    if not isinstance(raw, dict) or not isinstance(raw.get("hash"), str) or not _HASH12.fullmatch(raw["hash"]):
        return None
    out: dict[str, Any] = {"hash": raw["hash"], "sources": [x for x in (raw.get("sources") or [])[:8] if isinstance(x, str) and _SOURCE.fullmatch(x)]}
    if isinstance(raw.get("applied_at"), str) and _DAY.fullmatch(raw["applied_at"]):
        out["applied_at"] = raw["applied_at"]
    return out


def result_text(m: Any, call: dict, cap: int) -> tuple[str, list[str]]:
    """`kb.search` 결과의 조사 글: 머리 두 줄(허브가 늘 붙인다), 건수, 카드(점수 순). 6,000자 안이다."""
    cap = min(cap, kbtools.RESULT_CHARS)
    counts = dict(call.get("counts") or {})
    meta = counts.pop("kb", None)
    counts.pop("groups", None)
    head = "\n".join([*kb_guide.head_lines(meta), "건수: " + sanitize.escape_data(json.dumps(counts, ensure_ascii=False, separators=(",", ":")))])
    blocks, shown, cut = m.blocks(call.get("refs") or [], cap - len(head) - 100, newest=False)
    if cut:
        head += f"\n[잘림] 글자 상한 때문에 앞의 {len(blocks)}건만 싣고 {cut}건을 뺐다."
    return "\n".join([head, *(blocks or [kb_guide.NOT_FOUND])]), shown


# ---------------------------------------------------------------- 조사 기록·화면·메일: 허브가 저장한 결론의 값만 쓴다 (AI 16 4.5절, AI 17·18과 같은 길)

SECTION_TITLE = "[모델 의견] 참고한 자료"
_REF_KEYS = ("id", "title", "source", "version", "url", "release", "why")


def stored_view(s: Session, scope: str) -> dict | None:
    """허브가 저장한 결론(`lg_invest_turn.conclusion`)의 참고한 글. 에이전트가 올린 값은 읽지 않는다. 참고한 글이 없으면 None.
    `references`는 `id`·`title`·`source`·`version`·`url`·`release`(허브가 카드에서 붙인 값)와 `why`(모델의 말), `kb_release`는 쓴 판,
    `kb_ids_removed`는 지운 기법 번호 수."""
    from ..op.works import stored_conclusion

    stored = stored_conclusion(s, scope) or {}
    rows = stored.get("references")
    if not isinstance(rows, list):
        return None  # [kb]가 꺼진 조사(칸 자체가 없다)
    refs = []
    for x in rows[: kb_guide.MAX_REFERENCES]:
        if not isinstance(x, dict) or not isinstance(x.get("id"), str) or not isinstance(x.get("title"), str):
            continue
        r = {k: (x.get(k) if isinstance(x.get(k), str) else None) for k in _REF_KEYS}
        if r["url"] and not r["url"].startswith("https://"):
            r["url"] = None
        refs.append(r)
    rel, n = stored.get("kb_release"), stored.get("kb_ids_removed")
    n = n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 0
    if not refs and not n:
        return None
    # 참고한 글이 없어도 지운 기법 번호가 있으면 알린다(찾은 적 없는 번호를 쓰고 참고한 글은 적지 않은 경우)
    return {"references": refs, "kb_release": rel if isinstance(rel, dict) else None, "kb_ids_removed": n}


def section(view: dict | None) -> dict | None:
    """조사 기록 본문의 "참고한 자료" 구역. 제목과 번호만 싣고 링크·주소는 넣지 않는다(메일이 이 구역을 그대로 보낸다)."""
    if not view or not view["references"]:  # 본문 구역(메일)은 참고한 글이 있을 때만
        return None
    return {"title": SECTION_TITLE, "lines": [f"· {r['id']} {r['title']}" for r in view["references"]], "model": True}


def enforce_section(s: Session, scope: str, sections: list[dict]) -> list[dict]:
    """에이전트가 올린 본문의 "참고한 자료" 구역을 허브가 저장한 결론으로 바꾼다(에이전트가 쓴 글은 버린다).
    저장된 참고가 없으면 그 구역을 뺀다. 있는데 에이전트가 빠뜨렸으면 "[모델 의견] 원인" 뒤에 넣는다."""
    out = [x for x in sections if x.get("title") != SECTION_TITLE]
    mine = section(stored_view(s, scope))
    if mine is None:
        return out
    at = next((i + 1 for i, x in enumerate(out) if x.get("title") == "[모델 의견] 원인"), len(out))
    out.insert(at, mine)
    return out


def screen_fields(s: Session, scope: str) -> dict:
    """조사 상세 화면의 칸. 참고한 글이 없으면 빈 목록·None·0(칸을 그리지 않는다)."""
    v = stored_view(s, scope)
    return {"references": v["references"] if v else [], "kb_release": v["kb_release"] if v else None, "kb_ids_removed": v["kb_ids_removed"] if v else 0}
