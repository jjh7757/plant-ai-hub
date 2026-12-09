"""04 화면이 쓰는 코드도움: `ex_map`(연동 문서 종류, 04-02·04-04·04-05의 조회조건), `ex_form`(연동 양식, 04-01의 연동 양식 칸). 행의 키는 종류 이름을 따른다(화면 정의 규격 2.5절)."""

from __future__ import annotations

from sqlalchemy import select

from plant_common.screen.codehelp import HelpRequest, codehelp

from gw.modules.fm.services import form_list

from ..models import ExDocMap


@codehelp("ex_map", columns=[("ex_map_cd", "문서 종류 코드"), ("ex_map_nm", "문서 종류 이름")], value="ex_map_seq")
def map_help(h: HelpRequest) -> list[dict]:
    rows = h.session.scalars(select(ExDocMap).order_by(ExDocMap.sort_order, ExDocMap.map_seq)).all()
    if h.q:
        rows = [m for m in rows if h.q.lower() in m.doc_kind_cd.lower() or h.q in m.doc_kind_name]
    return [{"ex_map_seq": m.map_seq, "ex_map_cd": m.doc_kind_cd, "ex_map_nm": m.doc_kind_name} for m in rows[:h.limit]]


@codehelp("ex_form", columns=[("ex_form_cd", "양식코드"), ("ex_form_nm", "양식 이름")], value="ex_form_seq")
def form_help(h: HelpRequest) -> list[dict]:
    rows = form_list(kind="연동", use=None, session=h.session)  # 04 5.1절: 02 `form_list(kind='연동', use=None)`
    if h.q:
        rows = [f for f in rows if h.q in f["form_name"] or h.q.lower() in f["form_cd"].lower()]
    return [{"ex_form_seq": f["form_seq"], "ex_form_cd": f["form_cd"], "ex_form_nm": f["form_name"]} for f in rows[:h.limit]]
