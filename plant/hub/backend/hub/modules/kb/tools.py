"""조회 도구 `kb.search` (AI 16 4.2절). 공개 보안 지식과 제품 문서의 카드를 글자 검색(BM25)으로 찾는다.

- 경보 에이전트의 열린 조사 건에서, **모델이 고른 조회(`call_id`)로만** 쓴다. 찾을지·무엇을 찾을지는 모델이 정한다(4.1절):
  에이전트가 스스로 부르면 409 `kb_model_only`.
- 보이는 조건: `[kb] enabled`, 적용된 판이 있음(또는 이 조사가 이미 쓴 판). 아니면 409 `kb_unavailable`.
- 판: 조사 한 건은 **처음 찾은 판을 끝까지** 쓴다. 처음 검색의 결과 건수(`counts.kb.hash`, `lg_invest_turn`에 남는다)를 따른다.
- 한도: 조사 한 건에 `[kb] max_searches`(4)번(5번째는 409 `kb_limit`. 모델에게는 허브가 먼저 `too_many_searches`로 돌려준다),
  결과 카드 `[kb] top_k`(5)장, 결과 하나 6,000자(카드 본문을 줄여 맞춘다).
- 등급 공개(1), 출처 자사(1)(경로 규칙상. 실제 출처는 `source`에 적는다). `text`는 자유글이라 다른 기록과 같은 가림·의심 검사를 거치고,
  나머지 칸(번호·제목·원본·판)은 운영 칸이다. 원문 주소는 모델에 보내지 않는다(결론의 참고한 글에 허브가 붙인다).
- 찾지 못하면 카드 없이 돌려준다(오류가 아니다). 조사 글에는 "관련 글을 찾지 못함"이 붙는다.
"""

from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.errors import Conflict, Forbidden

from ..ag.services import MODE_ALERT
from ..lg import sanitize
from ..lg.models import LgInvestTurn
from ..tl.route import KIND_FREE, KIND_OPS, Shaper
from ..tl.tools import ToolContext, _result
from . import config as kbconfig
from . import release as kbrel
from .models import KbRelease

TOOL = "kb.search"
GRADE_PUBLIC, ORIGIN_OWN = 1, 1
RESULT_CHARS = 6000  # 결과 하나(머리 두 줄과 건수 포함)
BUDGET = 5300  # 카드 글에 쓰는 몫(머리·건수·자료 표지의 몫을 뺀 것)
WRAP = 160  # 카드 하나의 자료 표지·ref·등급 칸 몫(어림)
KINDS = {"id": KIND_OPS, "title": KIND_OPS, "source": KIND_OPS, "version": KIND_OPS, "redirected_from": KIND_OPS, "text": KIND_FREE}
USED = ("실행중", "완료", "오류")  # 에이전트에게 준 검색(모델에 `거절`로 돌려준 것은 세지 않는다)


def calls_of(s: Session, scope: str, tool: str = TOOL) -> list[dict]:
    """이 조사에서 모델이 고른 `tool`(기본 `kb.search`) 조회(차례 순)."""
    out = []
    for raw in s.scalars(select(LgInvestTurn.calls).where(LgInvestTurn.scope == scope).order_by(LgInvestTurn.turn_no)):
        out += [c for c in json.loads(raw or "[]") if c.get("tool") == tool]
    return out


def pinned(s: Session, scope: str) -> KbRelease | None:
    """이 조사가 처음 찾은 판."""
    for c in calls_of(s, scope):
        h = ((c.get("counts") or {}).get("kb") or {}).get("hash")
        if isinstance(h, str) and h:
            return s.scalars(select(KbRelease).where(KbRelease.pack_hash.like(h + "%"))).first()
    return None


def release_for(s: Session, scope: str) -> KbRelease | None:
    """이 조사가 쓸 판: 처음 찾은 판, 아직 찾지 않았으면 지금 적용된 판. `[kb]`가 꺼져 있으면 없다."""
    if not kbconfig.current().enabled:
        return None
    return pinned(s, scope) or kbrel.active(s)


def meta(row: KbRelease) -> dict:
    """결과의 `counts.kb`. 조사 글(`invest.result_text`)이 이것으로 머리 두 줄을 붙이고, 판 고정이 `hash`를 따른다."""
    return {"hash": row.pack_hash[:12], "sources": kbrel.source_names(row),
            "applied_at": row.applied_at.strftime("%Y-%m-%d") if row.applied_at else None}


def _fit(items: list[dict]) -> list[dict]:
    """카드 본문을 줄여 결과 하나가 6,000자 안에 들게 한다. 가장 긴 본문부터 낱말 경계에서 줄이고 `…`를 붙인다."""
    size = lambda i: len(json.dumps(i, ensure_ascii=False, separators=(",", ":"))) + WRAP  # noqa: E731
    while sum(size(i) for i in items) > BUDGET:
        i = max(items, key=lambda x: len(x["text"]))
        if len(i["text"]) <= 80:
            break
        cut = i["text"][: int(len(i["text"]) * 0.85)]
        i["text"] = (cut.rsplit(" ", 1)[0] if " " in cut[-40:] else cut).rstrip() + "…"
    return items


def kb_search(ctx: ToolContext, args: dict) -> dict:
    if ctx.auth.run_mode != MODE_ALERT:
        raise Forbidden("지식 검색은 경보 에이전트의 열린 조사 건에서만 씁니다.", code="run_not_open")
    c = kbconfig.current()
    row = release_for(ctx.s, ctx.scope)
    if row is None:
        raise Conflict("쓸 수 있는 지식 자료가 없습니다(꺼져 있거나 적용된 판이 없습니다). 건너뛰십시오.", code="kb_unavailable")
    calls = calls_of(ctx.s, ctx.scope)
    if not any(x.get("status") == "실행중" for x in calls):
        raise Conflict("kb.search는 모델이 고른 조회(call_id)로만 씁니다.", code="kb_model_only")
    if sum(x.get("status") in USED for x in calls) > c.max_searches:
        raise Conflict(f"이 조사의 지식 검색 횟수({c.max_searches}번)를 다 썼습니다.", code="kb_limit")
    query = sanitize.normalize(str(args["query"]))
    index, _ = kbrel.index_for(ctx.s, row)
    names = {x.get("key"): x.get("name") for x in kbrel.sources_of(row) if isinstance(x, dict)}
    found = index.search(query, area=args.get("area"), top_k=c.top_k, min_score=c.min_score)
    items = _fit([{k: v for k, v in {"id": f["id"], "title": f["title"], "source": names.get(f["source"]) or f["source"], "version": f["version"],
                                     "text": f["text"],
                                     "redirected_from": f.get("redirected_from")}.items() if v not in (None, "")} for f in found])
    sh = Shaper(ctx.s, scope=ctx.scope, agent_cd=ctx.auth.agent_cd, tool_cd=ctx.tool_cd)
    shaped = [v for it in items if (v := sh.shape(it, KINDS, grade=GRADE_PUBLIC, origin=ORIGIN_OWN, source_system="hub",
                                                  section=f"kb@{row.pack_hash[:12]}")) is not None]
    return _result(sh, shaped, kb=meta(row), matched=len(found), shown=len(shaped))


def run(ctx: ToolContext, args: dict) -> dict:
    return kb_search(ctx, args)
