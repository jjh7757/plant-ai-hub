"""조직·사람 시연 seed (01 3.9절, 7.17절, 개요 10.1절): 행 수, 값, 계정, 권한그룹, 등급 자격, 2단계 인증 표시."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import func, select

from plant_common.codes import code, code_name

from gw.modules.og.models import OgBizUnit, OgDept, OgEmp
from gw.modules.og.seed.s310_people import DEMO_PASSWORD, NO_LOGIN
from gw.modules.sy.models import (
    SyAccountChangeLog, SyGradeClearance, SyUser, SyUserGroup, SyUserGroupMember,
)
from gw.modules.sy.services import group_members, in_group, user_can_login


def test_seed_row_counts_7_17(db):  # 7.17: 부서 21개(ERP 01 3.1절), 사업단위 4, 사원 23(내부 20 + 외부 3), 계정 20(+ 시스템 셋)
    with db() as s:
        assert s.scalar(select(func.count()).select_from(OgBizUnit)) == 4
        assert s.scalar(select(func.count()).select_from(OgDept)) == 21
        assert s.scalar(select(func.count()).select_from(OgEmp)) == 23
        assert s.scalar(select(func.count()).select_from(SyUser).where(SyUser.created_kind == "자동")) == 20
        assert s.scalar(select(func.count()).select_from(SyUser)) == 23  # + gwadmin·SYSTEM·SYSTEM-ERP
        assert s.scalar(select(func.count()).select_from(SyUserGroupMember)) == 3
        assert s.scalar(select(func.count()).select_from(SyGradeClearance)) == 2


def test_seed_depts_7_17(db):  # 7.17 부서 표: 코드·이름·상위·사업단위·부서장
    with db() as s:
        d = {x.dept_cd: x for x in s.scalars(select(OgDept))}
        assert (d["D100"].dept_name, d["D100"].up_dept_cd, d["D100"].biz_unit_cd, d["D100"].head_emp_no) == (
            "경영지원본부", None, "P1", "050001")
        assert (d["D120"].up_dept_cd, d["D120"].head_emp_no, d["D130"].head_emp_no) == ("D100", "090011", "110008")
        assert (d["D200"].biz_unit_cd, d["D210"].biz_unit_cd, d["D210"].up_dept_cd) == ("S1", "S1", "D200")
        assert (d["D300"].head_emp_no, d["D310"].head_emp_no, d["D310"].up_dept_cd) == ("070002", "080003", "D300")
        assert d["D500"].up_dept_cd is None and d["D500"].head_emp_no == "100009"  # 본부 아래가 아닌 독립 팀
        assert [d[c].dept_name for c in ("D610", "D620", "D630", "D640")] == ["생산관리팀", "제관팀", "용접팀", "조립팀"]
        assert d["D720"].dept_name == "NDE팀" and d["D720"].up_dept_cd == "D700"
        assert all(x.if_request_id == "SEED" and not x.gw_hide_yn and not x.erp_deleted and x.use_yn for x in d.values())
        assert not any(x.dept_cd.startswith("TD") for x in d.values())


def test_seed_people_3_9(db):  # 3.9 표: 사번·부서·직급·직책
    want = {"050001": ("강태호", "D100", "대표이사", "대표"), "070002": ("배성훈", "D300", "상무", "본부장"),
            "080003": ("정민아", "D310", "부장", "팀장"), "090011": ("임수빈", "D120", "부장", "팀장"),
            "100009": ("노은정", "D500", "차장", "팀장"), "110008": ("윤가영", "D130", "차장", "팀장"),
            "120015": ("서동민", "D130", "과장", "팀원"), "140019": ("조현우", "D120", "과장", "파트장"),
            "150012": ("김도윤", "D310", "대리", "팀원"), "200031": ("이하늘", "D500", "사원", "팀원"),
            "220018": ("황지민", "D120", "사원", "팀원")}
    with db() as s:
        emps = {e.emp_no: e for e in s.scalars(select(OgEmp))}
        for no, (name, dept, grade, duty) in want.items():
            e = emps[no]
            assert (e.emp_name, e.dept_cd, e.work_dept_cd, code_name(e.grade_cd), code_name(e.duty_cd)) == (name, dept, dept, grade, duty)
            assert code_name(e.work_status) == "재직" and code_name(e.emp_kind) == "내부사원"
            assert code_name(e.employ_type) == "정규직" and e.email.endswith("@example.local") and e.if_request_id == "SEED"
        assert emps["190027"].emp_name == "박서준" and emps["190027"].email == "seojun.park@example.local"
        assert {emps[n].office_tel for n in ("190027", "160022", "180041", "X250031")} == {"1631", "1632", "1633", "1640"}


def test_seed_external_song_7_17(db):  # 7.17: 송지호 `X250031` - 외부직원, 부서코드·근무부서 D630(ERP 실제 값), 이메일, 소속업체, 계정 없음
    with db() as s:
        e = s.scalars(select(OgEmp).where(OgEmp.emp_no == "X250031")).one()
        assert (e.emp_name, e.dept_cd, e.work_dept_cd, e.email, e.ext_company_name) == ("송지호", "D630", "D630", "jiho.song@example.local", "한울산업(주)")
        assert code_name(e.emp_kind) == "외부사원" and code_name(e.employ_type) == "소속외근로자" and e.grade_cd is None
        assert s.scalars(select(SyUser).where(SyUser.emp_seq == e.emp_seq)).first() is None
        assert s.scalars(select(SyUser).where(SyUser.user_id == "X250031")).first() is None


def test_seed_accounts_made_by_auto_create_3_9(db):  # 3.9: 계정은 7.4 자동 생성(사번 = 사용자ID, 영구사용, 인증), 계정 변경 기록 `생성`
    with db() as s:
        users = list(s.scalars(select(SyUser).where(SyUser.created_kind == "자동")))
        assert len(users) == 20  # 인사 담당 백다은 포함: 로그인할 일이 없어 시연 비밀번호만 없다(NO_LOGIN)
        for u in users:
            assert code_name(u.user_status) == "영구사용" and u.use_to is None
            if u.user_id in NO_LOGIN:
                assert not u.pw_hash  # 인사 담당: 계정은 7.4절 자동 생성이 만들고 시연 비밀번호는 주지 않았다
                continue
            assert code_name(u.pw_type) == "인증" and u.pw_hash and u.can_login
            assert u.use_to is None and not u.is_super and not u.is_system and u.auth_review_yn is False
            assert s.get(OgEmp, u.emp_seq).emp_no == u.user_id
        n = s.scalar(select(func.count()).select_from(SyAccountChangeLog).where(
            SyAccountChangeLog.work_kind == code("1506", "생성", session=s)))
        assert n == 20


def test_seed_sends_no_mail(app, mails):  # 시연 seed는 메일을 보내지 않는다(설정 링크는 커밋 뒤 fire_og_events의 몫)
    assert mails() == []


def test_seed_groups_3_9(db):  # 3.9: 일반(자동), 임수빈 결재관리자, 윤가영 보안감사, 서동민 시스템관리자
    with db() as s:
        uid = {u.user_id: u.user_seq for u in s.scalars(select(SyUser))}
        g = {x.group_cd: x.group_seq for x in s.scalars(select(SyUserGroup))}
        members = {(m.group_seq, m.user_seq) for m in s.scalars(select(SyUserGroupMember))}
        assert members == {(g["APPRADMIN"], uid["090011"]), (g["AUDIT"], uid["110008"]), (g["SYSADMIN"], uid["120015"])}
        assert group_members("APPRADMIN", session=s) == [uid["090011"]] and group_members("AUDIT", session=s) == [uid["110008"]]
        assert group_members("SYSADMIN", session=s) == [uid["120015"]]
        general = group_members("GENERAL", session=s)
        assert len(general) == 20 and uid["150012"] in general and uid["gwadmin"] not in general
        assert in_group(uid["090011"], "GENERAL", session=s) and in_group(uid["090011"], "APPRADMIN", mfa_done=True, session=s)
        assert not in_group(uid["150012"], "APPRADMIN", session=s)


def test_seed_mfa_enrolled_for_admin_groups_7_17(db):  # 7.17: 관리 그룹 구성원 셋은 2단계 인증 E-mail을 마쳤다(2026-02-02)
    with db() as s:
        done = {u.user_id for u in s.scalars(select(SyUser).where(SyUser.mfa_enrolled_at.is_not(None)))}
        assert done == {"090011", "110008", "120015"}
        assert s.scalars(select(SyUser).where(SyUser.user_id == "110008")).one().mfa_enrolled_at == datetime(2026, 2, 2, 9, 0)


def test_seed_grade_clearance_3_9(db):  # 3.9: 통제기술 열람 자격은 강태호·배성훈에게만(부여자 서동민, 2026-02-02, 사유)
    with db() as s:
        rows = list(s.scalars(select(SyGradeClearance)))
        who = {s.get(OgEmp, r.emp_seq).emp_no for r in rows}
        assert who == {"050001", "070002"}
        for r in rows:
            assert r.sec_grade == code("1508", "통제기술", session=s) and r.reason == "프로젝트 설계 기준서 결재"
            assert s.get(SyUser, r.granted_by).user_id == "120015" and r.granted_at.date() == date(2026, 2, 2)
            assert r.valid_from == date(2026, 2, 2) and r.valid_to == date(2027, 2, 1) and r.revoked_at is None


def test_seed_users_can_log_in_with_demo_password_3_9(login_as, client):  # 시연 계정은 DEMO_PASSWORD로 로그인한다(첫 비밀번호 설정을 마친 상태)
    c = login_as("150012", DEMO_PASSWORD)
    me = c.get("/api/v1/gw/auth/me").json()
    assert me["user"]["emp_no"] == "150012" and me["user"]["name"] == "김도윤" and me["user"]["rank_nm"] == "대리"
    r = client.post("/api/v1/gw/auth/login", json={"user_id": "X250031", "password": DEMO_PASSWORD})
    assert r.status_code != 200  # 외부직원은 계정이 없다


def test_seed_admin_group_login_needs_mfa_7_3(client, mails):  # 관리 그룹 구성원은 E-mail 인증번호를 거친다(윤가영 = 보안감사)
    r = client.post("/api/v1/gw/auth/login", json={"user_id": "110008", "password": DEMO_PASSWORD})
    assert r.status_code == 200 and r.json()["next"] == "mfa"
    assert mails("gayoung.yoon@example.local")


def test_seed_user_can_login_state_3_9(db):  # 로그인 가능 상태
    with db() as s:
        for u in s.scalars(select(SyUser).where(SyUser.created_kind == "자동")):
            assert user_can_login(s, u)
