"""화면용 읽기 API: 아침 점검 결과(H03). IT-OPS(그리고 관리자 `hubadmin`)만.

| 주소 | 하는 일 |
|---|---|
| `GET /api/v1/bf/briefings?from=&to=` | 날짜별 브리핑 목록(최근 60) |
| `GET /api/v1/bf/briefings/{seq}` | 저장된 본문(`sections`, 가명 토큰 그대로)과 허브가 되돌린 본문(`shown`), 근거 항목(자료 보관함, 24시간 안) |

- 저장된 본문은 고치지 않는다. 사람에게 보일 때만 그 실행 범위의 대응표로 되돌린다(`services.reveal_sections`, 01 4.2절 ⑪).
  대응표가 지워진 뒤(24시간)에는 `shown`에도 토큰이 그대로 남는다.
- 근거 항목은 에이전트에게 준 값(`agent_view`)을 같은 방식으로 되돌려 보인다. 제외된 항목의 원값은 보이지 않는다(건수와 사유만).
- 날짜는 **실제 날짜**로 보인다. 시연에서는 허브 시계가 날짜를 옮겨(`HUB_DEMO_TODAY`) `brief_date`·`created_at`이 옮긴 날짜로 저장되지만
  (대시보드의 "오늘" 판단, 다음 실행의 since가 그 값을 쓴다) 화면에 낼 때만 `clock.to_real`로 옮긴 폭을 뺀다. 기간 필터(`from`·`to`)는
  실제 날짜로 받아 `clock.from_real`로 바꿔 조회한다. 근거 항목의 시각과 값 안의 날짜도 같은 규칙이다. 저장된 본문(`sections`)은
  에이전트가 이미 실제 날짜로 썼으므로 바꾸지 않는다. 옮기지 않았으면 모두 그대로다.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Invalid, NotFound
from plant_common.web import Principal, SessionAuth

from ..sy.deps import require_groups
from ..sy.services import IT_OPS
from .models import BfBriefing
from .services import reveal_sections, scope_of

GRADE_NAME = {1: "공개", 2: "사내", 3: "대외비", 4: "통제기술"}
ORIGIN_NAME = {1: "자사", 2: "발주처 제공", 3: "라이선서 제공"}


def _iso(v) -> str | None:
    return v.isoformat(timespec="seconds") if v else None


def _real_iso(v) -> str | None:
    """보여 줄 시각: 옮긴 폭을 뺀 실제 시각."""
    return _iso(clock.to_real(v))


def _real_day(v: date) -> str:
    return clock.to_real(v).isoformat()


def _json(raw: str | None, default: Any) -> Any:
    try:
        return json.loads(raw) if raw else default
    except ValueError:
        return default


def _date(v: str | None, name: str) -> date | None:
    if not v:
        return None
    try:
        return date.fromisoformat(v)
    except ValueError:
        raise Invalid(f"{name}는 YYYY-MM-DD입니다.") from None


def evidence_items(s, b: BfBriefing) -> list[dict]:
    return evidence_rows(s, _json(b.refs, []), scope_of(b), real_dates=True)


def evidence_rows(s, refs: list[str], scope: str, *, real_dates: bool = False) -> list[dict]:
    """근거 참조 → 화면에 보일 항목. 브리핑(H03)과 경보 조사(H15)가 같이 쓴다.

    `real_dates`(아침 점검만): 항목의 시각과 값 안의 날짜를 실제 날짜로 바꿔 보인다. 경보 조사는 지금처럼 옮긴 날짜 그대로다.
    """
    iso = _real_iso if real_dates else _iso
    from ..tl.models import TlItem

    if not refs:
        return []
    now = clock.now()
    rows = {x.ref: x for x in s.scalars(select(TlItem).where(TlItem.ref.in_(refs), TlItem.scope == scope))}
    out = []
    for ref in refs:
        it = rows.get(ref)
        if it is None:  # AU.BODY.PURGE가 24시간 지난 항목을 지웠다
            out.append({"ref": ref, "available": False})
            continue
        live = it.expires_at >= now
        view = _json(it.agent_view, None) if live else None
        if view is not None:
            view, _ = reveal_sections(s, scope, view)
            if real_dates:
                view = clock.real_values(view)
        out.append({"ref": ref, "available": live, "tool_cd": it.tool_cd, "source_system": it.source_system,
                    "section": it.section, "route": it.route, "exclude_reason": it.exclude_reason,
                    "grade": it.grade, "grade_name": GRADE_NAME.get(it.grade), "origin": it.origin,
                    "origin_name": ORIGIN_NAME.get(it.origin), "suspect": bool(it.suspect),
                    "created_at": iso(it.created_at), "expires_at": iso(it.expires_at), "value": view})
    return out


def _title(s, b: BfBriefing) -> str | None:
    sections = _json(b.body, [])
    head = sections[0] if sections and isinstance(sections[0], dict) else {}
    shown, _ = reveal_sections(s, scope_of(b), str(head.get("title") or ""))
    return shown or None


def build_bf_screen_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(tags=["bf-screen"])
    itops = require_groups(sa, IT_OPS)

    @r.get("/api/v1/bf/briefings", summary="아침 점검 결과 목록 (H03)")
    def briefings(date_from: str | None = Query(default=None, alias="from"), date_to: str | None = Query(default=None, alias="to"),
                  p: Principal = Depends(itops)):
        d1, d2 = clock.from_real(_date(date_from, "from")), clock.from_real(_date(date_to, "to"))  # 화면은 실제 날짜로 고른다
        with database.session() as s:
            q = select(BfBriefing).order_by(BfBriefing.brief_date.desc(), BfBriefing.briefing_seq.desc()).limit(60)
            if d1:
                q = q.where(BfBriefing.brief_date >= d1)
            if d2:
                q = q.where(BfBriefing.brief_date <= d2)
            return {"briefings": [{"briefing_seq": b.briefing_seq, "brief_date": _real_day(b.brief_date), "run_id": b.run_id,
                                   "agent_cd": b.agent_cd, "title": _title(s, b), "model_used": bool(b.model_used),
                                   "send_result": b.send_result, "ref_count": len(_json(b.refs, [])),
                                   "created_at": _real_iso(b.created_at)} for b in s.scalars(q)]}

    @r.get("/api/v1/bf/briefings/{briefing_seq}", summary="아침 점검 결과 상세 (H03)")
    def briefing(briefing_seq: int, p: Principal = Depends(itops)):
        with database.session() as s:
            b = s.get(BfBriefing, briefing_seq)
            if b is None:
                raise NotFound("브리핑이 없습니다.")
            sections = _json(b.body, [])
            shown, n = reveal_sections(s, scope_of(b), sections)
            note_shown = reveal_sections(s, scope_of(b), b.model_note)[0] if b.model_note else None
            return {"briefing_seq": b.briefing_seq, "brief_date": _real_day(b.brief_date), "run_id": b.run_id,
                    "agent_cd": b.agent_cd, "created_at": _real_iso(b.created_at),
                    # 저장된 본문(가명 토큰 그대로)과 허브가 되돌린 본문을 함께 준다. 화면은 되돌린 쪽을 먼저 보인다
                    "sections": sections, "shown": shown, "revealed_tokens": n,
                    "model_used": bool(b.model_used), "model_note": b.model_note, "model_note_shown": note_shown,
                    "recipients": _json(b.recipients, []), "send_result": b.send_result,
                    "evidence": evidence_items(s, b), "shifted_days": clock.shifted_days()}

    return r
