"""사용자 리스트 자료 (PMS 06 5.3절 06-09). 01의 사용자·부서(`sy_user`·`sy_dept`)를 읽고 02 `pj_team`·`wb_task_assign`, 03의 작업 상태(`wb_task.status_cd`),
이 모듈의 `rs_labor`를 붙인다. 실시간이다.

붙이는 숫자는 **조회자가 볼 수 있는 프로젝트만** 센다(7.12절: 카드·차트의 숫자도 볼 수 있는 프로젝트만 센다). 사람 목록 자체는 01의 사용자 정보라 가리지 않는다.
- `project_cnt`: 활성 팀 구성원으로 든 프로젝트 수(`pj_team.is_active`).
- `open_task_cnt`: 그 사람에게 배정된 말단 작업 가운데 완료가 아닌 것, `delay_task_cnt`: 그중 상태 `지연`.
- `mh_month`: 이번 달 실적공수(`rs_mh_by`, 취소 제외). 기간은 이번 달 1일 ~ 말일.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name

from .assign import default_period, norm_basis

KIND_ALL, KIND_INTERNAL, KIND_PARTNER = "전체", "사내", "협력업체"
STATUS_ALL = "전체"


def user_list(s: Session, *, viewer_user_seq: int, dept_seq: int | None = None, org_basis: str = "현재", name: str | None = None,
              kind: str | None = None, status: str | None = "재직", today: date | None = None) -> list[dict[str, Any]]:
    """사용자 한 줄씩. 부서(`dept_seq`)를 주면 01 `users_in_dept`(하위 포함)로 고른다(`당시` = 오늘 날짜의 소속 이력, `현재` = 현재 부서 트리).
    `kind` `사내`·`협력업체`·`전체`, `status` 재직구분 이름(`재직`·`휴직`·`퇴직`) 또는 `전체`. 시스템 계정(`사용자구분` 시스템)과 삭제 표시된 사용자는 뺀다.
    줄 = `{user_seq, user_name, emp_no, dept_seq, dept_name, grade_name, kind_name(사내/협력업체), partner_name, status_name, email, last_login_at,
    project_cnt, open_task_cnt, delay_task_cnt, mh_month}`."""
    from ..pj.models import PjTeam, WbTask, WbTaskAssign
    from ..sy.access import visible_projects
    from ..sy.models import SyDept, SyUser
    from ..sy.org import users_in_dept
    from . import services as rp

    day = today or clock.today()
    basis = norm_basis(org_basis)
    q = select(SyUser).where(SyUser.is_deleted == False, SyUser.user_kind_cd != code("1005", "시스템", session=s))  # noqa: E712
    if dept_seq is not None:
        ids = users_in_dept(s, dept_seq, include_sub=True, d=day if basis == "당시" else None)
        q = q.where(SyUser.user_seq.in_(ids or [-1]))
    if kind in (KIND_INTERNAL, KIND_PARTNER):
        q = q.where(SyUser.user_kind_cd == code("1005", "내부" if kind == KIND_INTERNAL else "협력업체", session=s))
    if status and status != STATUS_ALL:
        q = q.where(SyUser.emp_status_cd == code("1001", status, session=s))
    if name:
        q = q.where(SyUser.user_name.contains(name.strip()))
    users = list(s.scalars(q.order_by(SyUser.user_name, SyUser.user_seq)))
    if not users:
        return []
    ids = [u.user_seq for u in users]
    visible = list(s.scalars(visible_projects(s, viewer_user_seq)))
    teams: dict[int, int] = defaultdict(int)
    open_cnt: dict[int, int] = defaultdict(int)
    delay_cnt: dict[int, int] = defaultdict(int)
    mh: dict[Any, float] = {}
    if visible:
        for u, _p in s.execute(select(PjTeam.user_seq, PjTeam.pjt_seq).where(PjTeam.user_seq.in_(ids), PjTeam.pjt_seq.in_(visible), PjTeam.is_active == True)):  # noqa: E712
            teams[u] += 1
        done_cd, delay_cd = code("3010", "완료", session=s), code("3010", "지연", session=s)
        for u, st, rate in s.execute(select(WbTaskAssign.user_seq, WbTask.status_cd, WbTask.done_rate).join(WbTask, WbTask.task_seq == WbTaskAssign.task_seq)
                                     .where(WbTaskAssign.user_seq.in_(ids), WbTask.pjt_seq.in_(visible), WbTask.is_leaf == True)):  # noqa: E712
            if st == done_cd or (rate is not None and rate >= 100):
                continue
            open_cnt[u] += 1
            delay_cnt[u] += st == delay_cd
        lo, hi = default_period(day)
        mh = {r["key"]: r["mh"] for r in rp.rs_mh_by(s, pjt_seqs=visible, user_seqs=ids, date_from=lo, date_to=hi, group_by="사람")}
    depts = {d.dept_seq: d.dept_name for d in s.scalars(select(SyDept))}
    return [{"user_seq": u.user_seq, "user_name": u.user_name, "emp_no": u.emp_no, "dept_seq": u.dept_seq, "dept_name": depts.get(u.dept_seq),
             "grade_name": code_name(u.grade_cd, session=s) if u.grade_cd else None,
             "kind_name": KIND_PARTNER if code_name(u.user_kind_cd, session=s) == "협력업체" else KIND_INTERNAL, "partner_name": u.partner_name,
             "status_name": code_name(u.emp_status_cd, session=s), "email": u.email, "last_login_at": u.last_login_at, "project_cnt": teams[u.user_seq],
             "open_task_cnt": open_cnt[u.user_seq], "delay_task_cnt": delay_cnt[u.user_seq], "mh_month": mh.get(u.user_seq, 0.0)} for u in users]
