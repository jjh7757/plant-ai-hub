"""조직 계산 (설계서 01 7.3절 부서 트리, 7.7절 조직 이력, 9.5절 제공 처리).

| 처리 | 설명 |
|---|---|
| `dept_name_at(s, dept_seq, d)` | 그 날의 부서명(부서 이력) |
| `dept_path_at(s, dept_seq, d)` | 그 날의 이력으로 상위를 따라 올라간 경로. 맨 위 부서부터 자기 부서까지 `DeptNode` 목록 |
| `dept_current(s, dept_seq)` | 종료 부서면 후속 부서를 따라가 처음 만나는 사용 중 부서(후속이 끊기면 마지막으로 닿은 부서) |
| `dept_rollup(s, dept_seq, basis, d)` | 기준 `당시` → `dept_path_at(dept, d)`, `현재` → `dept_current(dept)`의 현재 경로 |
| `users_in_dept(s, dept_seq, include_sub, d)` | 그 날(기본 오늘) 그 부서(하위 포함)에 속한 `user_seq` |
| `dept_tree(s, dept_seq)` | 자기 부서 + 하위 부서 전부(종료 부서 포함) + 후속 부서로 지정된 종료 부서(7.3절) |

- 요청마다 DB에서 읽는다(부서 수십 개라 메모리에 두지 않는다. 7.3절의 "메모리에 둔다"를 구현 12절에서 바꿨다).
- 부서 이력이 그 날을 덮지 않으면(첫 이력보다 이른 날) 가장 이른 이력을 쓴다. 이력이 하나도 없으면 현재 값을 쓴다.
- 상위 부서 고리·후속 부서 고리가 있어도 무한히 돌지 않는다(방문한 부서는 다시 따라가지 않는다).
"""

from __future__ import annotations

from datetime import date
from typing import NamedTuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock

from .models import SyDept, SyDeptHist, SyUser, SyUserHist

OPEN_END = date(9999, 12, 31)
FIRST_DAY = date(2000, 1, 1)  # 처음 받은 이력 줄의 시작일(그 이전 조직은 알 수 없어 "처음부터"로 본다)
BASIS_THEN, BASIS_NOW = "당시", "현재"


class DeptNode(NamedTuple):
    dept_seq: int
    dept_name: str


def path_text(path: list[DeptNode], sep: str = " > ") -> str:
    """경로를 `생산본부 > 용접팀` 글로."""
    return sep.join(n.dept_name for n in path)


# ---------------------------------------------------------------- 그 날의 이력


def _hist_at(s: Session, dept_seq: int, d: date) -> SyDeptHist | None:
    row = s.scalars(select(SyDeptHist).where(SyDeptHist.dept_seq == dept_seq, SyDeptHist.valid_from <= d,
                                             SyDeptHist.valid_to >= d)
                    .order_by(SyDeptHist.valid_from.desc()).limit(1)).first()
    if row is not None:
        return row
    # 첫 이력보다 이른 날: 가장 이른 이력(알려진 가장 오래된 모습)
    return s.scalars(select(SyDeptHist).where(SyDeptHist.dept_seq == dept_seq)
                     .order_by(SyDeptHist.valid_from).limit(1)).first()


def dept_name_at(s: Session, dept_seq: int, d: date | None = None) -> str | None:
    """그 날의 부서명. 부서가 없으면 None."""
    day = d or clock.today()
    h = _hist_at(s, dept_seq, day)
    if h is not None:
        return h.dept_name
    dept = s.get(SyDept, dept_seq)
    return dept.dept_name if dept is not None else None


def _up_at(s: Session, dept_seq: int, d: date) -> int | None:
    h = _hist_at(s, dept_seq, d)
    if h is not None:
        return h.up_dept_seq
    dept = s.get(SyDept, dept_seq)
    return dept.up_dept_seq if dept is not None else None


def dept_path_at(s: Session, dept_seq: int, d: date | None = None) -> list[DeptNode]:
    """그 날의 이력으로 상위를 따라 올라간 경로(맨 위 부서 → 자기 부서)."""
    day = d or clock.today()
    chain: list[DeptNode] = []
    seen: set[int] = set()
    cur: int | None = dept_seq
    while cur is not None and cur not in seen:
        seen.add(cur)
        name = dept_name_at(s, cur, day)
        if name is None:
            break
        chain.append(DeptNode(cur, name))
        cur = _up_at(s, cur, day)
    chain.reverse()
    return chain


# ---------------------------------------------------------------- 현재 조직


def dept_current(s: Session, dept_seq: int) -> int:
    """종료 부서면 `succ_dept_seq`를 따라가 처음 만나는 사용 중 부서. 후속이 없으면(또는 끊기면) 마지막으로 닿은 부서."""
    seen: set[int] = set()
    cur = dept_seq
    while cur not in seen:
        seen.add(cur)
        dept = s.get(SyDept, cur)
        if dept is None or dept.use_yn or dept.succ_dept_seq is None:
            return cur
        cur = dept.succ_dept_seq
    return cur  # 고리(저장 때 막지만 방어)


def _path_now(s: Session, dept_seq: int) -> list[DeptNode]:
    """현재 이름·현재 상위(`sy_dept`)로 만든 경로."""
    chain: list[DeptNode] = []
    seen: set[int] = set()
    cur: int | None = dept_seq
    while cur is not None and cur not in seen:
        seen.add(cur)
        dept = s.get(SyDept, cur)
        if dept is None:
            break
        chain.append(DeptNode(cur, dept.dept_name))
        cur = dept.up_dept_seq
    chain.reverse()
    return chain


def dept_rollup(s: Session, dept_seq: int, basis: str = BASIS_NOW, d: date | None = None) -> list[DeptNode]:
    """부서를 조직 기준으로 묶는 경로. `당시` → 그 날의 이력 경로, `현재` → 후속 부서를 따라간 현재 부서의 현재 경로."""
    b = (basis or "").replace("조직", "").strip()
    if b == BASIS_THEN:
        return dept_path_at(s, dept_seq, d)
    if b == BASIS_NOW:
        return _path_now(s, dept_current(s, dept_seq))
    raise ValueError(f"조직 기준은 '{BASIS_THEN}'이나 '{BASIS_NOW}'입니다: {basis}")


def would_cycle(s: Session, dept_seq: int, succ_seq: int) -> bool:
    """`dept_seq`의 후속 부서를 `succ_seq`로 정하면 후속 고리(자기 자신 포함)가 생기는가(5.5절 규칙 1)."""
    seen: set[int] = set()
    cur: int | None = succ_seq
    while cur is not None and cur not in seen:
        if cur == dept_seq:
            return True
        seen.add(cur)
        dept = s.get(SyDept, cur)
        cur = dept.succ_dept_seq if dept is not None else None
    return False


# ---------------------------------------------------------------- 트리와 구성원


def _children_now(s: Session) -> dict[int, list[int]]:
    kids: dict[int, list[int]] = {}
    for seq, up in s.execute(select(SyDept.dept_seq, SyDept.up_dept_seq)):
        if up is not None:
            kids.setdefault(up, []).append(seq)
    return kids


def dept_tree(s: Session, dept_seq: int) -> set[int]:
    """부서 트리(7.3절): 자기 부서 + 하위 부서 전부(종료 부서 포함). 후속 부서가 이 트리 안의 부서인 종료 부서도 든다."""
    kids = _children_now(s)
    succ_of: dict[int, list[int]] = {}
    for seq, succ in s.execute(select(SyDept.dept_seq, SyDept.succ_dept_seq).where(
            SyDept.use_yn == False, SyDept.succ_dept_seq.is_not(None))):  # noqa: E712
        succ_of.setdefault(succ, []).append(seq)
    out: set[int] = set()
    stack = [dept_seq]
    while stack:
        cur = stack.pop()
        if cur in out:
            continue
        out.add(cur)
        stack.extend(kids.get(cur, []))
        stack.extend(succ_of.get(cur, []))
    return out


def _tree_at(s: Session, dept_seq: int, d: date) -> set[int]:
    """그 날의 상위 관계로 만든 하위 부서 집합(자기 포함)."""
    rows = s.scalars(select(SyDeptHist).where(SyDeptHist.valid_from <= d, SyDeptHist.valid_to >= d)).all()
    kids: dict[int, list[int]] = {}
    for h in rows:
        if h.up_dept_seq is not None:
            kids.setdefault(h.up_dept_seq, []).append(h.dept_seq)
    out: set[int] = set()
    stack = [dept_seq]
    while stack:
        cur = stack.pop()
        if cur in out:
            continue
        out.add(cur)
        stack.extend(kids.get(cur, []))
    return out


def users_in_dept(s: Session, dept_seq: int, include_sub: bool = False, d: date | None = None) -> list[int]:
    """그 날(기본 오늘) 그 부서에 속한 사용자의 `user_seq`(소속 이력 기준). 삭제 표시된 사용자는 뺀다.
    재직·계정 상태 거르기는 부르는 쪽이 한다(지난 날을 보면 지금은 퇴직한 사람도 그때는 있었다)."""
    day = d or clock.today()
    depts = (_tree_at(s, dept_seq, day) if d is not None else dept_tree_down(s, dept_seq)) if include_sub else {dept_seq}
    return list(s.scalars(
        select(SyUser.user_seq).join(SyUserHist, SyUserHist.user_seq == SyUser.user_seq)
        .where(SyUserHist.valid_from <= day, SyUserHist.valid_to >= day, SyUserHist.dept_seq.in_(depts),
               SyUser.is_deleted == False)  # noqa: E712
        .order_by(SyUser.user_seq)))


def dept_tree_down(s: Session, dept_seq: int) -> set[int]:
    """현재 하위 부서 집합(자기 포함, 후속 관계는 따르지 않는다)."""
    kids = _children_now(s)
    out: set[int] = set()
    stack = [dept_seq]
    while stack:
        cur = stack.pop()
        if cur in out:
            continue
        out.add(cur)
        stack.extend(kids.get(cur, []))
    return out
