"""`설정 > 사용자·권한` 화면 다섯(01-07~01-11)이 같이 쓰는 처리 (그룹웨어 01 5.7~5.11절, 4.3·4.5절, 7.1·7.2·7.6·7.16절, 8.4·8.5절).

화면(`screens/p01_07_*.py` …)은 값을 받아 이 파일의 함수를 부르기만 한다. 규칙은 모두 여기 있다.

- 처리는 커밋하지 않는다(요청 하나 = 트랜잭션 하나, 화면 API 규약). 위반은 `Invalid`(422, 칸을 가리킬 수 있을 때), `Conflict`(409, 지금 상태에서
  할 수 없음), `Forbidden`(403, 자기 권한을 건드리는 일)로 던진다.
- `Invalid`의 `FieldError`는 `block`·`row`를 비워 둔다. 화면이 행 번호를 채워 다시 던진다(`rowed`).
- 비밀번호·토큰·인증번호는 응답·기록 어디에도 남기지 않는다. 임시 비밀번호는 호출한 쪽이 한 번만 보여 준다.
- 기존 `sy/services.py`·`sy/login.py`의 함수는 불러 쓰고 고치지 않는다.
"""

from __future__ import annotations

import json
import secrets
from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common import mail
from plant_common.errors import Conflict, FieldError, Forbidden, Invalid, NotFound
from plant_common.security.passwords import SPECIALS

from ..nt.services import nt_put
from ..og.models import OgDept, OgEmp
from . import login as _login
from .models import (
    SyGradeClearance, SyGroupFuncAuth, SyGroupMenuAuth, SyLoginPolicy, SyProcMenu, SyProgExcept, SyProgram, SyPwHistory,
    SyPwSetupToken, SyUser, SyUserGroup, SyUserGroupMember,
)
from .services import (
    account_log, auth_log, code, code_name, effective_groups, emp_is_active, emp_is_internal, end_user_sessions, env_bool,
    login_policy, member_groups, user_can_login,
)

ADMIN_GROUPS = ("APPRADMIN", "SYSADMIN", "AUDIT")  # 관리 그룹 셋(개요 8절). 2단계 인증 필수
EDITABLE_STATUSES = ("영구사용", "기간사용", "영구중지")  # 5.7절: 이 화면에서 바꿀 수 있는 사용자상태
ACTIVE_STATUSES = ("영구사용", "기간사용")
LIMIT = 2000


# ================================================================ 공통 도우미


def bad(field: str | None, message: str) -> Invalid:
    """칸 하나를 가리키는 422. `block`·`row`는 화면이 채운다(`rowed`)."""
    return Invalid(message, [FieldError(None, None, field, message)])


def rowed(exc: Invalid, block: str, row: int | None) -> list[FieldError]:
    """서비스가 던진 `Invalid`의 오류에 시트 id와 행 번호를 붙인다."""
    items = exc.errors or [FieldError(None, None, None, exc.message)]
    return [FieldError(block, row, f.field, f.message) for f in items]


def actor_seq() -> int | None:
    return ctxmod.current().user_seq


def client_ip() -> str:
    return ctxmod.current().client_ip or ""


def emp_of(s: Session, u: SyUser) -> OgEmp | None:
    return s.get(OgEmp, u.emp_seq) if u.emp_seq else None


def person_name(s: Session, u: SyUser) -> str:
    e = emp_of(s, u)
    return e.emp_name if e else {"gwadmin": "설치 관리자", "SYSTEM": "시스템", "SYSTEM-ERP": "시스템(ERP)"}.get(u.user_id, u.user_id)


def get_user(s: Session, user_seq: Any) -> SyUser:
    u = s.get(SyUser, int(user_seq)) if user_seq not in (None, "") else None
    if u is None:
        raise NotFound("계정이 없습니다. 다시 조회하십시오.")
    return u


def get_group(s: Session, group_cd: str) -> SyUserGroup:
    g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == group_cd)).first()
    if g is None:
        raise LookupError(f"권한그룹 '{group_cd}'이 없습니다(seed).")
    return g


def is_retired(e: OgEmp | None) -> bool:
    return e is not None and code_name(e.work_status) == "퇴직"


def mask_front3(addr: str | None) -> str | None:
    """5.7절: 이메일은 앞 세 글자만 보인다."""
    if not addr:
        return None
    return addr[:3] + "***"


def _not_self(u: SyUser, actor: int | None, what: str) -> None:
    """8.5절 "자기 권한을 넓히지 못한다": 자기 자신에게는 쓰지 못한다."""
    if actor is not None and u.user_seq == actor:
        raise Forbidden(f"자기 자신의 {what}은(는) 바꿀 수 없습니다.")


# ================================================================ 01-07 계정 (4.3·4.5절, 5.7절, 8.4절)


def account_scope_ok(u: SyUser) -> bool:
    """01-07에 보이는 계정: 사람 계정과 설치 관리자. `SYSTEM`·`SYSTEM-ERP`(로그인 불가)는 보이지 않는다(3.5절)."""
    return bool(u.can_login)


def creatable_reason(s: Session, e: OgEmp | None) -> str | None:
    """계정을 만들 수 없는 이유(없으면 None). 8.4절: 외부직원·퇴직자·휴직자·재직이 아닌 사원, 이미 계정이 있는 사원은 안 된다."""
    if e is None or e.erp_deleted:
        return "사원이 없습니다."
    if not emp_is_internal(e):
        return "외부직원은 계정을 만들 수 없습니다(8.4절)."
    if not emp_is_active(e):
        return f"재직 중인 사원만 계정을 만들 수 있습니다(재직구분 {code_name(e.work_status)})."
    if s.scalars(select(SyUser.user_seq).where(SyUser.emp_seq == e.emp_seq)).first() is not None:
        return "이미 계정이 있는 사원입니다."
    if s.scalars(select(SyUser.user_seq).where(SyUser.user_id == e.emp_no)).first() is not None:
        return f"사용자ID가 겹칩니다 {e.emp_no}."
    return None


def accountless_employees(s: Session, emp_no: str | None = None, limit: int = 200) -> list[OgEmp]:
    """계정이 없는 재직 내부사원(5.7절 [미등록사원추가]·☐계정 없는 재직 사원만)."""
    has = select(SyUser.emp_seq).where(SyUser.emp_seq.is_not(None))
    q = (select(OgEmp).where(OgEmp.emp_kind == code("2001", "내부사원", session=s), OgEmp.work_status == code("2003", "재직", session=s),
                             OgEmp.erp_deleted == False, OgEmp.emp_seq.not_in(has)).order_by(OgEmp.emp_no))  # noqa: E712
    if emp_no:
        q = q.where(OgEmp.emp_no == emp_no)
    return list(s.scalars(q.limit(limit)))


def default_status(s: Session, e: OgEmp) -> tuple[str, date | None]:
    """7.4절 첫 상태: 기간제면 `기간사용`(사용종료일 = 퇴사일), 아니면 `영구사용`."""
    if code_name(e.employ_type) == "기간제":
        return "기간사용", e.retire_date
    return "영구사용", None


def validate_use_period(e: OgEmp | None, status: str, use_from: date | None, use_to: date | None) -> None:
    """5.7절: 기간사용은 사용종료일이 필요하다. 사용종료일은 사용시작일보다 빠를 수 없고 기간제의 계약종료일을 넘을 수 없다."""
    if status != "기간사용":
        return
    if use_to is None:
        raise bad("use_to", "기간사용은 사용종료일이 필요합니다.")
    if use_from and use_to < use_from:
        raise bad("use_to", "사용종료일은 사용시작일보다 빠를 수 없습니다.")
    if e is not None and code_name(e.employ_type) == "기간제" and e.retire_date and use_to > e.retire_date:
        raise bad("use_to", f"사용종료일은 기간제의 계약종료일({e.retire_date.isoformat()})을 넘을 수 없습니다.")


def create_account(s: Session, emp_no: str, *, status: str | None = None, use_from: date | None = None,
                   use_to: date | None = None) -> SyUser:
    """5.7절 [미등록사원추가] 뒤 [저장]: 재직 내부사원의 계정을 만든다(`created_kind` 수동, 비밀번호유형 미설정). 8.4절."""
    e = s.scalars(select(OgEmp).where(OgEmp.emp_no == emp_no)).first() if emp_no else None
    why = creatable_reason(s, e)
    if why:
        raise bad("user_id", why)
    d_status, d_to = default_status(s, e)
    status = status or d_status
    if status not in ACTIVE_STATUSES:
        raise bad("user_status", "새 계정의 사용자상태는 영구사용·기간사용만 고를 수 있습니다.")
    if status == "기간사용":
        use_to = use_to or d_to
    else:
        use_from = use_to = None
    validate_use_period(e, status, use_from, use_to)
    u = SyUser(user_id=e.emp_no, emp_seq=e.emp_seq, user_status=code("1501", status, session=s), pw_type=code("1502", "미설정", session=s),
               fail_count=0, created_kind="수동", is_super=False, is_system=False, can_login=True, use_from=use_from, use_to=use_to)
    s.add(u)
    s.flush()
    account_log(s, "생성", u.user_seq, {"user_id": u.user_id, "status": status, "created_kind": "수동"})
    return u


def change_user_status(s: Session, u: SyUser, new_status: str, use_from: date | None, use_to: date | None) -> bool:
    """5.7절·4.3·4.5절: 사용자상태(`영구사용`·`기간사용`·`영구중지`로만)와 사용기간을 바꾼다. 바뀌었으면 True.

    - 자기 계정은 바꿀 수 없다(403, 8.5절). 퇴직 사원은 `영구중지`에서 바꿀 수 없다(422).
    - `잠김`·`휴면`에서 `영구사용`·`기간사용`으로 바꾸면 잠금 해제다(실패 횟수 0). `영구중지`로 바꾸면 앞 상태를 `prev_status`에 둔다.
    - 상태가 바뀌면 그 사람의 세션을 모두 끝낸다(7.3절). 계정 변경 기록 `상태변경`(전·후)에 남긴다.
    """
    me = actor_seq()
    e = emp_of(s, u)
    cur = code_name(u.user_status)
    changed_status = new_status != cur
    old_dates = (u.use_from, u.use_to)
    if changed_status or (use_from, use_to) != old_dates:
        _not_self(u, me, "계정 상태")
    if changed_status:
        if is_retired(e) and cur == "영구중지":
            raise bad("user_status", "퇴직 사원의 계정은 영구중지에서 바꿀 수 없습니다.")
        if new_status not in EDITABLE_STATUSES:
            raise bad("user_status", "사용자상태는 영구사용·기간사용·영구중지로만 바꿀 수 있습니다(잠김·휴면은 시스템이 정합니다).")
    status_after = new_status if changed_status else cur
    # 상태를 바꾸지 않는 `잠김`·`휴면` 행은 기간을 건드리지 않는다
    if status_after in ACTIVE_STATUSES:
        if status_after == "영구사용":
            use_from = use_to = None
        validate_use_period(e, status_after, use_from, use_to)
        dates_after = (use_from, use_to)
    else:
        dates_after = old_dates
    if not changed_status and dates_after == old_dates:
        return False
    detail: dict[str, Any] = {"user_id": u.user_id}
    if changed_status:
        detail["user_status"] = [cur, new_status]
        if new_status == "영구중지":
            u.prev_status = u.user_status
        elif cur in ("잠김", "휴면", "영구중지"):
            u.prev_status = None
            u.fail_count = 0  # 잠금 해제
            detail["unlock"] = True
        u.user_status = code("1501", new_status, session=s)
    if dates_after != old_dates:
        detail["use_period"] = [[_iso(x) for x in old_dates], [_iso(x) for x in dates_after]]
        u.use_from, u.use_to = dates_after
    s.flush()
    account_log(s, "상태변경" if changed_status else "수정", u.user_seq, detail)
    if changed_status:
        end_user_sessions(s, u.user_seq, "계정변경")
    return True


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def _link_target(s: Session, u: SyUser) -> tuple[OgEmp, str]:
    e = emp_of(s, u)
    if e is None:
        raise Conflict("사원이 없는 계정에는 설정 링크를 보낼 수 없습니다.")
    if code_name(u.user_status) == "영구중지" or is_retired(e):
        raise Conflict("영구중지 계정에는 설정 링크를 보낼 수 없습니다.")
    if not (e.email or "").strip():
        raise Conflict("이메일이 없어 설정 링크를 보낼 수 없습니다. [임시 비밀번호 발급]을 쓰십시오.")
    return e, e.email.strip()


def send_setup_link_to(s: Session, u: SyUser) -> str:
    """5.7절 [설정 링크 보내기]: 사원 이메일로 일회용 링크(30분)를 보낸다. 받는 주소(가림)를 돌려준다.
    비밀번호가 `미설정`인 계정은 `첫설정`, 그 밖은 `초기화`(7.4절). 설정 링크 발송은 계정 변경 기록에 남는다(`send_setup_link`)."""
    e, to = _link_target(s, u)
    purpose = "첫설정" if code_name(u.pw_type) == "미설정" else "초기화"
    _login.send_setup_link(s, u, to, purpose=purpose, request_ip=client_ip(), requested_by=actor_seq())
    return mail.mask_email(to) or ""


def _temp_password(s: Session) -> str:
    """정책의 자릿수(최소 12자)를 채우고 문자 종류를 모두 넣은 난수. 헷갈리는 글자(0·O·1·l·I)는 뺀다."""
    p = login_policy(s)
    n = max(int(p.pw_min_len or 9), 12)
    pools = ["abcdefghijkmnpqrstuvwxyz", "ABCDEFGHJKLMNPQRSTUVWXYZ", "23456789", "!@#$%^&*?"]
    chars = [secrets.choice(pool) for pool in pools]
    chars += [secrets.choice("".join(pools)) for _ in range(n - len(chars))]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def issue_temp_password(s: Session, u: SyUser) -> str:
    """5.7절 [임시 비밀번호 발급]: 임시 비밀번호를 만들어 `임시`로 저장하고 원문을 돌려준다. 메일로 보내지 않는다(발급자 화면에 한 번만).
    첫 로그인 때 변경 화면이 뜬다(7.3절 6번). 그 사람의 세션을 모두 끝내고 실패 횟수를 0으로 한다."""
    e = emp_of(s, u)
    if code_name(u.user_status) == "영구중지" or is_retired(e):
        raise Conflict("영구중지 계정에는 임시 비밀번호를 발급할 수 없습니다.")
    if not u.can_login:
        raise Conflict("로그인할 수 없는 시스템 계정입니다.")
    for _ in range(20):
        pw = _temp_password(s)
        if not _login.set_password(s, u, pw, temp=True):
            break
    else:
        raise Conflict("로그인 정책에 맞는 임시 비밀번호를 만들지 못했습니다. 정책을 확인하십시오.")
    u.fail_count = 0
    s.flush()
    account_log(s, "수정", u.user_seq, {"work": "임시 비밀번호 발급", "user_id": u.user_id})
    end_user_sessions(s, u.user_seq, "계정변경")
    return pw


def reset_login_info(s: Session, u: SyUser) -> dict:
    """5.7절 [로그인정보 초기화] (4.3절): 실패 횟수 0, 상태를 앞 상태로, 비밀번호유형 `미설정`으로 돌리고 설정 링크를 다시 보낸다.
    퇴직자는 불가(409). 자기 계정은 불가(403). 이메일이 없으면 초기화만 하고 링크는 보내지 않는다(`link_sent` False).
    옛 비밀번호는 이력(`sy_pw_history`)으로 옮겨 재사용 제한이 이어지게 한다."""
    _not_self(u, actor_seq(), "계정 상태")
    e = emp_of(s, u)
    if is_retired(e):
        raise Conflict("퇴직 사원의 계정은 초기화할 수 없습니다(되돌릴 수 없습니다).")
    if not u.can_login:
        raise Conflict("로그인할 수 없는 시스템 계정입니다.")
    cur = code_name(u.user_status)
    back = code_name(u.prev_status) if u.prev_status else None
    if cur in ACTIVE_STATUSES:
        target = cur
    elif back in ACTIVE_STATUSES:
        target = back
    else:
        target = "기간사용" if u.use_to else "영구사용"
    if u.pw_hash:
        serl = (s.scalar(select(func.max(SyPwHistory.serl)).where(SyPwHistory.user_seq == u.user_seq)) or 0) + 1
        s.add(SyPwHistory(user_seq=u.user_seq, serl=serl, pw_hash=u.pw_hash, changed_at=clock.now()))
    u.fail_count = 0
    u.user_status = code("1501", target, session=s)
    u.prev_status = None
    u.pw_hash = None
    u.pw_type = code("1502", "미설정", session=s)
    u.pw_changed_at = None
    s.flush()
    account_log(s, "초기화", u.user_seq, {"user_id": u.user_id, "user_status": [cur, target], "pw_type": "미설정"})
    end_user_sessions(s, u.user_seq, "계정변경")
    sent_to = None
    if e is not None and (e.email or "").strip():
        _login.send_setup_link(s, u, e.email.strip(), purpose="초기화", request_ip=client_ip(), requested_by=actor_seq())
        sent_to = mail.mask_email(e.email.strip())
    return {"link_sent": sent_to is not None, "sent_to": sent_to, "user_status": target}


def kill_sessions(s: Session, u: SyUser) -> int:
    """5.7절 [세션 끊기]: 그 사람의 열린 세션을 모두 끝낸다(구분 `강제`). 끝낸 수."""
    n = end_user_sessions(s, u.user_seq, "강제")
    account_log(s, "수정", u.user_seq, {"work": "세션 끊기", "user_id": u.user_id, "ended": n})
    return n


def complete_auth_review(s: Session, u: SyUser) -> None:
    """5.7절 [권한검토 완료]: `권한검토` 표시를 끈다(7.6절 부서이동 뒤 표시). 계정 변경 기록 `권한검토완료`."""
    if not u.auth_review_yn:
        raise Invalid(f"{u.user_id}은(는) 권한검토 대상이 아닙니다.")
    reason = u.auth_review_reason
    u.auth_review_yn = False
    u.auth_review_reason = None
    s.flush()
    account_log(s, "권한검토완료", u.user_seq, {"user_id": u.user_id, "reason": reason})


# ================================================================ 01-08 권한그룹 (3.5절, 5.8절, 8.5절, 개요 8절 "관리 그룹의 분리")


def _codes(text: str | None) -> list[str]:
    return [x.strip() for x in (text or "").split(",") if x.strip()]


def group_cols(g: SyUserGroup) -> dict:
    return {"group_cd": g.group_cd, "group_name": g.group_name, "mfa_required": bool(g.mfa_required),
            "sort_order": g.sort_order, "remark": g.remark}


def group_refs(s: Session, group_seq: int) -> str | None:
    """그룹을 가리키는 행이 있으면 그 이름(지우기 전에 본다)."""
    for label, model in (("구성원", SyUserGroupMember), ("묶음 권한", SyGroupMenuAuth), ("예외 권한", SyProgExcept),
                         ("기능 권한", SyGroupFuncAuth)):
        if s.scalar(select(func.count()).select_from(model).where(model.group_seq == group_seq)):
            return label
    return None


def create_group(s: Session, row: dict) -> SyUserGroup:
    """5.8절 [신규]: 시스템 그룹이 아닌 권한그룹을 더한다. 그룹코드는 대문자·숫자·`_`·`-`(쉼표로 이은 목록에 쓰이므로 쉼표·공백 금지)."""
    cd = (row.get("group_cd") or "").strip()
    if not cd or any(not (ch.isascii() and (ch.isupper() or ch.isdigit() or ch in "_-")) for ch in cd):
        raise bad("group_cd", "그룹코드는 영문 대문자·숫자·_·-만 쓸 수 있습니다.")
    if len(cd) > 20:
        raise bad("group_cd", "그룹코드는 20자 이내여야 합니다.")
    if s.scalars(select(SyUserGroup.group_seq).where(SyUserGroup.group_cd == cd)).first() is not None:
        raise bad("group_cd", f"그룹코드 {cd}가 이미 있습니다.")
    name = (row.get("group_name") or "").strip()
    if not name:
        raise bad("group_name", "그룹명은 필수입니다.")
    g = SyUserGroup(group_cd=cd, group_name=name, mfa_required=bool(row.get("mfa_required")), exclusive_with=None, is_auto=False,
                    is_system=False, sort_order=int(row.get("sort_order") or 0), remark=(row.get("remark") or None))
    s.add(g)
    s.flush()
    auth_log(s, "추가", "그룹", group_seq=g.group_seq, detail={"group": group_cols(g)})
    return g


def update_group(s: Session, g: SyUserGroup, row: dict) -> bool:
    """5.8절: 시스템 그룹은 이름을 바꿀 수 없다. 관리 그룹 셋의 2단계 인증 필수는 끌 수 없다(개요 8절). 바뀌었으면 True."""
    before = group_cols(g)
    name = (row.get("group_name") or "").strip() or g.group_name
    if g.is_system and name != g.group_name:
        raise bad("group_name", f"시스템 그룹({g.group_cd})의 이름은 바꿀 수 없습니다.")
    mfa = bool(row.get("mfa_required", g.mfa_required))
    if g.group_cd in ADMIN_GROUPS and not mfa:
        raise bad("mfa_required", "관리 그룹의 2단계 인증 필수는 끌 수 없습니다(개요 8절).")
    sort_order = int(row["sort_order"]) if row.get("sort_order") not in (None, "") else g.sort_order
    remark = (row.get("remark") or None) if "remark" in row else g.remark
    g.group_name, g.mfa_required, g.sort_order, g.remark = name, mfa, sort_order, remark
    after = group_cols(g)
    if after == before:
        return False
    s.flush()
    auth_log(s, "수정", "그룹", group_seq=g.group_seq, detail={"before": before, "after": after})
    return True


def delete_group(s: Session, g: SyUserGroup) -> None:
    """5.8절 행삭제: 시스템 그룹 넷은 지울 수 없다. 구성원·권한이 남은 그룹도 지울 수 없다(그 행들이 그룹을 가리킨다)."""
    if g.is_system:
        raise Conflict(f"시스템 그룹({g.group_cd})은 지울 수 없습니다.")
    left = group_refs(s, g.group_seq)
    if left:
        raise Conflict(f"{left}이(가) 남은 그룹({g.group_cd})은 지울 수 없습니다. 먼저 비우십시오.")
    auth_log(s, "삭제", "그룹", group_seq=g.group_seq, detail={"group": group_cols(g)})
    s.delete(g)
    s.flush()


def member_candidate(s: Session, emp: OgEmp | None) -> SyUser:
    """권한그룹에 넣을 수 있는 사람의 계정. 외부직원·퇴직·휴직 사원, 계정이 없거나 로그인할 수 없는 사원은 안 된다(5.8절, 8.4절)."""
    if emp is None or emp.erp_deleted:
        raise bad("emp_seq", "사원이 없습니다.")
    if not emp_is_internal(emp):
        raise bad("emp_seq", "외부직원은 권한그룹에 넣을 수 없습니다(8.4절).")
    if not emp_is_active(emp):
        raise bad("emp_seq", f"재직 중인 사원만 넣을 수 있습니다(재직구분 {code_name(emp.work_status)}).")
    u = s.scalars(select(SyUser).where(SyUser.emp_seq == emp.emp_seq)).first()
    if u is None:
        raise bad("emp_seq", "계정이 없는 사원입니다. 01-07에서 계정을 먼저 만드십시오.")
    if not user_can_login(s, u):
        raise bad("emp_seq", "로그인할 수 없는 계정입니다(사용자상태를 확인하십시오).")
    return u


def stored_groups(s: Session, user_seq: int) -> list[SyUserGroup]:
    """구성원 행이 있는 그룹(자동 구성원 `GENERAL`은 행이 없다)."""
    return list(s.scalars(select(SyUserGroup).join(SyUserGroupMember, SyUserGroupMember.group_seq == SyUserGroup.group_seq)
                          .where(SyUserGroupMember.user_seq == user_seq).order_by(SyUserGroup.sort_order, SyUserGroup.group_seq)))


def exclusive_conflict(s: Session, g: SyUserGroup, u: SyUser) -> str | None:
    """함께 들 수 없는 그룹(`AUDIT` ↔ `SYSADMIN`·`APPRADMIN`)에 이미 든 사람이면 이유를 돌려준다(3.5절, 5.8절)."""
    for og in stored_groups(s, u.user_seq):
        if og.group_seq == g.group_seq:
            continue
        if og.group_cd in _codes(g.exclusive_with) or g.group_cd in _codes(og.exclusive_with):
            return (f"{g.group_name}은(는) {og.group_name}과(와) 함께 들 수 없습니다. {person_name(s, u)}은(는) 이미 "
                    f"{og.group_name}에 들어 있습니다(권한을 바꾸는 사람과 그 기록을 보는 사람을 가릅니다).")
    return None


def notify_auth_admin(s: Session, op: str, target: str, detail: str, reason: str | None, ref_seq: int | None = None) -> None:
    """관리 그룹 구성원·등급 자격 변경을 `SY-AUTH-ADMIN`으로 보안감사에 보낸다(7.12절). 받을 사람이 없으면 건너뛴다."""
    from .services import group_members

    audit = [(u, "보안감사") for u in group_members("AUDIT", session=s)]
    if not audit:
        return
    me = actor_seq()
    by = person_name(s, s.get(SyUser, me)) if me and s.get(SyUser, me) else "시스템"
    nt_put("SY-AUTH-ADMIN", audit, {"ref_table": "sy_user", "ref_seq": ref_seq, "sec_grade": None},
           {"op": op, "target": target, "detail": detail, "by_name": by, "reason": reason or ""}, None, session=s)


def add_member(s: Session, g: SyUserGroup, emp: OgEmp | None, reason: str | None) -> list[str]:
    """5.8절: 권한그룹에 사람을 넣는다. 경고 목록을 돌려준다(막지 않는 것).

    거절: 자동 구성원 그룹(409), 자기 자신(403), 외부직원·퇴직·휴직·계정 없음(422), 이미 구성원(422), 함께 들 수 없는 그룹에 이미 든 사람(422),
    2단계 인증 필수 그룹인데 인증번호를 받을 이메일이 없는 사람(422). 경고: `SYSADMIN`과 `APPRADMIN`의 겸직(3.5절).
    관리 그룹이면 `SY-AUTH-ADMIN`을 보안감사에 보낸다. 권한 변경 기록(`그룹구성원`)에 남긴다.
    """
    if g.is_auto:
        raise Conflict(f"{g.group_name}은(는) 자동 구성원 그룹이라 구성원을 고칠 수 없습니다.")
    u = member_candidate(s, emp)
    _not_self(u, actor_seq(), "권한그룹")
    if s.get(SyUserGroupMember, (g.group_seq, u.user_seq)) is not None:
        raise bad("emp_seq", f"{person_name(s, u)}은(는) 이미 {g.group_name}의 구성원입니다.")
    why = exclusive_conflict(s, g, u)
    if why:
        raise bad("emp_seq", why)
    if g.mfa_required and not (emp.email or "").strip():
        raise bad("emp_seq", f"{g.group_name}은(는) 2단계 인증이 필수인데 인증번호를 받을 이메일이 없습니다.")
    reason = (reason or "").strip()
    if not reason:
        raise bad("reason", "추가 사유는 필수입니다.")
    s.add(SyUserGroupMember(group_seq=g.group_seq, user_seq=u.user_seq, reason=reason[:200]))
    s.flush()
    warns = []
    held = {x.group_cd for x in stored_groups(s, u.user_seq)}
    if {"SYSADMIN", "APPRADMIN"} <= held:
        warns.append(f"{person_name(s, u)}이(가) 결재관리자와 시스템관리자를 겸하게 됩니다(경고).")
    auth_log(s, "추가", "그룹구성원", group_seq=g.group_seq, target_user_seq=u.user_seq, target_emp_seq=emp.emp_seq,
             detail={"group_cd": g.group_cd, "reason": reason, "warnings": warns})
    if g.group_cd in ADMIN_GROUPS:
        notify_auth_admin(s, "관리 그룹 구성원 추가", f"{person_name(s, u)}({emp.emp_no}) → {g.group_name}",
                          "; ".join(warns) or "-", reason, u.user_seq)
    return warns


def remove_member(s: Session, g: SyUserGroup, user_seq: int) -> None:
    """5.8절: 권한그룹에서 뺀다. 자동 구성원 그룹은 409, 자기 자신은 403, `SYSADMIN`의 마지막 사람은 409."""
    if g.is_auto:
        raise Conflict(f"{g.group_name}은(는) 자동 구성원 그룹이라 구성원을 고칠 수 없습니다.")
    m = s.get(SyUserGroupMember, (g.group_seq, user_seq))
    if m is None:
        raise NotFound("이미 빠졌거나 구성원이 아닙니다. 다시 조회하십시오.")
    u = s.get(SyUser, user_seq)
    _not_self(u, actor_seq(), "권한그룹")
    if g.group_cd == "SYSADMIN":
        from .services import group_members

        left = [x for x in group_members("SYSADMIN", session=s) if x != user_seq]
        if not left:
            raise Conflict("시스템관리자의 마지막 사람은 뺄 수 없습니다. 다른 사람을 먼저 넣으십시오.")
    name, e = person_name(s, u), emp_of(s, u)
    auth_log(s, "삭제", "그룹구성원", group_seq=g.group_seq, target_user_seq=user_seq, target_emp_seq=u.emp_seq,
             detail={"group_cd": g.group_cd, "reason": m.reason})
    s.delete(m)
    s.flush()
    if g.group_cd in ADMIN_GROUPS:
        notify_auth_admin(s, "관리 그룹 구성원 삭제", f"{name}({e.emp_no if e else u.user_id}) ← {g.group_name}", "-", None, user_seq)


def update_member_reason(s: Session, g: SyUserGroup, user_seq: int, reason: str | None) -> bool:
    """구성원 행의 추가 사유만 고친다. 바뀌었으면 True(권한 변경 기록 `수정`)."""
    if g.is_auto:
        raise Conflict(f"{g.group_name}은(는) 자동 구성원 그룹이라 구성원을 고칠 수 없습니다.")
    m = s.get(SyUserGroupMember, (g.group_seq, user_seq))
    if m is None:
        raise NotFound("이미 빠졌거나 구성원이 아닙니다. 다시 조회하십시오.")
    reason = (reason or "").strip()
    if not reason:
        raise bad("reason", "추가 사유는 필수입니다.")
    if reason == (m.reason or ""):
        return False
    old, m.reason = m.reason, reason[:200]
    s.flush()
    auth_log(s, "수정", "그룹구성원", group_seq=g.group_seq, target_user_seq=user_seq, target_emp_seq=(s.get(SyUser, user_seq).emp_seq),
             detail={"group_cd": g.group_cd, "reason": [old, reason]})
    return True


# ================================================================ 01-09 화면 권한·예외·기능 권한 (5.9절, 7.1절, 8.1·8.2·8.5절)

RIGHTS = ("can_rw", "can_read", "can_excel", "can_print")
SEED_ONLY_GROUPS = ("SYSADMIN", "AUDIT")  # 5.9절: 이 두 그룹의 권한은 seed로만 바뀐다


def settings_menus(s: Session) -> list[SyProcMenu]:
    """권한을 주는 메뉴 묶음: `설정` 탭의 여덟(2.1절). 상단 탭 묶음 `TOP`은 모든 사원 화면(`all_staff`)이라 권한을 주지 않는다."""
    return list(s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_cd != "TOP", SyProcMenu.use_yn == True)  # noqa: E712
                          .order_by(SyProcMenu.sort_order, SyProcMenu.proc_menu_seq)))


def settings_programs(s: Session, proc_menu_seq: int | None = None) -> list[SyProgram]:
    menus = [m.proc_menu_seq for m in settings_menus(s)]
    q = select(SyProgram).where(SyProgram.proc_menu_seq.in_(menus), SyProgram.all_staff == False).order_by(SyProgram.program_id)  # noqa: E712
    if proc_menu_seq is not None:
        q = q.where(SyProgram.proc_menu_seq == proc_menu_seq)
    return list(s.scalars(q))


def rights_of(obj) -> dict:
    return {k: bool(getattr(obj, k)) for k in RIGHTS} if obj is not None else {k: False for k in RIGHTS}


def norm_rights(new: dict, before: dict | None) -> dict:
    """5.9절: 읽고쓰기를 켜면 읽기도 켜진다. 읽고쓰기가 켜져 있던 행에서 읽기를 끄면 읽고쓰기도 꺼진다(읽기 없는 읽고쓰기는 없다)."""
    out = {k: bool(new.get(k)) for k in RIGHTS}
    if out["can_rw"] and not out["can_read"]:
        if before and before.get("can_rw"):
            out["can_rw"] = False
        else:
            out["can_read"] = True
    return out


def group_rights_guard(g: SyUserGroup, rights: dict | None) -> None:
    """5.9절: `AUDIT`에는 읽고쓰기를 줄 수 없다(8.5절 "보안감사는 읽기만 한다", 422). `SYSADMIN`·`AUDIT`의 권한은 seed로만 바뀐다(409)."""
    if g.group_cd == "AUDIT" and rights and rights.get("can_rw"):
        raise bad("can_rw", "보안감사에는 읽고쓰기를 줄 수 없습니다(읽기만, 8.5절).")
    if g.group_cd in SEED_ONLY_GROUPS:
        raise Conflict(f"{g.group_name} 그룹의 권한은 seed로만 바뀝니다. 이 화면에서는 고칠 수 없습니다(5.9절).")


def save_menu_auth(s: Session, g: SyUserGroup, menu: SyProcMenu, granted: bool, new: dict) -> bool:
    """[메뉴 묶음] 탭 한 행. `granted`가 꺼져 있으면 행을 지운다(부여 안 함). 바뀌었으면 True. 권한 변경 기록 `그룹`(변경 전·후)."""
    row = s.get(SyGroupMenuAuth, (g.group_seq, menu.proc_menu_seq))
    before = rights_of(row) if row is not None else None
    group_rights_guard(g, norm_rights(new, before) if granted else None)
    if not granted:
        if row is None:
            return False
        s.delete(row)
        s.flush()
        auth_log(s, "삭제", "그룹", group_seq=g.group_seq, proc_menu_seq=menu.proc_menu_seq,
                 detail={"group_cd": g.group_cd, "menu": menu.proc_menu_cd, "before": before})
        return True
    after = norm_rights(new, before)
    if not any(after.values()):
        raise bad("can_read", "부여했으면 권한을 하나 이상 고르십시오.")
    if before == after:
        return False
    if row is None:
        row = SyGroupMenuAuth(group_seq=g.group_seq, proc_menu_seq=menu.proc_menu_seq)
        s.add(row)
    for k, v in after.items():
        setattr(row, k, v)
    s.flush()
    auth_log(s, "수정" if before else "추가", "그룹", group_seq=g.group_seq, proc_menu_seq=menu.proc_menu_seq,
             values=tuple(after[k] for k in RIGHTS), detail={"group_cd": g.group_cd, "menu": menu.proc_menu_cd, "before": before, "after": after})
    return True


def inherited_rights(s: Session, g: SyUserGroup, prog: SyProgram) -> dict:
    """그룹 예외가 없을 때 그 화면이 받는 값 = 화면을 담은 묶음의 그룹 권한(7.1절 5번)."""
    row = s.get(SyGroupMenuAuth, (g.group_seq, prog.proc_menu_seq)) if prog.proc_menu_seq else None
    return rights_of(row)


def get_group_except(s: Session, g: SyUserGroup, prog: SyProgram) -> SyProgExcept | None:
    return s.scalars(select(SyProgExcept).where(SyProgExcept.program_seq == prog.program_seq,
                                                SyProgExcept.group_seq == g.group_seq)).first()


def save_group_except(s: Session, g: SyUserGroup, prog: SyProgram, new: dict) -> bool:
    """[예외] 탭 한 행(그룹 예외). 예외 행이 없었으면 더하고 있으면 고친다. 바뀌었으면 True. 권한 변경 기록 `그룹예외`."""
    row = get_group_except(s, g, prog)
    before = rights_of(row) if row is not None else None
    after = norm_rights(new, before if before else inherited_rights(s, g, prog))
    group_rights_guard(g, after)
    if row is not None and before == after:
        return False
    if row is None:
        row = SyProgExcept(program_seq=prog.program_seq, group_seq=g.group_seq, user_seq=None)
        s.add(row)
    for k, v in after.items():
        setattr(row, k, v)
    s.flush()
    auth_log(s, "수정" if before else "추가", "그룹예외", group_seq=g.group_seq, program_seq=prog.program_seq,
             values=tuple(after[k] for k in RIGHTS),
             detail={"group_cd": g.group_cd, "program_id": prog.program_id, "before": before, "after": after})
    return True


def delete_group_except(s: Session, g: SyUserGroup, prog: SyProgram) -> bool:
    """그룹 예외를 지운다(묶음 값으로 돌아간다). 예외가 없으면 아무것도 하지 않는다."""
    row = get_group_except(s, g, prog)
    group_rights_guard(g, None)
    if row is None:
        return False
    before = rights_of(row)
    s.delete(row)
    s.flush()
    auth_log(s, "삭제", "그룹예외", group_seq=g.group_seq, program_seq=prog.program_seq,
             detail={"group_cd": g.group_cd, "program_id": prog.program_id, "before": before})
    return True


def user_except_target(s: Session, emp: OgEmp | None, rights: dict) -> SyUser:
    """사용자 예외를 줄 수 있는 사람: 재직 중인 내부사원의 로그인 가능한 계정. 자기 자신에게는 줄 수 없다(403, 8.5절).
    보안감사 구성원에게는 읽고쓰기를 줄 수 없다(8.5절 "보안감사는 읽기만 한다")."""
    u = member_candidate(s, emp)
    _not_self(u, actor_seq(), "화면 권한")
    if rights.get("can_rw") and any(g.group_cd == "AUDIT" for g in stored_groups(s, u.user_seq)):
        raise bad("can_rw", "보안감사 구성원에게는 읽고쓰기를 줄 수 없습니다(읽기만, 8.5절).")
    return u


def save_user_except(s: Session, row_obj: SyProgExcept | None, emp: OgEmp | None, prog: SyProgram | None, new: dict) -> SyProgExcept:
    """[사용자 예외] 한 행. 새 행(`row_obj` 없음)은 사번·화면이 필요하다. 권한 변경 기록 `사용자예외`."""
    before = rights_of(row_obj) if row_obj is not None else None
    after = norm_rights(new, before)
    if row_obj is not None:
        emp = s.get(OgEmp, s.get(SyUser, row_obj.user_seq).emp_seq)
    if prog is None:
        raise bad("prog_seq", "화면을 고르십시오.")
    u = user_except_target(s, emp, after)
    if row_obj is None:
        if s.scalars(select(SyProgExcept.except_seq).where(SyProgExcept.program_seq == prog.program_seq,
                                                         SyProgExcept.user_seq == u.user_seq)).first() is not None:
            raise bad("prog_seq", f"{person_name(s, u)}의 {prog.program_id} 예외가 이미 있습니다.")
        row_obj = SyProgExcept(program_seq=prog.program_seq, group_seq=None, user_seq=u.user_seq)
        s.add(row_obj)
    elif before == after:
        return row_obj
    for k, v in after.items():
        setattr(row_obj, k, v)
    s.flush()
    auth_log(s, "수정" if before else "추가", "사용자예외", target_user_seq=u.user_seq, target_emp_seq=u.emp_seq, program_seq=prog.program_seq,
             values=tuple(after[k] for k in RIGHTS),
             detail={"program_id": prog.program_id, "before": before, "after": after})
    return row_obj


def delete_user_except(s: Session, row_obj: SyProgExcept) -> None:
    u = s.get(SyUser, row_obj.user_seq)
    _not_self(u, actor_seq(), "화면 권한")
    prog = s.get(SyProgram, row_obj.program_seq)
    before = rights_of(row_obj)
    s.delete(row_obj)
    s.flush()
    auth_log(s, "삭제", "사용자예외", target_user_seq=u.user_seq, target_emp_seq=u.emp_seq, program_seq=row_obj.program_seq,
             detail={"program_id": prog.program_id if prog else None, "before": before})


def set_func_grant(s: Session, g: SyUserGroup, func: Any, granted: bool) -> bool:
    """[기능 권한] 탭 한 행: 그룹에 기능 권한을 주거나 거둔다(8.2절). 바뀌었으면 True. 권한 변경 기록 `기능권한`."""
    group_rights_guard(g, None)
    row = s.get(SyGroupFuncAuth, (g.group_seq, func.func_seq))
    if granted == (row is not None):
        return False
    if granted:
        s.add(SyGroupFuncAuth(group_seq=g.group_seq, func_seq=func.func_seq))
    else:
        s.delete(row)
    s.flush()
    auth_log(s, "추가" if granted else "삭제", "기능권한", group_seq=g.group_seq, func_seq=func.func_seq,
             detail={"group_cd": g.group_cd, "func_cd": func.func_cd})
    return True


# ================================================================ 01-10 등급 자격 (5.10절, 7.2절, 8.5절)

CLEARANCE_GRADE = "통제기술"  # 1차에 자격이 필요한 등급은 이것뿐(7.2절)


def clearance_status(c: SyGradeClearance) -> str:
    """5.10절 상태: 회수 > 만료(유효종료일이 지남) > 유효."""
    if c.revoked_at is not None:
        return "회수"
    return "만료" if c.valid_to < clock.today() else "유효"


def _plus_year(d: date) -> date:
    try:
        return d.replace(year=d.year + 1)
    except ValueError:  # 2월 29일
        return d.replace(year=d.year + 1, day=28)


def _clearance_period(valid_from: date | None, valid_to: date | None) -> None:
    if valid_from is None:
        raise bad("valid_from", "유효시작일은 필수입니다.")
    if valid_to is None:
        raise bad("valid_to", "유효종료일은 필수입니다.")
    if valid_to < valid_from:
        raise bad("valid_to", "유효종료일은 유효시작일보다 빠를 수 없습니다.")
    if valid_to > _plus_year(valid_from):
        raise bad("valid_to", "유효종료일은 유효시작일로부터 1년 이내여야 합니다(해마다 다시 검토합니다).")


def _notify_clearance(s: Session, op: str, emp: OgEmp, c: SyGradeClearance, reason: str | None) -> None:
    notify_auth_admin(s, op, f"{emp.emp_name}({emp.emp_no}) {code_name(c.sec_grade)}",
                      f"{c.valid_from.isoformat()} ~ {c.valid_to.isoformat()}", reason, None)


def grant_clearance(s: Session, emp: OgEmp | None, sec_grade: str | None, valid_from: date | None, valid_to: date | None,
                    reason: str | None) -> SyGradeClearance:
    """5.10절 [신규]·[저장]: 등급 자격을 준다. `통제기술`만(422). 유효종료일 ≤ 시작일 + 1년. 자기 자신 불가(403, 8.5절).
    외부직원·퇴직·휴직 사원 불가(422). 권한 변경 기록 `등급자격`, `SY-AUTH-ADMIN`을 보안감사에."""
    grade = sec_grade or code("1508", CLEARANCE_GRADE, session=s)
    if code_name(grade) != CLEARANCE_GRADE:
        raise bad("sec_grade", f"자격이 필요한 등급은 {CLEARANCE_GRADE}뿐입니다. 공개·사내·대외비는 재직 내부사원이면 자격이 있습니다.")
    if emp is None or emp.erp_deleted:
        raise bad("emp_seq", "사원이 없습니다.")
    me = actor_seq()
    mine = s.get(SyUser, me) if me else None
    if mine is not None and mine.emp_seq == emp.emp_seq:
        raise Forbidden("자기 자신에게는 등급 자격을 줄 수 없습니다.")
    if not emp_is_internal(emp):
        raise bad("emp_seq", "외부직원에게는 등급 자격을 줄 수 없습니다.")
    if not emp_is_active(emp):
        raise bad("emp_seq", f"재직 중인 사원만 받을 수 있습니다(재직구분 {code_name(emp.work_status)}).")
    reason = (reason or "").strip()
    if not reason:
        raise bad("reason", "사유는 필수입니다.")
    _clearance_period(valid_from, valid_to)
    c = SyGradeClearance(emp_seq=emp.emp_seq, sec_grade=grade, valid_from=valid_from, valid_to=valid_to, reason=reason[:200],
                         granted_by=me or 0, granted_at=clock.now())
    s.add(c)
    s.flush()
    auth_log(s, "추가", "등급자격", target_emp_seq=emp.emp_seq, sec_grade=grade,
             detail={"emp_no": emp.emp_no, "valid_from": _iso(valid_from), "valid_to": _iso(valid_to), "reason": reason})
    _notify_clearance(s, "등급 자격 부여", emp, c, reason)
    return c


def update_clearance(s: Session, c: SyGradeClearance, valid_to: date | None, reason: str | None) -> bool:
    """이미 준 자격은 유효종료일과 사유만 고친다(회수된 행은 고칠 수 없다, 409). 바뀌었으면 True."""
    if c.revoked_at is not None:
        raise Conflict("회수된 자격은 고칠 수 없습니다.")
    reason = (reason or "").strip() or c.reason
    if valid_to == c.valid_to and reason == c.reason:
        return False
    _clearance_period(c.valid_from, valid_to)
    emp = s.get(OgEmp, c.emp_seq)
    before = {"valid_to": _iso(c.valid_to), "reason": c.reason}
    c.valid_to, c.reason = valid_to, reason[:200]
    s.flush()
    auth_log(s, "수정", "등급자격", target_emp_seq=c.emp_seq, sec_grade=c.sec_grade,
             detail={"emp_no": emp.emp_no if emp else None, "before": before, "after": {"valid_to": _iso(valid_to), "reason": c.reason}})
    if emp is not None:
        _notify_clearance(s, "등급 자격 변경", emp, c, c.reason)
    return True


def revoke_clearance(s: Session, c: SyGradeClearance, reason: str | None) -> None:
    """5.10절 [회수]: 행을 지우지 않고 회수자·회수일시·사유를 채운다. 판정은 캐시하지 않아 바로 효력이 있다(7.2절)."""
    if c.revoked_at is not None:
        raise Conflict("이미 회수한 자격입니다.")
    reason = (reason or "").strip()
    if not reason:
        raise bad("revoke_reason", "회수 사유는 필수입니다.")
    c.revoked_by, c.revoked_at, c.revoke_reason = actor_seq(), clock.now(), reason[:200]
    s.flush()
    emp = s.get(OgEmp, c.emp_seq)
    auth_log(s, "삭제", "등급자격", target_emp_seq=c.emp_seq, sec_grade=c.sec_grade,
             detail={"emp_no": emp.emp_no if emp else None, "revoke_reason": reason})
    if emp is not None:
        _notify_clearance(s, "등급 자격 회수", emp, c, reason)


# ================================================================ 01-11 로그인 정책 (5.11절, 7.3절, 7.12절)

# 값의 범위(설계서는 범위를 적지 않았다 — 구현에서 정한 것): 칸 → (이름, 최소, 최대)
POLICY_RANGES = {
    "pw_min_len": ("비밀번호 최소 자리수", 8, 64),
    "pw_repeat_limit": ("같은 문자 반복 제한", 0, 10),
    "pw_valid_days": ("비밀번호 유효일수", 0, 365),
    "fail_limit": ("비밀번호 실패허용 횟수", 1, 20),
    "reuse_limit": ("재사용 제한 횟수", 0, 24),
    "session_timeout_min": ("세션종료 기준시간(분)", 5, 480),
    "lock_screen_min": ("화면잠금 기준시간(분)", 1, 120),
    "dormant_days": ("휴면처리 기간(일)", 30, 730),
    "mfa_code_len": ("인증번호 자리수", 4, 10),
    "mfa_code_valid_min": ("인증번호 유효시간(분)", 1, 30),
    "mfa_fail_limit": ("인증번호 실패 허용", 1, 10),
}
POLICY_CHECKS = {"req_digit": "필수 숫자", "req_upper": "필수 대문자", "req_lower": "필수 소문자", "req_special": "필수 특수문자"}
MFA_TARGET_RANK = {"admin": 1, "listed": 2, "all": 3}
MFA_TARGET_NAME = {"admin": "관리 그룹", "listed": "지정 사용자", "all": "전체"}
POLICY_FIELDS = [*POLICY_RANGES, *POLICY_CHECKS, "mfa_use", "mfa_target", "mfa_methods"]
# 클수록 느슨한 값(늘리면 완화) / 작을수록 느슨한 값(줄이면 완화)
_LOOSER_UP = ("pw_valid_days", "fail_limit", "session_timeout_min", "lock_screen_min", "dormant_days", "mfa_code_valid_min", "mfa_fail_limit")
_LOOSER_DOWN = ("pw_min_len", "reuse_limit", "mfa_code_len")


def policy_values(p: SyLoginPolicy) -> dict:
    return {k: getattr(p, k) for k in POLICY_FIELDS}


def _weaker(name: str, old: Any, new: Any) -> bool:
    if name in POLICY_CHECKS or name == "mfa_use":
        return bool(old) and not bool(new)
    if name == "pw_repeat_limit":  # 0 = 제한 없음. 작은 수일수록 엄격하다(0 제외)
        if old == new:
            return False
        return new == 0 or (old != 0 and new > old)
    if name == "pw_valid_days":  # 0 = 무기한
        return old != new and (new == 0 or (old != 0 and new > old))
    if name in _LOOSER_UP:
        return new > old
    if name in _LOOSER_DOWN:
        return new < old
    if name == "mfa_target":
        return MFA_TARGET_RANK.get(new, 0) < MFA_TARGET_RANK.get(old, 0)
    return False


def _show(name: str, v: Any) -> str:
    if name in POLICY_CHECKS or name == "mfa_use":
        return "켬" if v else "끔"
    if name == "mfa_target":
        return MFA_TARGET_NAME.get(v, str(v))
    return str(v)


def _label(name: str) -> str:
    return POLICY_RANGES[name][0] if name in POLICY_RANGES else POLICY_CHECKS.get(name, {"mfa_use": "2단계 인증 사용", "mfa_target": "2단계 인증 대상",
                                                                                       "mfa_methods": "허용 수단"}.get(name, name))


def save_login_policy(s: Session, row: dict, reason: str | None) -> dict:
    """5.11절: 로그인 정책(한 줄)을 저장한다. 값의 범위를 검사하고(422, 칸까지), 약하게 바꾸면(자리수·유효일수·실패 허용·세션 시간을 느슨하게,
    2단계 인증 끄기·대상 줄이기, 필수 문자 종류 끄기) 사유를 받아 항목마다 `SY-POLICY-CHANGE`를 보안감사에 보낸다.
    바뀐 값은 다음 비밀번호 변경·다음 로그인부터 적용된다(저장만 하면 된다). 변경 전·후는 공용 변경 기록(`sy_data_change_log`)에 남는다.
    `{changed: [칸], weakened: [{item, change}]}`를 돌려준다."""
    p = s.get(SyLoginPolicy, 1)
    if p is None:
        raise NotFound("로그인 정책이 없습니다(seed).")
    errs: list[FieldError] = []
    new: dict[str, Any] = {}
    for name, (label, lo, hi) in POLICY_RANGES.items():
        v = row.get(name, getattr(p, name))
        if v is None:
            errs.append(FieldError("head", None, name, f"{label}은(는) 필수 항목입니다."))
        elif not lo <= int(v) <= hi:
            errs.append(FieldError("head", None, name, f"{label}은(는) {lo}~{hi} 사이여야 합니다."))
        else:
            new[name] = int(v)
    for name in POLICY_CHECKS:
        new[name] = bool(row.get(name, getattr(p, name)))
    new["mfa_use"] = bool(row.get("mfa_use", p.mfa_use))
    target = row.get("mfa_target") or p.mfa_target
    if target not in MFA_TARGET_RANK:
        errs.append(FieldError("head", None, "mfa_target", "2단계 인증 대상은 관리 그룹·전체·지정 사용자 중 하나입니다."))
    new["mfa_target"] = target
    methods = row.get("mfa_methods") if "mfa_methods" in row else p.mfa_methods
    ok_methods = {c for c in (code("1505", "E-mail", session=s),)}
    items = [m for m in _codes(methods)]
    if any(m not in ok_methods for m in items):
        errs.append(FieldError("head", None, "mfa_methods", "허용 수단은 E-mail만 쓸 수 있습니다."))
    if new["mfa_use"] and not items:
        errs.append(FieldError("head", None, "mfa_methods", "2단계 인증을 쓰려면 허용 수단을 하나 이상 고르십시오."))
    new["mfa_methods"] = ",".join(items)
    if errs:
        raise Invalid(errs[0].message, errs)
    before = policy_values(p)
    changed = [k for k in POLICY_FIELDS if before[k] != new[k]]
    weakened = [{"item": _label(k), "change": f"{_show(k, before[k])} → {_show(k, new[k])}"} for k in changed if _weaker(k, before[k], new[k])]
    reason = (reason or "").strip()
    if weakened and not reason:
        raise Invalid("정책을 약하게 바꾸려면 사유가 필요합니다.",
                      [FieldError("head", None, "change_reason", "정책을 약하게 바꾸려면 변경 사유가 필요합니다.")])
    for k in changed:
        setattr(p, k, new[k])
    s.flush()
    if weakened:
        from .services import group_members

        audit = [(u, "보안감사") for u in group_members("AUDIT", session=s)]
        me = actor_seq()
        by = person_name(s, s.get(SyUser, me)) if me and s.get(SyUser, me) else "시스템"
        if audit:
            for w in weakened:
                nt_put("SY-POLICY-CHANGE", audit, {"ref_table": "sy_login_policy", "ref_seq": 1, "sec_grade": None},
                       {"item": w["item"], "change": w["change"], "by_name": by, "reason": reason}, None, session=s)
    return {"changed": changed, "weakened": weakened}
