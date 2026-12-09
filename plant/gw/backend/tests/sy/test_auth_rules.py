"""화면 권한·기능 권한·그룹·등급 자격 (01 7.1·7.2절)과 관리 권한의 분리(8.5절)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.web import Principal

from gw import core
from gw.modules.sy.models import (
    SyFunc, SyGradeClearance, SyGroupFuncAuth, SyGroupMenuAuth, SyProgExcept, SyProgram, SyUser, SyUserGroup,
)
from gw.modules.sy.services import GwAuthProvider, screen_auth

RW = dict(can_rw=True, can_read=True, can_excel=True, can_print=True)


def _p(user_seq: int, *, mfa: bool = True, admin: bool = False) -> Principal:
    return Principal(user_seq=user_seq, user_id="x", is_admin=admin, extra={"mfa_done": mfa})


def _auth(s, user, pid: str, **kw):
    return screen_auth(s, _p(user.user_seq, **kw), pid)


def _bits(a):
    return (a.can_rw, a.can_read, a.can_excel, a.can_print)


NONE = (False, False, False, False)
FULL = (True, True, True, True)
R = (False, True, True, False)
r = (False, True, False, False)


def _prog(s, pid):
    return s.scalars(select(SyProgram).where(SyProgram.program_id == pid)).one()


def _group(s, cd):
    return s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == cd)).one()


# ---------------------------------------------------------------- 7.1 화면 권한


def test_all_staff_screen_for_active_internal_employees_71_2(app, db, make_user):  # 7.1 2번: all_staff는 재직 내부사원 모두
    general = make_user("u1")
    on_leave = make_user("u2", work_status="휴직")
    with db() as s:
        assert _bits(_auth(s, general, "01-03")) == FULL
        assert _bits(_auth(s, general, "01-06")).count(True) == 4
        assert _bits(_auth(s, on_leave, "01-03")) == NONE  # 휴직 사원은 계정을 쓸 수 없다


def test_is_super_gets_settings_screens_but_not_all_staff_71_3(app, db):  # 7.1 3번: is_super는 설정 탭의 모든 화면. 사원 화면은 아니다
    with db() as s:
        admin = s.scalars(select(SyUser).where(SyUser.user_id == "gwadmin")).one()
        assert _bits(_auth(s, admin, "01-07")) == FULL and _bits(_auth(s, admin, "01-25")) == FULL
        assert _bits(_auth(s, admin, "01-99")) == FULL  # 아직 sy_program에 없는 화면도(다음 문서가 더하는 중)
        assert _bits(_auth(s, admin, "01-03")) == NONE  # 사원 화면(결재함·대시보드)은 사원만


def test_group_menu_rights_71_5_6(app, db, make_user):  # 7.1 5·6번: 그룹의 묶음 권한
    sysadmin = make_user("s1", ["SYSADMIN"])
    audit = make_user("a1", ["AUDIT"])
    appr = make_user("p1", ["APPRADMIN"])
    plain = make_user("g1")
    with db() as s:
        assert _bits(_auth(s, sysadmin, "01-07")) == FULL
        assert _bits(_auth(s, audit, "01-07")) == R
        assert _bits(_auth(s, appr, "01-07")) == NONE and _bits(_auth(s, plain, "01-07")) == NONE
        assert _bits(_auth(s, sysadmin, "01-13")) == FULL and _bits(_auth(s, audit, "01-13")) == r  # SY-SYS: 감사는 r
        assert _bits(_auth(s, appr, "01-17")) == r  # SY-NOTICE: 결재관리자 r
        assert _bits(_auth(s, plain, "01-13")) == NONE
        a = _auth(s, sysadmin, "01-07")
        assert a.can_amount and "SYSADMIN" in a.source


def test_group_exception_overrides_menu_71_5(app, db, make_user):  # 7.1 5번: 그룹 예외가 있으면 그 값
    sysadmin = make_user("s1", ["SYSADMIN"])
    appr = make_user("p1", ["APPRADMIN"])
    audit = make_user("a1", ["AUDIT"])
    with db() as s:
        # 01-12: 묶음 SY-ORGFORM 에서 SYSADMIN r 이지만 예외 RW, APPRADMIN RW 지만 예외 끔(8.1절)
        assert _bits(_auth(s, sysadmin, "01-12")) == FULL
        assert _bits(_auth(s, appr, "01-12")) == NONE
        assert _bits(_auth(s, audit, "01-12")) == R  # 예외 없는 그룹은 묶음 값
        # 01-24: SYSADMIN 예외 r(엑셀 없음)
        assert _bits(_auth(s, sysadmin, "01-24")) == r


def test_user_exception_wins_71_4(app, db, make_user):  # 7.1 4번: 사용자 예외가 있으면 그 값이 결과
    sysadmin = make_user("s1", ["SYSADMIN"])
    plain = make_user("g1")
    with db() as s:
        pid = _prog(s, "01-07").program_seq
        s.add(SyProgExcept(program_seq=pid, user_seq=sysadmin.user_seq, can_rw=False, can_read=True, can_excel=False,
                           can_print=False))
        s.add(SyProgExcept(program_seq=pid, user_seq=plain.user_seq, **RW))
        s.flush()
        assert _bits(_auth(s, sysadmin, "01-07")) == r  # 그룹은 RW지만 사용자 예외가 이긴다
        assert _bits(_auth(s, plain, "01-07")) == FULL  # 그룹 권한이 없어도 사용자 예외로 열린다
        s.add(SyProgExcept(program_seq=_prog(s, "01-13").program_seq, user_seq=sysadmin.user_seq, can_rw=False,
                           can_read=False, can_excel=False, can_print=False))
        s.flush()
        assert _bits(_auth(s, sysadmin, "01-13")) == NONE  # 사용자 예외로 끌 수도 있다


def test_or_across_groups_and_rw_implies_read_71_6(app, db, make_user):  # 7.1 6번: 그룹 값은 칸마다 OR, 읽고쓰기가 참이면 읽기도 참
    both = make_user("b1", ["SYSADMIN", "APPRADMIN"])
    plain = make_user("g1")
    with db() as s:
        # SY-NOTICE: 결재관리자 r, 시스템관리자 RW → 합치면 RW
        assert _bits(_auth(s, both, "01-17")) == FULL
        # 읽기 없이 읽고쓰기만 준 예외도 읽기가 켜진다
        pid = _prog(s, "01-14").program_seq
        s.add(SyProgExcept(program_seq=pid, user_seq=plain.user_seq, can_rw=True, can_read=False, can_excel=False,
                           can_print=False))
        s.flush()
        assert _bits(_auth(s, plain, "01-14")) == (True, True, False, False)


def test_unregistered_screen_has_no_rights(app, db, make_user):  # 등록되지 않은 화면은 권한이 없다(super만 예외, 위 테스트)
    u = make_user("s1", ["SYSADMIN"])
    with db() as s:
        assert _bits(_auth(s, u, "99-99")) == NONE


def test_mfa_condition_for_admin_groups_71_7(app, db, make_user):  # 7.1 7번: 2단계 인증을 마치지 않은 세션은 관리 그룹의 권한을 뺀다
    sysadmin = make_user("s1", ["SYSADMIN"])
    with db() as s:
        assert _bits(_auth(s, sysadmin, "01-07", mfa=True)) == FULL
        assert _bits(_auth(s, sysadmin, "01-07", mfa=False)) == NONE
        assert _bits(_auth(s, sysadmin, "01-03", mfa=False)) == FULL  # 사원 화면(all_staff)에는 영향이 없다
        # 일반 그룹만 가진 사람은 인증 상태와 상관없다
        plain = make_user("g1")
        pid = _prog(s, "01-14").program_seq
        s.add(SyProgExcept(program_seq=pid, group_seq=_group(s, "GENERAL").group_seq, **RW))
        s.flush()
        assert _bits(_auth(s, plain, "01-14", mfa=False)) == FULL


def test_mfa_condition_through_api(app, db, make_user, login_as, client):  # 7.1 7번: 옛 세션(mfa_at 없음)으로 메뉴·화면 API가 안 열린다
    make_user("s1", ["SYSADMIN"])
    c = login_as("s1")
    assert [g["id"] for g in c.get("/api/v1/gw/sy/menu").json()["menu"]] != []  # 2단계 인증을 마친 세션은 메뉴가 보인다
    with db() as s:
        from gw.modules.sy.models import SySession

        for sess in s.scalars(select(SySession)):
            sess.mfa_at = None  # 정책을 바꿔 새로 대상이 된 사람의 옛 세션을 흉내
    assert c.get("/api/v1/gw/sy/menu").json()["menu"] == []


def test_provider_actions_and_use_log(app, db, make_user):  # 7.1 기능 권한을 화면 버튼(`Action.action_cd`)이 쓰고, 화면 열기는 사용 기록을 남긴다
    from gw.modules.sy.models import SyProgUseLog

    sysadmin = make_user("s1", ["SYSADMIN"])
    prov = GwAuthProvider()
    with db() as s:
        assert prov.action_allowed(s, _p(sysadmin.user_seq), "SY.USER.RESET") is True
        assert prov.action_allowed(s, _p(sysadmin.user_seq), "SY.AUDIT.EXPORT") is False
        seq = prov.program_seq(s, "01-07")
        assert seq == _prog(s, "01-07").program_seq and prov.program_seq(s, "99-99") is None
        prov.on_screen_event(s, _p(sysadmin.user_seq), "01-07", "조회", 12)
        s.flush()
        row = s.scalars(select(SyProgUseLog)).one()
        assert (row.user_seq, row.program_seq, row.row_count) == (sysadmin.user_seq, seq, 12)
        assert row.action == code("1511", "조회", session=s)


def test_has_func_71(app, db, make_user):  # 7.1 기능 권한: is_super, 그룹 행, use_yn, 등록되지 않은 기능, 2단계 인증 조건
    sysadmin = make_user("s1", ["SYSADMIN"])
    audit = make_user("a1", ["AUDIT"])
    plain = make_user("g1")
    with db() as s:
        admin = s.scalars(select(SyUser).where(SyUser.user_id == "gwadmin")).one()
        assert core.has_func(admin.user_seq, "IF.RESEND") is True  # is_super
        assert core.has_func(sysadmin.user_seq, "IF.RESEND") is True
        assert core.has_func(sysadmin.user_seq, "SY.AUDIT.EXPORT") is False
        assert core.has_func(audit.user_seq, "SY.AUDIT.EXPORT") is True and core.has_func(audit.user_seq, "IF.RESEND") is False
        assert core.has_func(plain.user_seq, "IF.RESEND") is False
        assert core.has_func(sysadmin.user_seq, "NO.SUCH.FUNC") is False
        assert core.has_func(_p(sysadmin.user_seq), "IF.RESEND") is True  # Principal도 받는다
        assert core.has_func(_p(sysadmin.user_seq, mfa=False), "IF.RESEND") is False  # 인증 전 세션
        # use_yn을 끄면 화면 권한만으로 판정한다 → 기능 권한이 없어도 참
        s.scalars(select(SyFunc).where(SyFunc.func_cd == "SY.AUDIT.EXPORT")).one().use_yn = False
        s.flush()
        assert core.has_func(plain.user_seq, "SY.AUDIT.EXPORT") is True


def test_in_group_and_group_members_9_1(app, db, make_user):  # 9.1: in_group(2단계 인증 조건 포함)·group_members(로그인 가능한 계정)
    a = make_user("s1", ["SYSADMIN"])
    b = make_user("s2", ["SYSADMIN"], status="영구중지")
    c = make_user("s3", ["SYSADMIN"], work_status="휴직")
    d = make_user("g1")
    ext = make_user("x1", ext=True)
    with db() as s:
        assert core.in_group(a.user_seq, "SYSADMIN") is True and core.in_group(a.user_seq, "AUDIT") is False
        assert core.in_group(a.user_seq, "SYSADMIN", mfa_done=False) is False  # 2단계 인증 조건
        assert core.in_group(_p(a.user_seq, mfa=False), "SYSADMIN") is False
        assert core.in_group(b.user_seq, "SYSADMIN") is False and core.in_group(c.user_seq, "SYSADMIN") is False
        assert core.in_group(d.user_seq, "GENERAL") is True  # 자동 구성원
        members = core.group_members("SYSADMIN")  # 시연 seed의 서동민도 든다
        assert a.user_seq in members and b.user_seq not in members and c.user_seq not in members  # 중지·휴직 계정은 뺀다
        general = core.group_members("GENERAL")
        assert a.user_seq in general and d.user_seq in general and b.user_seq not in general and c.user_seq not in general
        admin_seq = s.scalars(select(SyUser.user_seq).where(SyUser.user_id == "gwadmin")).one()
        assert admin_seq not in general  # 사원이 아닌 설치 관리자는 GENERAL이 아니다
        assert core.group_members("NO_GROUP") == []
        assert ext.user_seq is None  # 외부직원은 계정이 없다


def test_system_user_9_1(app, db):  # 9.1: system_user(kind)
    with db() as s:
        seq = core.system_user("SYSTEM")
        assert s.get(SyUser, seq).user_id == "SYSTEM" and s.get(SyUser, core.system_user("SYSTEM-ERP")).user_id == "SYSTEM-ERP"
        with pytest.raises(ValueError):
            core.system_user("gwadmin")


# ---------------------------------------------------------------- 7.2 등급 자격


def _clr(s, emp_seq, *, frm=None, to=None, revoked=False, grade="통제기술"):
    today = clock.today()
    c = SyGradeClearance(emp_seq=emp_seq, sec_grade=code("1508", grade, session=s), valid_from=frm or today - timedelta(days=10),
                         valid_to=to or today + timedelta(days=100), reason="시험", granted_by=1, granted_at=clock.now())
    if revoked:
        c.revoked_by, c.revoked_at, c.revoke_reason = 1, clock.now(), "회수"
    s.add(c)
    s.flush()
    return c


def test_grade_cleared_public_grades_for_any_active_employee_72(app, db, make_user):  # 7.2: 공개·사내·대외비는 재직 내부사원이면 참
    u = make_user("u1")
    with db():
        for g in ("공개", "사내", "대외비", "1508001", 2):
            assert core.grade_cleared(u.emp_no, g) == {"ok": True, "reason": None}


def test_grade_cleared_reasons_72(app, db, make_user):  # 7.2 표 1행: 사원 아님·외부직원·재직 아님·계정 중지
    make_user("u1")
    ext = make_user("x1", ext=True)
    leave = make_user("u2", work_status="휴직")
    stopped = make_user("u3", status="영구중지")
    nouser = None
    with db() as s:
        assert core.grade_cleared("NOBODY", "공개") == {"ok": False, "reason": "사원 아님"}
        assert core.grade_cleared(ext.emp_no, "공개") == {"ok": False, "reason": "외부직원"}
        assert core.grade_cleared(leave.emp_no, "공개") == {"ok": False, "reason": "재직 아님"}
        assert core.grade_cleared(stopped.emp_no, "사내") == {"ok": False, "reason": "계정 중지"}
        assert nouser is None


def test_grade_cleared_controlled_technology_72(app, db, make_user):  # 7.2 표: 통제기술은 유효한 자격 행이 있어야
    a = make_user("u1")
    b = make_user("u2")
    c = make_user("u3")
    d = make_user("u4")
    today = clock.today()
    with db() as s:
        assert core.grade_cleared(a.emp_no, "통제기술") == {"ok": False, "reason": "등급 자격 없음"}
        _clr(s, a.emp_seq)
        assert core.grade_cleared(a.emp_no, "통제기술") == {"ok": True, "reason": None}
        assert core.grade_cleared(a.emp_no, "1508004")["ok"] is True
        # 회수된 자격
        _clr(s, b.emp_seq, revoked=True)
        assert core.grade_cleared(b.emp_no, "통제기술") == {"ok": False, "reason": "등급 자격 없음"}
        # 기간이 지났거나 아직 안 된 자격, `at`으로 그날의 자격을 본다
        _clr(s, c.emp_seq, frm=today - timedelta(days=200), to=today - timedelta(days=1))
        assert core.grade_cleared(c.emp_no, "통제기술")["ok"] is False
        assert core.grade_cleared(c.emp_no, "통제기술", at=today - timedelta(days=100))["ok"] is True
        assert core.grade_cleared(c.emp_no, "통제기술", at=datetime.combine(today - timedelta(days=100), datetime.min.time()))["ok"]
        _clr(s, d.emp_seq, frm=today + timedelta(days=5), to=today + timedelta(days=300))
        assert core.grade_cleared(d.emp_no, "통제기술")["ok"] is False
        assert core.grade_cleared(d.emp_no, "통제기술", at=today + timedelta(days=10))["ok"] is True


def test_grade_cleared_revoke_takes_effect_immediately_72(app, db, make_user):  # 7.2: 판정 결과를 캐시하지 않는다 → 회수가 바로 효력
    a = make_user("u1")
    with db() as s:
        c = _clr(s, a.emp_seq)
        assert core.grade_cleared(a.emp_no, "통제기술")["ok"] is True
        c.revoked_by, c.revoked_at, c.revoke_reason = 1, clock.now(), "퇴직(IF-GW-01)"
        s.flush()
        assert core.grade_cleared(a.emp_no, "통제기술")["ok"] is False


def test_grade_cleared_non_employee_checked_before_clearance_72(app, db, make_user):  # 7.2 표 순서: 자격 행이 있어도 외부직원·휴직·중지면 거짓
    leave = make_user("u2", work_status="휴직")
    with db() as s:
        _clr(s, leave.emp_seq)
        assert core.grade_cleared(leave.emp_no, "통제기술") == {"ok": False, "reason": "재직 아님"}


# ---------------------------------------------------------------- 8.5 관리 권한의 분리


def test_audit_group_is_read_only_85(app, db):  # 8.5: 보안감사는 읽기만 한다(어느 묶음·예외에도 읽고쓰기가 없다), 기능 권한은 엑셀 하나
    with db() as s:
        audit = _group(s, "AUDIT")
        for row in s.scalars(select(SyGroupMenuAuth).where(SyGroupMenuAuth.group_seq == audit.group_seq)):
            assert row.can_rw is False and row.can_read is True
        for row in s.scalars(select(SyProgExcept).where(SyProgExcept.group_seq == audit.group_seq)):
            assert row.can_rw is False
        funcs = [s.get(SyFunc, a.func_seq).func_cd for a in s.scalars(
            select(SyGroupFuncAuth).where(SyGroupFuncAuth.group_seq == audit.group_seq))]
        assert set(funcs) == {"SY.AUDIT.EXPORT", "FM.SEAL.EXPORT", "EX.EXPORT"}  # 모두 엑셀 기능


def test_audit_cannot_write_any_settings_screen_85(app, db, make_user):  # 8.5: 보안감사 계정은 01의 어느 관리 화면도 읽고쓰기가 없다
    audit = make_user("a1", ["AUDIT"])
    with db() as s:
        for p in s.scalars(select(SyProgram).where(SyProgram.all_staff == False)):  # noqa: E712
            a = screen_auth(s, _p(audit.user_seq), p.program_id)
            assert a.can_rw is False, p.program_id
        assert _bits(_auth(s, audit, "01-24")) == R  # 감사 기록은 읽고 내려받는다(엑셀은 기능 권한이 더 본다)


def test_audit_and_admin_groups_exclusive_85(app, db):  # 8.5: 권한을 주는 사람과 기록을 보는 사람을 나눈다(AUDIT ↔ SYSADMIN·APPRADMIN)
    with db() as s:
        groups = {g.group_cd: g for g in s.scalars(select(SyUserGroup))}
        excl = lambda cd: set((groups[cd].exclusive_with or "").split(","))  # noqa: E731
        assert excl("AUDIT") == {"SYSADMIN", "APPRADMIN"}
        assert "AUDIT" in excl("SYSADMIN") and "AUDIT" in excl("APPRADMIN")
        assert "SYSADMIN" not in excl("APPRADMIN")  # 결재관리자와 시스템관리자는 겸할 수 있다(3.5절)


def test_super_account_does_not_open_documents_85(app, db):  # 8.5: gwadmin(is_super)은 사원 화면(결재 문서가 있는 화면)에 권한이 없다
    with db() as s:
        admin = s.scalars(select(SyUser).where(SyUser.user_id == "gwadmin")).one()
        for pid in ("01-03", "01-04", "01-05", "01-06"):
            assert _bits(_auth(s, admin, pid)) == NONE
        assert core.in_group(admin.user_seq, "SYSADMIN") is False  # 그룹 구성원이 아니다(is_super로만 설정 탭)
        assert core.grade_cleared("gwadmin", "공개")["ok"] is False  # 사원이 아니라 등급 자격 판정도 거짓


def test_admin_groups_require_mfa_85(app, db):  # 8.5: 관리 그룹은 2단계 인증 필수(권한은 인증을 마친 세션에서만 쓰인다)
    with db() as s:
        assert all(_group(s, g).mfa_required for g in ("SYSADMIN", "APPRADMIN", "AUDIT"))
        assert not _group(s, "GENERAL").mfa_required
