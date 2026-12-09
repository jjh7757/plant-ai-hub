"""코드도움 `user`(사용자 선택 창의 자료, 01 5.0절). 열 `이름 / 직급 / 부서`. 칸: `user_seq`, `user_no`(사번), `user_nm`, `user_label`(이름 + 협력업체면 소속업체).

- 기본은 재직이고 계정이 `사용`인 사람만. 시스템 계정(`pmsadmin`·`SYSTEM`)은 사람이 아니라 내지 않는다.
- `ctx.include_partner`가 참이면 협력업체도 낸다(이름 뒤에 소속업체). 아니면 내부 사용자만.
- `ctx.dept_seq`로 부서를 거른다(`ctx.include_sub`가 참이면 하위 부서까지, 7.3절).
- 이름·사번·부서 이름으로 찾는다.
- **협력업체 계정이 부르면 빈 목록이다**(8.5절 취지: 자기 프로젝트 밖 사람이 새지 않게 전체 목록은 내부 사용자에게만 준다).
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.codes import code, code_name
from plant_common.screen import HelpRequest, codehelp

from ..models import SyDept, SyUser
from ..org import dept_tree_down


@codehelp("user", columns=[("user_label", "이름"), ("grade_nm", "직급"), ("dept_nm", "부서")], value="user_seq")
def user_help(h: HelpRequest) -> list[dict]:
    if getattr(h.user, "is_ext", False):
        return []
    s = h.session
    kinds = [code("1005", "내부", session=s)]
    if h.ctx.get("include_partner"):
        kinds.append(code("1005", "협력업체", session=s))
    q = (select(SyUser, SyDept.dept_name).outerjoin(SyDept, SyDept.dept_seq == SyUser.dept_seq)
         .where(SyUser.is_deleted == False, SyUser.acct_status_cd == code("1006", "사용", session=s),  # noqa: E712
                SyUser.emp_status_cd == code("1001", "재직", session=s), SyUser.user_kind_cd.in_(kinds))
         .order_by(SyUser.user_name, SyUser.login_id))
    dept = h.ctx.get("dept_seq")
    if dept:
        depts = dept_tree_down(s, int(dept)) if h.ctx.get("include_sub") else {int(dept)}
        q = q.where(SyUser.dept_seq.in_(depts))
    if h.q:
        q = q.where(or_(SyUser.user_name.contains(h.q), SyUser.login_id.contains(h.q), SyUser.emp_no.contains(h.q),
                        SyDept.dept_name.contains(h.q)))
    out = []
    for u, dept_name in s.execute(q.limit(h.limit)).all():
        label = f"{u.user_name} ({u.partner_name})" if u.partner_name else u.user_name
        out.append({"user_seq": u.user_seq, "user_no": u.login_id, "user_nm": u.user_name, "user_label": label,
                    "grade_nm": code_name(u.grade_cd, session=s), "dept_nm": dept_name, "dept_seq": u.dept_seq,
                    "partner_name": u.partner_name, "user_kind_nm": code_name(u.user_kind_cd, session=s)})
    return out
