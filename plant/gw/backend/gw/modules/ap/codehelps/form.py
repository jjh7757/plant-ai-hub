"""03-11 결재진행조회의 양식 조건이 쓰는 코드도움 (종류 `ap_form`). 행의 키는 종류 이름을 따른다(화면 정의 규격 2.5절)."""

from __future__ import annotations

from plant_common.screen.codehelp import HelpRequest, codehelp

from gw.modules.fm.services import form_list


@codehelp("ap_form", columns=[("ap_form_cd", "양식코드"), ("ap_form_nm", "양식 이름")], value="ap_form_seq")
def form_help(h: HelpRequest) -> list[dict]:
    rows = form_list(session=h.session)
    if h.q:
        rows = [f for f in rows if h.q in f["form_name"] or h.q.lower() in f["form_cd"].lower()]
    return [{"ap_form_seq": f["form_seq"], "ap_form_cd": f["form_cd"], "ap_form_nm": f["form_name"]} for f in rows[:h.limit]]
