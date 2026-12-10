"""01이 제공하는 공통 처리(9.5절): `config`, `grade_level`, `audit`, `group_members`, `user_by_emp_no`, `system_user`, `dept_of`, `if_seq_ok`."""

from datetime import date, time

import pytest
from sqlalchemy import select

from plant_common import context as ctxmod
from plant_common.codes import code, code_name
from plant_common.errors import Invalid

from pms.modules.sy import services as sv
from pms.modules.sy.models import IfKeyState, SyAuditLog, SyConfig, SyUser, SyUserHist
from pms.modules.sy.seed.s130_config import add_config


# ---------------------------------------------------------------- config: 형식 변환


def test_config_converts_by_value_type(app, db):
    with db() as s:
        add_config(s, "TST.num", "시험", "숫자 설정", "숫자", 7, min_val=1, max_val=10)
        add_config(s, "TST.txt", "시험", "글 설정", "글", "안녕")
        add_config(s, "TST.time", "시험", "시각 설정", "시각", "09:30")
        add_config(s, "TST.yes", "시험", "예", "예아니오", True)
        add_config(s, "TST.no", "시험", "아니오", "예아니오", False)
        add_config(s, "TST.empty", "시험", "빈 값", "숫자", None)
        assert sv.config("TST.num", session=s) == 7 and isinstance(sv.config("TST.num", session=s), int)
        assert sv.config("TST.txt", session=s) == "안녕"
        assert sv.config("TST.time", session=s) == time(9, 30)
        assert sv.config("TST.yes", session=s) is True and sv.config("TST.no", session=s) is False
        assert sv.config("TST.empty", 42, session=s) == 42  # 비었으면 기본값
        assert sv.config("TST.missing", "d", session=s) == "d"  # 없으면 기본값
        assert s.get(SyConfig, "TST.yes").value_text == "1"  # 예아니오는 "1"/"0"


def test_config_secret_is_encrypted_and_decrypted(app, db):
    with db() as s:
        add_config(s, "TST.secret", "시험", "비밀", "비밀", "smtp-pass-123")
        row = s.get(SyConfig, "TST.secret")
        assert row.value_text is None and row.value_enc and b"smtp-pass-123" not in row.value_enc
        assert sv.config("TST.secret", session=s) == "smtp-pass-123"
        sv.set_config("TST.secret", "바뀐 비밀", session=s)
        assert sv.config("TST.secret", session=s) == "바뀐 비밀" and s.get(SyConfig, "TST.secret").value_text is None
        sv.set_config("TST.secret", "", session=s)
        assert sv.config("TST.secret", "없음", session=s) == "없음"


def test_config_list_and_seeded_values(app, db):
    with db() as s:
        assert sv.config_list("01.org.scope_duties", session=s) == ["팀장", "공장장", "본부장", "대표"]
        assert sv.config_list("01.login.mfa_groups", session=s) == ["SYSADMIN", "PARTNER"]
        assert sv.config("01.nt.daily_time", session=s) == time(9, 0) and sv.config("01.login.sso_use", session=s) is False
        assert sv.config("01.nt.smtp_password", "비었음", session=s) == "비었음"  # 설치 때 입력


def test_set_config_validates_type_and_range(app, db):
    with db() as s:
        with pytest.raises(Invalid):
            sv.set_config("01.login.pw_min_len", 5, session=s)  # 8~20
        with pytest.raises(Invalid):
            sv.set_config("01.login.pw_min_len", "abc", session=s)
        with pytest.raises(Invalid):
            sv.set_config("01.nt.daily_time", "아침", session=s)
        sv.set_config("01.login.pw_min_len", 12, session=s)
        sv.set_config("01.nt.daily_time", time(10, 5), session=s)
        sv.set_config("01.login.sso_use", True, session=s)
        assert sv.config("01.login.pw_min_len", session=s) == 12 and sv.config("01.nt.daily_time", session=s) == time(10, 5)
        assert sv.config("01.login.sso_use", session=s) is True
        with pytest.raises(LookupError):
            sv.set_config("NOPE", 1, session=s)


# ---------------------------------------------------------------- 보안등급 숫자값


def test_grade_level_uses_numeric_value_not_code(app, db):
    with db() as s:
        levels = {n: sv.grade_level(code("1008", n, session=s), session=s) for n in ("공개", "사내", "대외비", "통제기술")}
    assert levels == {"공개": 1, "사내": 2, "대외비": 3, "통제기술": 4}
    assert sv.grade_level(None) == 0 and sv.grade_level("") == 0 and sv.grade_level("9999999") == 0


def test_is_secret_binding_means_grade_3_or_more(app):
    from plant_common.system import cfg

    secret = cfg().is_secret
    assert secret(code("1008", "대외비")) and secret(code("1008", "통제기술"))
    assert not secret(code("1008", "사내")) and not secret(code("1008", "공개")) and not secret(None)


# ---------------------------------------------------------------- audit


def test_audit_accepts_event_name_or_code_and_reads_actor_from_context(make_user, db):
    u = make_user("au1", ["GENERAL"])
    with db() as s:
        with ctxmod.use(user_seq=u, actor_kind="user", actor_label="감사자", client_ip="10.0.0.9"):
            a = sv.audit("권한그룹구성원변경", "sy_role_group_member", 5, "GENERAL ← au1", {"x": 1}, {"x": 2}, "시험", pjt_seq=3, session=s)
        b = sv.audit(code("1014", "후속부서지정", session=s), "sy_dept", None, "부서", session=s)
        with ctxmod.use(actor_kind="if", actor_label="연동:erp-to-pms"):
            c = sv.audit("계정생성", "sy_user", 1, "x", session=s)
        rows = {r.audit_seq: r for r in s.scalars(select(SyAuditLog))}
    ra, rb, rc = rows[a], rows[b], rows[c]
    assert (ra.actor_kind, ra.actor_user_seq, ra.actor_label, ra.client_ip) == ("사용자", u, "감사자", "10.0.0.9")
    assert code_name(ra.event_cd) == "권한그룹구성원변경" and ra.target_table == "sy_role_group_member" and ra.target_seq == 5
    assert ra.target_label == "GENERAL ← au1" and ra.before_val == '{"x": 1}' and ra.after_val == '{"x": 2}'
    assert ra.reason == "시험" and ra.pjt_seq == 3 and ra.occurred_at is not None
    assert code_name(rb.event_cd) == "후속부서지정" and rb.actor_kind == "시스템" and rb.actor_label  # seed·배치도 시스템
    assert (rc.actor_kind, rc.actor_label) == ("연동", "연동:erp-to-pms")


def test_audit_unknown_event_is_an_error(app, db):
    with pytest.raises(LookupError):
        with db() as s:
            sv.audit("없는이벤트", "sy_user", 1, "x", session=s)


# ---------------------------------------------------------------- 사람·조직


def test_group_members_only_active_accounts(make_user, db):
    a, b, c = (make_user(x, ["AUDIT"]) for x in ("gm1", "gm2", "gm3"))
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.login_id == "gm2")).one().acct_status_cd = code("1006", "잠김", session=s)
        s.scalars(select(SyUser).where(SyUser.login_id == "gm3")).one().is_deleted = True
        # 시연 seed의 사람(윤가영 AUDIT, 서동민 SYSADMIN)도 구성원이다: 이 테스트가 만든 사람만 본다
        members = sv.group_members("AUDIT", session=s)
        assert a in members and b not in members and c not in members
        assert s.scalars(select(SyUser.user_seq).where(SyUser.login_id == "pmsadmin")).one() in sv.group_members("SYSADMIN", session=s)
    _ = (b, c)


def test_user_by_emp_no_and_system_user(make_user, db):
    u = make_user("X260999", ["PARTNER"], kind="협력업체")
    with db() as s:
        assert sv.user_by_emp_no("X260999", session=s) == u and sv.user_by_emp_no("NOPE", session=s) is None
        sysu, erp = sv.system_user("시스템", session=s), sv.system_user("시스템(ERP)", session=s)
        assert s.get(SyUser, sysu).login_id == "SYSTEM" and s.get(SyUser, erp).login_id == "SYSTEM-ERP"
        assert sv.system_user("SYSTEM", session=s) == sysu
        with pytest.raises(ValueError):
            sv.system_user("누군가", session=s)


def test_dept_of_reads_user_history_by_date(make_user, make_dept, db):
    d1, d2 = make_dept("TSTA", "옛 부서"), make_dept("TSTB", "새 부서")
    u = make_user("dp1", ["GENERAL"], dept_seq=d1)
    with db() as s:
        h = s.scalars(select(SyUserHist).where(SyUserHist.user_seq == u)).one()
        h.valid_to = date(2026, 12, 31)
        s.add(SyUserHist(user_seq=u, valid_from=date(2027, 1, 1), valid_to=date(9999, 12, 31), dept_seq=d2,
                         emp_status_cd=h.emp_status_cd, emp_type_cd=h.emp_type_cd, cause="동기화"))
    with db() as s:
        assert sv.dept_of(u, date(2026, 12, 31), session=s) == d1  # 조직 개편 전 날짜는 당시 부서
        assert sv.dept_of(u, date(2027, 1, 1), session=s) == d2
        assert sv.dept_of(u, session=s) in (d1, d2)  # 기본은 오늘
        assert sv.dept_of(u, date(2019, 1, 1), session=s) is None  # 이력 전
        assert sv.dept_of(sv.system_user("시스템", session=s), date(2027, 1, 1), session=s) is None  # 시스템 계정은 비운다


# ---------------------------------------------------------------- 연동 순서 거르기


def test_if_seq_ok_accepts_only_newer_sequences(db):
    with db() as s:
        assert sv.if_seq_ok("IF-PMS-08", "NCR-1", 3, session=s) is True  # 처음
        assert sv.if_seq_ok("IF-PMS-08", "NCR-1", 3, session=s) is False  # 같은 순번
        assert sv.if_seq_ok("IF-PMS-08", "NCR-1", 2, session=s) is False  # 오래된 순번
        assert sv.if_seq_ok("IF-PMS-08", "NCR-1", 4, session=s) is True
        assert sv.if_seq_ok("IF-PMS-08", "NCR-2", 1, session=s) is True  # 연동 키마다 따로
        assert sv.if_seq_ok("IF-PMS-06", "NCR-1", 1, session=s) is True  # 인터페이스마다 따로
        assert sv.if_seq_ok("IF-PMS-08", "NCR-1", None, session=s) is True  # 순번이 없으면 거르지 않는다
        assert s.get(IfKeyState, ("IF-PMS-08", "NCR-1")).last_seq == 4 and s.get(IfKeyState, ("IF-PMS-08", "NCR-1")).updated_at


def test_reexports_from_common():
    from plant_common import jobs
    from plant_common.integration import enqueue, hold_inbound, if_endpoint, release_hold

    assert sv.enqueue is enqueue and sv.hold_inbound is hold_inbound and sv.if_endpoint is if_endpoint
    assert sv.release_hold is release_hold and sv.job is jobs.job
    from plant_common.codes import code as c, code_name as n

    assert sv.code is c and sv.code_name is n
