"""운영 모듈이 다른 모듈에 주는 처리 (ERP 01 9.6절).

| 처리 | 쓰는 곳 |
|---|---|
| `screen_auth(s, user, program_id)` | 화면 API 권한 판정(7.1절). 공용 라우터가 부른다 |
| `action_allowed(s, user, action_cd)` | Action권한·특별권한(3.7절) |
| `check_confirm(target, user, cancel=False)` | 확정권한 판정(7.3절) |
| `is_confirm_used(target)` | 확정기능사용여부(4.5절) |
| `account_log(...)`, `auth_log(...)` | 계정·권한 변경 기록(7.8절) |
| `code_auth_values(...)` | 코드권한(7.2절, 2차). 지금은 늘 None(제한 없음) |
"""

from __future__ import annotations

import json
import re
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.codes import code, code_name
from plant_common.db import current_session
from plant_common.errors import Conflict, FieldError, Forbidden, Invalid, NotFound
from plant_common.screen.auth import GroupAuthInput, ScreenAuth, merge_screen_auth
from plant_common.web import Principal

from .models import (
    SyAccountChangeLog, SyAction, SyActionAuth, SyApprDocCfg, SyAuthChangeLog, SyCodeInitial, SyConfirmAuth, SyConfirmUse,
    SyGroupDetailAuth, SyGroupMenuAuth, SyGroupProgExcept, SyLoginPolicy, SyProcMenuItem, SyProgram,
    SyProgUseLog, SySpecialAuth, SyUserGroup, SyUserGroupMember, SyUserProgExcept,
)

ADMIN_GROUP = "Administrator"


def _bits(row) -> tuple[bool, bool, bool, bool, bool]:
    return (bool(row.can_rw), bool(row.can_read), bool(row.can_excel), bool(row.can_print), bool(row.can_amount))


def program_by_id(s: Session, program_id: str) -> SyProgram | None:
    return s.scalars(select(SyProgram).where(SyProgram.program_id == program_id)).first()


def user_group_seqs(s: Session, user_seq: int) -> list[int]:
    return list(s.scalars(select(SyUserGroupMember.group_seq).where(SyUserGroupMember.user_seq == user_seq)))


def is_admin_user(s: Session, user_seq: int) -> bool:
    q = (select(SyUserGroup.group_seq)
         .join(SyUserGroupMember, SyUserGroupMember.group_seq == SyUserGroup.group_seq)
         .where(SyUserGroupMember.user_seq == user_seq, SyUserGroup.group_name == ADMIN_GROUP))
    return s.scalars(q).first() is not None


def screen_auth(s: Session, user: Principal, program_id: str) -> ScreenAuth:
    """ERP 01 7.1절. 계산 순서는 공용 `merge_screen_auth`가 갖고, 여기는 테이블을 읽어 넘긴다."""
    prog = program_by_id(s, program_id)
    if prog is None or not prog.use_yn:
        return ScreenAuth.full() if user.is_admin else ScreenAuth(source="등록되지 않은 화면")
    ue = s.get(SyUserProgExcept, (user.user_seq, prog.program_seq))
    menu_seqs = list(s.scalars(select(SyProcMenuItem.proc_menu_seq).where(SyProcMenuItem.program_seq == prog.program_seq)))
    groups = []
    for g in s.scalars(select(SyUserGroup).where(SyUserGroup.group_seq.in_(user.group_seqs or [-1]))):
        ge = s.get(SyGroupProgExcept, (g.group_seq, prog.program_seq))
        details = []
        if menu_seqs:
            q = (select(SyGroupDetailAuth)
                 .join(SyGroupMenuAuth, (SyGroupMenuAuth.group_seq == SyGroupDetailAuth.group_seq)
                       & (SyGroupMenuAuth.proc_menu_seq == SyGroupDetailAuth.proc_menu_seq))
                 .where(SyGroupDetailAuth.group_seq == g.group_seq, SyGroupDetailAuth.proc_menu_seq.in_(menu_seqs)))
            details = [_bits(d) for d in s.scalars(q)]
        groups.append(GroupAuthInput(g.group_name, _bits(ge) if ge else None, details))
    return merge_screen_auth(is_admin=user.is_admin, user_except=_bits(ue) if ue else None, groups=groups,
                             is_ext=user.is_ext, ext_access=bool(prog.ext_access),
                             amount_auth_yn=bool(prog.amount_auth_yn))


def action_allowed(s: Session, user: Principal, action_cd: str) -> bool:
    """3.7절: 화면 권한이 있어도 Action권한이 없으면 그 버튼은 숨고 API는 거절한다."""
    a = s.scalars(select(SyAction).where(SyAction.action_cd == action_cd)).first()
    if a is None:
        return user.is_admin
    if not a.use_yn:
        return True  # 사용여부를 끄면 화면 권한만으로 쓴다(5.22a절)
    if user.is_admin:
        return True
    if code_name(a.action_kind) == "특별":
        sp = s.get(SySpecialAuth, (a.action_seq, user.user_seq))
        if sp is None:
            return False
        today = clock.today()
        return (sp.grant_from is None or sp.grant_from <= today) and (sp.grant_to is None or today <= sp.grant_to)
    q = select(SyActionAuth).where(SyActionAuth.action_seq == a.action_seq).where(
        (SyActionAuth.user_seq == user.user_seq) | SyActionAuth.group_seq.in_(user.group_seqs or [-1]))
    return s.scalars(q).first() is not None


def code_auth_values(s: Session, user: Principal, program_id: str, kind_name: str) -> set[int] | None:
    """코드권한(7.2절)은 2차다. 판정이 끼어들 자리만 둔다: None = 제한 없음."""
    return None


# ---------------------------------------------------------------- 7.3 확정권한


def _target_code(target: str) -> str:
    return target if (len(target) == 7 and target.isdigit()) else code("1020", target)


def is_confirm_used(target: str, *, session: Session | None = None) -> bool:
    s = session or current_session()
    row = s.get(SyConfirmUse, _target_code(target))
    return bool(row and row.use_yn)


def check_confirm(target: str, user: Principal, cancel: bool = False, *, session: Session | None = None) -> None:
    """업무 T의 확정(취소) 권한. 막히면 예외(409/403). 확정 화면 자체의 읽고쓰기 권한(4단계)은
    화면의 처리 버튼(`need="rw"`)으로 라우터가 이미 확인했다.

    1. 확정기능사용여부가 꺼져 있으면 확정 화면을 쓰지 않는다(저장 즉시 확정) → 409
    2. 전자결재문서설정에서 이 업무에 연결된 문서 종류가 사용이면 확정은 결재 완료로만 → 409 (확정취소는 3으로)
    3. Administrator이거나 사용자·그룹에 확정권한(확정취소) 행이 있으면 허용, 아니면 403
    """
    s = session or current_session()
    t = _target_code(target)
    name = code_name(t) or target
    if not is_confirm_used(t, session=s):
        raise Conflict(f"'{name}'은(는) 확정기능을 쓰지 않습니다. 저장할 때 확정됩니다.")
    if not cancel:
        linked = s.scalars(select(SyApprDocCfg).where(SyApprDocCfg.confirm_target == t, SyApprDocCfg.use_yn == True)).first()  # noqa: E712
        if linked is not None:
            raise Conflict(f"'{name}'은(는) 전자결재({linked.doc_kind_name})가 끝나야 확정됩니다.")
    if user.is_admin:
        return
    col = SyConfirmAuth.can_cancel if cancel else SyConfirmAuth.can_confirm
    q = select(SyConfirmAuth).where(SyConfirmAuth.confirm_target == t, col == True).where(  # noqa: E712
        (SyConfirmAuth.user_seq == user.user_seq) | SyConfirmAuth.group_seq.in_(user.group_seqs or [-1]))
    if s.scalars(q).first() is None:
        raise Forbidden(f"'{name}' {'확정취소' if cancel else '확정'} 권한이 없습니다.")


# ---------------------------------------------------------------- 7.8 계정·권한 기록


def account_log(s: Session, work_kind: str, target_user_seq: int | None, detail: dict | None = None) -> None:
    """계정 변경 기록. `work_kind`는 1006의 이름(생성·수정·삭제·초기화·로그인실패·로그인상태변경·패스워드변경)."""
    ctx = ctxmod.current()
    s.add(SyAccountChangeLog(work_at=clock.now(), worker_user_seq=ctx.user_seq, work_kind=code("1006", work_kind, session=s),
                             target_user_seq=target_user_seq, program_seq=ctx.program_seq, client_ip=ctx.client_ip,
                             detail=json.dumps(detail or {}, ensure_ascii=False, default=str)))


def auth_log(s: Session, work_kind: str, auth_set_kind: str, *, proc_menu_seq=None, target_program_seq=None,
             target_group_seq=None, target_user_seq=None, values: tuple | None = None, detail: dict | None = None) -> None:
    """권한 변경 기록. `work_kind` 추가·수정·삭제, `auth_set_kind`는 1007의 이름."""
    ctx = ctxmod.current()
    rw, rd, xl, pr, am = values if values else (None,) * 5
    s.add(SyAuthChangeLog(work_at=clock.now(), worker_user_seq=ctx.user_seq, work_kind=work_kind,
                          program_seq=ctx.program_seq, auth_set_kind=code("1007", auth_set_kind, session=s),
                          proc_menu_seq=proc_menu_seq, target_program_seq=target_program_seq,
                          target_group_seq=target_group_seq, target_user_seq=target_user_seq,
                          can_rw=rw, can_read=rd, can_excel=xl, can_print=pr, can_amount=am,
                          detail=json.dumps(detail or {}, ensure_ascii=False, default=str)))


def login_policy(s: Session, company_seq: int = 1) -> SyLoginPolicy:
    p = s.get(SyLoginPolicy, company_seq)
    if p is None:
        p = SyLoginPolicy(company_seq=company_seq)  # 기본값(5.33절 seed와 같다)
    return p


class ErpAuthProvider:
    """공용 화면 라우터가 부르는 ERP의 권한 판정."""

    def screen_auth(self, s: Session, user: Principal, program_id: str) -> ScreenAuth:
        return screen_auth(s, user, program_id)

    def action_allowed(self, s: Session, user: Principal, action_cd: str) -> bool:
        return action_allowed(s, user, action_cd)

    def program_seq(self, s: Session, program_id: str) -> int | None:
        p = program_by_id(s, program_id)
        return p.program_seq if p else None

    def on_screen_event(self, s: Session, user: Principal, program_id: str, action: str, row_count: int) -> None:
        ctx = ctxmod.current()
        s.add(SyProgUseLog(user_seq=user.user_seq, program_seq=ctx.program_seq, action=action, row_count=row_count,
                           client_ip=ctx.client_ip))


_ = timedelta


# ---------------------------------------------------------------- 5.30 코드별이니셜 (다른 모듈이 부르는 처리)

INITIAL_FORMAT = re.compile(r"^[A-Z0-9]{1,5}$")


def set_code_initial(s: Session, initial_kind: str, ref_seq: int, initial: str | None, *, check_dup: bool = True) -> str | None:
    """코드별이니셜(`sy_code_initial`) 한 건을 고치는 처리. 코드별이니셜등록 화면(5.30절)의 저장도 이 처리를 쓴다.

    - `initial_kind`: 이니셜관리단위. 1016 소분류 코드(7자리) 또는 그 이름(`"프로젝트유형"`).
    - 있으면 고치고 없으면 만든다. `initial`이 비면(None·공백) 지운다.
    - 검사(이 모듈 설계서 5.30절): 이니셜은 영문 대문자·숫자 1~5자, `ref_seq`는 그 단위의 코드값 원천(`INITIAL_SOURCES`)에 있어야 하고,
      같은 단위 안의 다른 코드값이 같은 이니셜을 쓰면 안 된다. 어기면 `Invalid`(422).
      `check_dup=False`는 여러 행을 한꺼번에 바꾸는 화면이 마지막에 한 번 모아 검사할 때만 쓴다.
    - 반환: 바꾼 내용 `"추가"`·`"수정"`·`"삭제"`, 바뀐 것이 없으면 None. 변경내역 기록(`log_change`)을 같이 남긴다.
    - 커밋하지 않는다(`flush`만).
    """
    from plant_common.audit import log_change

    from .config_services import initial_refs

    kind = initial_kind if initial_kind.startswith("1016") and len(initial_kind) == 7 else code("1016", initial_kind, session=s)
    name = code_name(kind)
    if name is None:
        raise NotFound("없는 이니셜관리단위입니다.")
    if ref_seq not in {seq for seq, _, _ in initial_refs(s, kind)}:
        raise Invalid(f"{name}에 없는 코드값입니다.", [FieldError("initial", None, "ref_seq", f"{name}에 없는 코드값입니다.")])
    cur = s.get(SyCodeInitial, (kind, ref_seq))
    key = f"{kind},{ref_seq}"
    v = (initial or "").strip()
    if not v:
        if cur is None:
            return None
        log_change("sy_code_initial", key, "삭제", {"initial": [cur.initial, None]}, session=s)
        s.delete(cur)
        s.flush()
        return "삭제"
    if not INITIAL_FORMAT.match(v):
        msg = "이니셜은 영문 대문자·숫자 1~5자입니다."
        raise Invalid(msg, [FieldError("initial", None, "initial", msg)])
    if check_dup:
        other = s.scalars(select(SyCodeInitial).where(SyCodeInitial.initial_kind == kind, SyCodeInitial.initial == v,
                                                      SyCodeInitial.ref_seq != ref_seq)).first()
        if other is not None:
            msg = f"이니셜 {v}을(를) 이 단위의 다른 값이 이미 씁니다."
            raise Invalid(msg, [FieldError("initial", None, "initial", msg)])
    if cur is None:
        s.add(SyCodeInitial(initial_kind=kind, ref_seq=ref_seq, initial=v))
        s.flush()
        log_change("sy_code_initial", key, "추가", {"initial": [None, v]}, session=s)
        return "추가"
    if cur.initial == v:
        return None
    log_change("sy_code_initial", key, "수정", {"initial": [cur.initial, v]}, session=s)
    cur.initial = v
    s.flush()
    return "수정"
