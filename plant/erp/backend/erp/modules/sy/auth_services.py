"""사용자·권한 화면 묶음(ERP 01 5.12~5.25절)이 함께 쓰는 도우미.

`sy/services.py`·`sy/login.py`는 고치지 않고, 이 묶음에만 필요한 처리를 여기 둔다.
"""

from __future__ import annotations

import json
import secrets
import string

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import mail
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden
from plant_common.screen import ScreenContext

from ..da.models import DaDept
from ..hr.models import HrEmp
from .login import policy_of, set_password
from .models import SyCompany, SyUser, SyUserGroup, SyUserGroupMember
from .services import ADMIN_GROUP, login_policy

SPECIALS = "!@#$%^&*()-_=+"
SECRET_WORDS = ("pw", "password", "hash", "secret", "token")


# ---------------------------------------------------------------- 권한

def require_admin(ctx: ScreenContext, what: str = "사용자·그룹·권한을 바꾸는 일") -> None:
    """ERP 01 8.1절: 사용자·그룹·권한을 바꾸는 일은 Administrator만 한다.

    seed가 그룹 예외로 화면을 막아 두지만, 예외 권한을 잘못 주어도 서버가 한 번 더 거절한다."""
    if not ctx.user.is_admin:
        raise Forbidden(f"{what}은(는) Administrator만 할 수 있습니다.")


def admin_group(s: Session) -> SyUserGroup:
    return s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == ADMIN_GROUP)).one()


def member_count(s: Session, group_seq: int) -> int:
    return int(s.scalar(select(func.count()).select_from(SyUserGroupMember)
                        .where(SyUserGroupMember.group_seq == group_seq)) or 0)


def is_admin_member(s: Session, user_seq: int) -> bool:
    return s.get(SyUserGroupMember, (admin_group(s).group_seq, user_seq)) is not None


def ensure_admin_remains(s: Session, user_seq: int, why: str) -> None:
    """Administrator 구성원은 한 명 이상 남아야 한다(5.14절). 이 사용자를 빼거나 쓸 수 없게 하면 0명이 되는지 본다.

    쓸 수 없는 계정(삭제 표시·로그인 불가 상태)은 구성원 수에 세지 않는다. 로그인할 수 없는 관리자만 남으면
    아무도 권한을 고칠 수 없기 때문이다."""
    ag = admin_group(s)
    if s.get(SyUserGroupMember, (ag.group_seq, user_seq)) is None:
        return
    from .login import status_blocks_login

    others = 0
    for m in s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.group_seq == ag.group_seq)):
        if m.user_seq == user_seq:
            continue
        u = s.get(SyUser, m.user_seq)
        if u is not None and not u.is_deleted and status_blocks_login(u) is None:
            others += 1
    if others == 0:
        raise Conflict(f"{why} Administrator 그룹에는 로그인할 수 있는 구성원이 한 명 이상 남아야 합니다.")


# ---------------------------------------------------------------- 표시용 채움

def fill_user(s: Session, rows: list[dict], field: str = "user_seq") -> list[dict]:
    """`user_seq` 칸에서 `user_id`, `user_nm`(사원 성명), `dept_nm`을 채운다."""
    ids = {r.get(field) for r in rows if r.get(field) is not None}
    found: dict[int, tuple] = {}
    if ids:
        q = (select(SyUser.user_seq, SyUser.user_id, HrEmp.emp_name, DaDept.dept_name)
             .join(HrEmp, HrEmp.emp_seq == SyUser.emp_seq, isouter=True)
             .join(DaDept, DaDept.dept_seq == HrEmp.dept_seq, isouter=True)
             .where(SyUser.user_seq.in_(ids)))
        for seq, uid, nm, dn in s.execute(q):
            found[seq] = (uid, nm or uid, dn)
    for r in rows:
        uid, nm, dn = found.get(r.get(field), (None, None, None))
        r["user_id"], r["user_nm"], r["dept_nm"] = uid, nm, dn
    return rows


def group_name_map(s: Session) -> dict[int, str]:
    return {g.group_seq: g.group_name for g in s.scalars(select(SyUserGroup))}


def user_label_map(s: Session, seqs: set[int]) -> dict[int, tuple[str, str]]:
    """user_seq → (사용자ID, 사원 성명 또는 사용자ID)."""
    out: dict[int, tuple[str, str]] = {}
    if not seqs:
        return out
    q = (select(SyUser.user_seq, SyUser.user_id, HrEmp.emp_name)
         .join(HrEmp, HrEmp.emp_seq == SyUser.emp_seq, isouter=True).where(SyUser.user_seq.in_(seqs)))
    for seq, uid, nm in s.execute(q):
        out[seq] = (uid, nm or uid)
    return out


def scrub_detail(text: str | None) -> str | None:
    """기록의 변경내용을 보이기 전에 비밀번호·해시·키처럼 보이는 항목을 지운다(비밀번호는 어떤 응답에도 나가지 않는다)."""
    if not text:
        return text
    try:
        data = json.loads(text)
    except ValueError:
        return text

    def clean(v):
        if isinstance(v, dict):
            return {k: ("(가림)" if any(w in str(k).lower() for w in SECRET_WORDS) else clean(x)) for k, x in v.items()}
        if isinstance(v, list):
            return [clean(x) for x in v]
        return v

    return json.dumps(clean(data), ensure_ascii=False)


# ---------------------------------------------------------------- 임시 비밀번호

def _random_password(length: int) -> str:
    pools = [string.ascii_lowercase, string.ascii_uppercase, string.digits, SPECIALS]
    chars = [secrets.choice(p) for p in pools]
    allc = "".join(pools)
    chars += [secrets.choice(allc) for _ in range(length - len(chars))]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def issue_temp_password(s: Session, u: SyUser) -> str:
    """정책을 만족하는 임시 비밀번호를 만들어 `set_password(temp=True)`로 건다. 평문을 돌려준다(메일로만 쓴다)."""
    p = login_policy(s, u.company_seq)
    length = min(max(int(p.pw_min_len or 9) + 3, 12), 40)
    for _ in range(30):
        raw = _random_password(length)
        if not set_password(s, u, raw, temp=True):
            return raw
    raise Conflict("임시 비밀번호를 만들지 못했습니다. 비밀번호 정책을 확인하십시오.")


def send_temp_password(s: Session, u: SyUser, raw: str, to: str | None) -> None:
    company = s.get(SyCompany, u.company_seq)
    name = company.company_name if company else "ERP"
    mail.send(to or "(이메일 없음)", f"[{name}] 임시 비밀번호 안내",
              f"사용자ID: {u.user_id}\n임시 비밀번호: {raw}\n처음 로그인하면 비밀번호를 바꾸어야 합니다.")


def delivery_address(s: Session, u: SyUser) -> str | None:
    emp = s.get(HrEmp, u.emp_seq) if u.emp_seq else None
    return (emp.email if emp and emp.email else None) or u.email


# ---------------------------------------------------------------- 잠금 해제

def unlocked_status_name(u: SyUser) -> str:
    """잠기기 전 상태: 사용기간 끝이 있으면 기간사용, 없으면 영구사용(4.3절, AI 02 2.4절)."""
    return "기간사용" if u.use_to else "영구사용"


def unlock_account(s: Session, u: SyUser, detail: dict) -> tuple[str, str]:
    """잠겼으면 잠기기 전 상태로 되돌리고 실패 횟수를 0으로 한다. 계정 변경 기록 `로그인상태변경`에 `detail`을 더해 남긴다.
    작업자는 지금 실행 맥락(`context`)이다. (전 상태 이름, 뒤 상태 이름)을 돌려준다.
    `erp unlock` CLI와 IF-AI-11(허브의 승인된 잠금 해제)이 같이 쓴다."""
    from .services import account_log

    old, was = code_name(u.login_status), u.fail_count
    if old == "잠김":
        u.login_status = code("1001", unlocked_status_name(u), session=s)
    u.fail_count = 0
    new = code_name(u.login_status)
    account_log(s, "로그인상태변경", u.user_seq, {"login_status": [old, new], "fail_count": [was, 0], **detail})
    return old, new


_ = (code, code_name, policy_of)
