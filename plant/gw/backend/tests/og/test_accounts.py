"""01 7.4 계정 자동 생성, 8.4 고용 형태별 계정 범위, 7.6 퇴직·휴직·복직·부서이동·직책변경, `@og_listener`와 `fire_og_events`."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from gw.modules.og import services as og
from gw.modules.og.models import OgEmp
from gw.modules.sy.models import (
    SyAccountChangeLog, SyAuthChangeLog, SyGradeClearance, SyPwSetupToken, SySession, SyUser, SyUserGroup, SyUserGroupMember,
)
from gw.modules.sy.services import end_user_sessions, user_can_login


def _user(db, emp_no):
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == emp_no)).first()
        if u is not None:
            s.expunge(u)
        return u


def _apply(db, row, rid="REQ-1"):
    with db() as s:
        return og.apply_row("employees", row, rid, session=s)


def _later(n=1):
    return f"2027-01-{4 + n:02d}T10:00:00"


# ---------------------------------------------------------------- 7.4 자동 생성

def test_account_auto_created_7_4(db, row_emp, mails):  # 7.4: 재직 내부사원을 처음 받으면 sy_user 생성(사번 = 사용자ID, 영구사용, 미설정, 자동)
    r = _apply(db, row_emp("T20001", "새사원"))
    assert r.status == "반영" and r.account_created
    u = _user(db, "T20001")
    assert u is not None and code_name(u.user_status) == "영구사용" and code_name(u.pw_type) == "미설정"
    assert u.created_kind == "자동" and u.pw_hash is None and u.can_login and not u.is_super and not u.is_system
    with db() as s:
        log = s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_seq == u.user_seq)).one()
        assert code_name(log.work_kind) == "생성"
        assert s.get(SyUser, log.actor_user_seq).user_id == "SYSTEM-ERP"  # 작업자는 SYSTEM-ERP
        assert code_name(s.get(SyUser, u.user_seq).pw_type) == "미설정"  # 비밀번호를 정하기 전에는 로그인 못 한다(7.3절 2번)
    assert mails() == []  # 반영 안에서는 메일을 보내지 않는다(커밋 뒤 fire_og_events)


def test_first_setup_link_sent_after_commit_7_4(db, row_emp, mails):  # 7.4: 이메일이 있으면 커밋 뒤 설정 링크(첫설정)
    r = _apply(db, row_emp("T20002", email="first@example.local"))
    assert [e["kind"] for e in r.events] == ["계정생성"]
    with db() as s:
        out = og.fire_og_events(r.events, session=s)
    assert out["setup_links"] == 1 and out["errors"] == []
    sent = mails("first@example.local")
    assert len(sent) == 1 and "/setup#" in sent[0].body
    with db() as s:
        tok = s.scalars(select(SyPwSetupToken).where(SyPwSetupToken.user_seq == _user(db, "T20002").user_seq)).one()
        assert tok.purpose == "첫설정" and tok.used_at is None and tok.expires_at > clock.now()


def test_no_email_calls_nomail_notice_7_4(db, row_emp, notices, mails):  # 7.4: 이메일이 없으면 SY-ACCOUNT-NOMAIL을 시스템관리자에게
    r = _apply(db, row_emp("T20003", email=None))
    assert r.account_created and r.events == []
    n = [c for c in notices if c["rule_cd"] == "SY-ACCOUNT-NOMAIL"]
    assert len(n) == 1 and n[0]["params"]["emp_no"] == "T20003"
    sysadmins = {u for u, _role in n[0]["recipients"]}
    with db() as s:
        seo = s.scalars(select(SyUser.user_seq).where(SyUser.user_id == "120015")).one()
    assert seo in sysadmins  # 시연 seed의 서동민(시스템관리자)


def test_external_gets_no_account_8_4(db, row_emp):  # 7.4·8.4: 외부직원(소속외근로자)은 계정을 만들지 않는다
    r = _apply(db, row_emp("X990010", dept=None, work_dept="D630", kind="외부사원", employ="소속외근로자", grade=None, duty=None))
    assert r.status == "반영" and not r.account_created and r.events == []
    assert _user(db, "X990010") is None


def test_not_active_first_receipt_gets_no_account_7_4(db, row_emp):  # 7.4: 재직이 아니면 만들지 않는다
    assert not _apply(db, row_emp("T20004", status="퇴직")).account_created
    assert not _apply(db, row_emp("T20005", status="휴직")).account_created
    assert _user(db, "T20004") is None and _user(db, "T20005") is None


def test_term_employee_account_8_4(db, row_emp):  # 8.4: 기간제는 기간사용, 사용종료일 = 퇴사일
    r = _apply(db, row_emp("T20006", employ="기간제", retire_date="2027-06-30"))
    u = _user(db, "T20006")
    assert code_name(u.user_status) == "기간사용" and u.use_to == date(2027, 6, 30) and r.warnings == []
    r2 = _apply(db, row_emp("T20007", employ="기간제"))  # 퇴사일이 없으면 비워 두고 경고
    assert _user(db, "T20007").use_to is None and any("퇴사일이 없어" in w for w in r2.warnings)


def test_regular_employee_account_is_permanent_8_4(db, row_emp):  # 8.4: 정규직은 영구사용
    _apply(db, row_emp("T20008"))
    u = _user(db, "T20008")
    assert code_name(u.user_status) == "영구사용" and u.use_to is None


def test_existing_account_not_touched_7_4(db, row_emp):  # 7.4: 이미 계정이 있으면 고치지 않는다
    _apply(db, row_emp("T20009"))
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "T20009")).one()
        u.fail_count, u.auth_review_reason = 2, "수동 메모"
    r = _apply(db, row_emp("T20009", "이름 바뀜", dept="D500", changed_at=_later()))
    assert r.status == "반영" and not r.account_created
    u = _user(db, "T20009")
    assert (u.fail_count, u.auth_review_reason, u.created_kind) == (2, "수동 메모", "자동")
    with db() as s:
        n = len(list(s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_seq == u.user_seq))))
    assert n == 1  # 생성 기록 하나뿐


def test_user_id_collision_warns_7_4(db, row_emp):  # 7.4: 같은 사용자ID가 있으면 만들지 않고 경고 "사용자ID 겹침 {사번}"
    with db() as s:
        s.add(SyUser(user_id="T20010", emp_seq=None, user_status=code("1501", "영구사용", session=s),
                     pw_type=code("1502", "미설정", session=s), created_kind="수동"))
    r = _apply(db, row_emp("T20010"))
    assert r.status == "반영" and not r.account_created and "사용자ID 겹침 T20010" in r.warnings


def test_auto_create_switch_7_4(db, row_emp):  # 7.4: `acct.auto_create`를 끄면 만들지 않는다
    from gw.modules.sy.services import env_set

    with db() as s:
        env_set("acct.auto_create", "0", session=s)
    assert not _apply(db, row_emp("T20011")).account_created


# ---------------------------------------------------------------- 7.6 퇴직·휴직·복직

def _prepare_user(db, row, *, groups=(), clearance=False, sessions=1, link=False):
    """계정이 있는 사원 + 그룹 구성원·등급 자격·열린 세션·쓰지 않은 설정 링크."""
    emp_no = row["emp_no"]
    r = _apply(db, row)
    assert r.account_created
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == emp_no)).one()
        u.pw_hash, u.pw_type = "x", code("1502", "인증", session=s)
        for g in groups:
            gs = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == g)).one()
            s.add(SyUserGroupMember(group_seq=gs.group_seq, user_seq=u.user_seq, reason="시험"))
        if clearance:
            e = s.scalars(select(OgEmp).where(OgEmp.emp_no == emp_no)).one()
            s.add(SyGradeClearance(emp_seq=e.emp_seq, sec_grade=code("1508", "통제기술", session=s), valid_from=date(2027, 1, 1),
                                   valid_to=date(2027, 12, 31), reason="시험", granted_by=u.user_seq, granted_at=clock.now()))
        for i in range(sessions):
            s.add(SySession(session_hash=f"{emp_no}-{i}".ljust(64, "0"), user_seq=u.user_seq, issued_at=clock.now(),
                            last_access_at=clock.now(), client_ip="127.0.0.1", user_agent="test"))
        if link:
            s.add(SyPwSetupToken(token_hash=f"tok-{emp_no}".ljust(64, "0"), user_seq=u.user_seq, purpose="첫설정", sent_to="a***",
                                 requested_at=clock.now(), requested_ip="", expires_at=clock.now() + timedelta(minutes=30)))
        return u.user_seq


def test_retire_blocks_account_7_6(db, row_emp):  # 7.6 → 퇴직: 영구중지(앞 상태 보관), 세션 종료, 링크 무효, 그룹 빼기, 등급 자격 회수
    uid = _prepare_user(db, row_emp("T30001", "퇴직자"), groups=("SYSADMIN", "APPRADMIN"), clearance=True, sessions=2, link=True)
    r = _apply(db, row_emp("T30001", "퇴직자", status="퇴직", changed_at=_later()))
    assert r.status == "반영" and [e["kind"] for e in r.events] == ["퇴직"]
    with db() as s:
        u = s.get(SyUser, uid)
        assert code_name(u.user_status) == "영구중지" and code_name(u.prev_status) == "영구사용"
        assert user_can_login(s, u) is False
        ss = list(s.scalars(select(SySession).where(SySession.user_seq == uid)))
        assert len(ss) == 2 and all(x.ended_at is not None and code_name(x.end_kind) == "퇴직·휴직" for x in ss)
        tok = s.scalars(select(SyPwSetupToken).where(SyPwSetupToken.user_seq == uid)).one()
        assert tok.expires_at < clock.now()  # 쓰지 않은 설정 링크 무효
        assert list(s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.user_seq == uid))) == []
        logs = list(s.scalars(select(SyAuthChangeLog).where(SyAuthChangeLog.target_user_seq == uid, SyAuthChangeLog.work_kind == "삭제")))
        assert len(logs) >= 2  # 그룹 구성원 둘(+ 등급 자격은 target_emp_seq로)
        assert all(s.get(SyUser, x.actor_user_seq).user_id == "SYSTEM-ERP" for x in logs)
        c = s.scalars(select(SyGradeClearance)).all()[-1]
        assert c.revoked_at is not None and "퇴직" in c.revoke_reason
        acc = [code_name(x.work_kind) for x in s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_seq == uid))]
        assert "상태변경" in acc


def test_leave_stops_account_but_keeps_groups_7_6(db, row_emp):  # 7.6 → 휴직: 영구중지, 세션 종료. 그룹과 등급 자격은 둔다
    uid = _prepare_user(db, row_emp("T30002"), groups=("SYSADMIN",), clearance=True, sessions=1, link=True)
    r = _apply(db, row_emp("T30002", status="휴직", changed_at=_later()))
    assert [e["kind"] for e in r.events] == ["휴직"]
    with db() as s:
        u = s.get(SyUser, uid)
        assert code_name(u.user_status) == "영구중지" and code_name(u.prev_status) == "영구사용"
        assert s.scalars(select(SySession).where(SySession.user_seq == uid)).one().ended_at is not None
        assert len(list(s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.user_seq == uid)))) == 1
        assert s.scalars(select(SyGradeClearance)).all()[-1].revoked_at is None
        assert s.scalars(select(SyPwSetupToken).where(SyPwSetupToken.user_seq == uid)).one().expires_at < clock.now()


def test_return_from_leave_restores_status_7_6(db, row_emp):  # 7.6 휴직 → 재직: 계정을 prev_status로 되돌린다
    uid = _prepare_user(db, row_emp("T30003", employ="기간제", retire_date="2027-12-31"))
    _apply(db, row_emp("T30003", employ="기간제", retire_date="2027-12-31", status="휴직", changed_at=_later(1)))
    r = _apply(db, row_emp("T30003", employ="기간제", retire_date="2027-12-31", status="재직", changed_at=_later(2)))
    assert [e["kind"] for e in r.events] == ["복직"]
    with db() as s:
        u = s.get(SyUser, uid)
        assert code_name(u.user_status) == "기간사용" and u.prev_status is None  # 앞 상태 그대로
        assert user_can_login(s, u) is True


def test_retired_back_to_active_warns_7_6(db, row_emp):  # 4.3: 퇴직은 되돌릴 수 없다 - 계정은 그대로 중지, 경고
    uid = _prepare_user(db, row_emp("T30004"))
    _apply(db, row_emp("T30004", status="퇴직", changed_at=_later(1)))
    r = _apply(db, row_emp("T30004", status="재직", changed_at=_later(2)))
    assert r.events == [] and any("퇴직자가 재직으로" in w for w in r.warnings)
    with db() as s:
        assert code_name(s.get(SyUser, uid).user_status) == "영구중지"


def test_erp_deleted_emp_with_account_is_retired_7_5(db, row_emp):  # 7.5 "삭제": 계정이 있는 사원이면 퇴직과 같은 계정 처리
    uid = _prepare_user(db, row_emp("T30005"), groups=("AUDIT",), sessions=1)
    r = _apply(db, {"emp_no": "T30005", "deleted": True, "changed_at": _later()})
    assert r.status == "반영" and [e["kind"] for e in r.events] == ["퇴직"]
    with db() as s:
        e = s.scalars(select(OgEmp).where(OgEmp.emp_no == "T30005")).one()
        assert e.erp_deleted is True
        u = s.get(SyUser, uid)
        assert code_name(u.user_status) == "영구중지" and user_can_login(s, u) is False
        assert list(s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.user_seq == uid))) == []


def test_status_change_log_and_og_status_changes_9_1(db, row_emp):  # 9.1 og_status_changes: 03 AP.DAILY가 놓친 퇴직·휴직을 다시 읽는다
    _apply(db, row_emp("T30006"))
    before = clock.now() - timedelta(seconds=5)
    _apply(db, row_emp("T30006", status="휴직", changed_at=_later(1)))
    _apply(db, row_emp("T30006", status="퇴직", changed_at=_later(2)))
    with db() as s:
        ch = [c for c in og.og_status_changes(before, session=s) if c["emp_no"] == "T30006"]
        assert [(c["from_status"], c["to_status"]) for c in ch] == [("재직", "휴직"), ("휴직", "퇴직")]
        assert all(isinstance(c["changed_at"], datetime) for c in ch)
        assert [c for c in og.og_status_changes(clock.now() + timedelta(days=1), session=s)] == []
        e = s.scalars(select(OgEmp).where(OgEmp.emp_no == "T30006")).one()
        assert e.status_changed_at is not None


# ---------------------------------------------------------------- 7.6 부서이동·직책변경

def test_dept_move_marks_auth_review_for_admin_group_7_6(db, row_emp, notices):  # 7.6: 관리 그룹 구성원이 부서를 옮기면 권한검토 표시와 알림
    uid = _prepare_user(db, row_emp("T30010", dept="D120"), groups=("APPRADMIN",))
    r = _apply(db, row_emp("T30010", dept="D110", changed_at=_later()))
    assert [e["kind"] for e in r.events] == ["부서이동"]
    with db() as s:
        u = s.get(SyUser, uid)
        assert u.auth_review_yn is True and u.auth_review_reason.startswith("부서이동 재무팀 → 인사팀 ")
        assert len(list(s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.user_seq == uid)))) == 1  # 그룹을 자동으로 바꾸지 않는다
    n = [c for c in notices if c["rule_cd"] == "SY-AUTH-REVIEW"]
    assert len(n) == 1
    roles = {role for _u, role in n[0]["recipients"]}
    assert roles == {"시스템관리자", "보안감사"}  # 시스템관리자와 보안감사에


def test_dept_move_of_plain_user_not_flagged_7_6(db, row_emp, notices):  # 일반 사원은 권한검토 대상이 아니다. 사건은 그대로 난다
    uid = _prepare_user(db, row_emp("T30011", dept="D120"))
    r = _apply(db, row_emp("T30011", dept="D110", changed_at=_later()))
    assert [e["kind"] for e in r.events] == ["부서이동"]
    with db() as s:
        assert s.get(SyUser, uid).auth_review_yn is False
    assert [c for c in notices if c["rule_cd"] == "SY-AUTH-REVIEW"] == []


def test_duty_change_event_7_6(db, row_emp):  # 9.1 @og_listener 사건 `직책변경`
    _apply(db, row_emp("T30012", duty="팀원"))
    r = _apply(db, row_emp("T30012", duty="팀장", changed_at=_later()))
    assert [e["kind"] for e in r.events] == ["직책변경"]
    ev = r.events[0]
    assert ev["before"]["duty_cd"] == code("2005", "팀원") and ev["after"]["duty_cd"] == code("2005", "팀장")
    assert ev["after"]["kind"] == "직책변경"


def test_first_receipt_has_no_events_7_6(db, row_emp):  # 처음 받는 사원은 사건이 없다(계정생성 말고)
    r = _apply(db, row_emp("T30013", dept="D110"))
    assert [e["kind"] for e in r.events] == ["계정생성"]


# ---------------------------------------------------------------- @og_listener · fire_og_events (4.2 ⑧, 7.6 4번)

def test_listeners_called_after_commit_with_before_after_7_6(db, row_emp):  # 7.6 4번: 등록된 처리를 (emp_no, before, after)로 부른다
    got = []
    og._LISTENERS.clear()  # 다른 문서(02·03)가 등록한 처리는 빼고 이 시험의 처리만 센다(끝나면 conftest가 되돌린다)

    @og.og_listener(["퇴직", "휴직"])
    def on_leave(emp_no, before, after):
        got.append(("leave", emp_no, before["work_status"], after["work_status"], after["kind"]))

    @og.og_listener("부서이동")
    def on_move(emp_no, before, after):
        got.append(("move", emp_no, before["dept_cd"], after["dept_cd"]))

    _apply(db, row_emp("T30020", dept="D120"))
    r1 = _apply(db, row_emp("T30020", dept="D110", changed_at=_later(1)))
    r2 = _apply(db, row_emp("T30020", dept="D110", status="휴직", changed_at=_later(2)))
    assert got == []  # 반영만으로는 부르지 않는다(커밋 뒤에 부른다)
    with db() as s:
        out = og.fire_og_events(r1.events + r2.events, session=s)
    assert out["listeners"] == 2 and out["errors"] == []
    assert got == [("move", "T30020", "D120", "D110"), ("leave", "T30020", "재직", "휴직", "휴직")]


def test_failing_listener_does_not_stop_others_7_6(db, row_emp):  # 처리 하나가 실패해도 나머지를 부르고 실패를 돌려준다(수신은 이미 커밋됐다)
    called = []
    og._LISTENERS.clear()  # 이 시험의 처리만 센다(끝나면 conftest가 되돌린다)

    @og.og_listener("직책변경")
    def broken(emp_no, before, after):
        raise RuntimeError("02 점검 실패")

    @og.og_listener("직책변경")
    def fine(emp_no, before, after):
        called.append(emp_no)

    _apply(db, row_emp("T30021", duty="팀원"))
    r = _apply(db, row_emp("T30021", duty="팀장", changed_at=_later()))
    with db() as s:
        out = og.fire_og_events(r.events, session=s)
    assert called == ["T30021"] and out["listeners"] == 1
    assert len(out["errors"]) == 1 and "02 점검 실패" in out["errors"][0]


def test_listener_kinds_validated_9_1():  # 사건 종류가 아니면 등록할 때 알린다
    import pytest

    with pytest.raises(ValueError):
        og.og_listener("입사")


def test_leaver_lines_notice_spot_7_6(db, row_emp, notices):  # 7.6 퇴직·휴직: SY-LEAVER-LINES를 부를 자리(결재관리자 그룹에게)
    _apply(db, row_emp("T30022"))
    r = _apply(db, row_emp("T30022", status="퇴직", changed_at=_later()))
    with db() as s:
        og.fire_og_events(r.events, session=s)
    n = [c for c in notices if c["rule_cd"] == "SY-LEAVER-LINES"]
    assert len(n) == 1 and n[0]["params"] == {"emp_no": "T30022", "kind": "퇴직"}
    assert {role for _u, role in n[0]["recipients"]} == {"결재관리자"}
