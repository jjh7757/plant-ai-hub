"""02-05 부재관리의 대결자 코드도움 `al_delegate` (02 5.5절, 7.6절 "대결자 후보의 순서").

후보 순서는 `absence_candidates`가 정한다: 같은 부서의 서열 높은 순 → 위 부서 사슬의 부서장 → (결재관리자가 남의 부재를 다룰 때, 검색어가 있으면) 그 밖.
`help_ctx=["emp_seq"]`로 받은 원 결재자를 기준으로 한다. 원 결재자를 고르지 않았으면 빈 목록이다.
행의 키는 종류 이름을 따른다(`al_delegate_seq`·`al_delegate_no`·`al_delegate_nm`) — 화면 틀의 기본 채움 규칙(규격 2.5절).
"""

from __future__ import annotations

from plant_common.screen.codehelp import HelpRequest, codehelp

from ...og.services import emp_get, emp_of_user
from ...sy.services import in_group
from ..absence import absence_candidates
from ..screen_util import emp_no_of_seq, emp_seq_of_no


@codehelp("al_delegate", columns=[("al_delegate_no", "사번"), ("al_delegate_nm", "이름"), ("al_delegate_dept", "부서"),
                                  ("al_delegate_group", "구분")], value="al_delegate_seq")
def delegate_help(h: HelpRequest) -> list[dict]:
    s = h.session
    target = emp_no_of_seq(s, h.ctx.get("emp_seq"))
    if not target:
        return []
    me = emp_of_user(h.user.user_seq, session=s)
    others = target != me and in_group(h.user, "APPRADMIN", session=s)  # 자기 부재에는 결재관리자도 본인 규칙(5.5절 ②)
    rows = absence_candidates(target, for_admin=others, keyword=h.q if (others and len(h.q) >= 2) else None, session=s)
    if h.q and not others:
        rows = [r for r in rows if h.q in r["label"] or h.q in (r["dept_name"] or "")]
    out = []
    for r in rows[:h.limit]:
        out.append({"al_delegate_seq": emp_seq_of_no(s, r["emp_no"]), "al_delegate_no": r["emp_no"],
                    "al_delegate_nm": (emp_get(r["emp_no"], session=s) or {}).get("name"), "al_delegate_dept": r["dept_name"], "al_delegate_group": r["group"]})
    return out
