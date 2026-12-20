"""기준 seed 대조(01 3.2·3.3·3.5·4.9·7.8·8.1절)와 추가 함수의 멱등성."""

from datetime import time

import pytest
from sqlalchemy import func, select

from plant_common.codes import code, code_name
from plant_common.security import verify_password

from pms.modules.sy.models import (
    IfAccount, NtRule, SyCode, SyCodeMajor, SyConfig, SyJob, SyMenu, SyMenuAuth, SyRoleGroup, SyRoleGroupMember, SyUser,
)
from pms.modules.sy.seed import s120_menus as menus
from pms.modules.sy.seed.s100_codes import Major, Minor, add_majors
from pms.modules.sy.seed.s110_groups import add_group
from pms.modules.sy.seed.s120_menus import add_menu, grant_menu
from pms.modules.sy.seed.s130_config import add_config
from pms.modules.sy.seed.s140_jobs import add_job
from pms.modules.sy.seed.s150_rules import add_rule


def _count(s, model):
    return s.scalar(select(func.count()).select_from(model))


def test_27_tables(app):
    from pms.db import Base

    # 01 기본관리의 테이블(`sy_`·`nt_`·`if_`)만 센다. 02~06 모듈의 테이블도 같은 Base에 올라온다.
    mine = [t for t in Base.metadata.tables if t.split("_")[0] in ("sy", "nt", "if")]
    assert len(mine) == 27
    for name in ("sy_holiday", "sy_data_change_log", "sy_ext_key_rule", "sy_attach_file"):
        assert name not in Base.metadata.tables  # 2차 달력과 공용 채번·첨부·변경 로그는 PMS에 없다


# ---------------------------------------------------------------- 3.2 코드


def test_3_2_major_codes(db):
    with db() as s:
        majors = {m.major_cd: m for m in s.scalars(select(SyCodeMajor)) if m.owner_doc == "01"}  # 02~06의 대분류는 그 문서가 더한다
        assert len(majors) == 27
        assert sorted(majors) == [f"10{i:02d}" for i in range(1, 17)] + [f"110{i}" for i in range(1, 6)] + [f"120{i}" for i in range(1, 7)]
        assert all(m.owner_doc == "01" for m in majors.values())
        # 고정·시스템: 1003·1004만 ERP에서 받는 값이라 둘 다 아니다
        assert [k for k, m in majors.items() if not (m.fixed_yn and m.system_yn)] == ["1003", "1004"]
        assert majors["1003"].ext_source == "ERP 2004" and majors["1004"].ext_source == "ERP 2005"
        # 소분류는 동기화가 더한다: 시연 seed(IF-PMS-01로 넘어온 모습)가 ERP 코드를 `ext_cd`로 둔 소분류를 만들어 두었다
        rows = s.scalars(select(SyCode).where(SyCode.major_cd.in_(["1003", "1004"]))).all()
        assert rows and all(c.ext_cd and c.ext_cd.startswith("200") for c in rows)
        assert {c.code_name for c in rows if c.major_cd == "1004"} >= {"팀원", "팀장", "대표"}


def test_3_2_minor_codes_numbering_and_values(db):
    with db() as s:
        assert code("1006", "사용", session=s) == "1006001" and code("1006", "중지", session=s) == "1006003"
        assert code("1013", "2단계인증실패", session=s) == "1013006"
        assert [c.code_name for c in s.scalars(select(SyCode).where(SyCode.major_cd == "1014").order_by(SyCode.code_cd))][:3] == [
            "계정생성", "계정상태변경", "비밀번호변경"]
        # 01이 넣는 감사 이벤트는 17개다. 그 뒤 번호는 다른 모듈이 더한 것(04의 산출물 이벤트 4개: gr/seed/s425_audit_codes).
        assert _count(s, select(SyCode).where(SyCode.major_cd == "1014", SyCode.code_cd <= "1014017").subquery()) == 17
        grades = {c.code_name: c.num_val for c in s.scalars(select(SyCode).where(SyCode.major_cd == "1008"))}
        assert grades == {"공개": 1, "사내": 2, "대외비": 3, "통제기술": 4}
        assert [c.code_name for c in s.scalars(select(SyCode).where(SyCode.major_cd == "1201"))] == ["ERP", "허브"]
        assert [c.code_name for c in s.scalars(select(SyCode).where(SyCode.major_cd == "1010").order_by(SyCode.code_cd))] == [
            "PM", "PL", "팀원", "PMO", "조회", "협력업체"]


# ---------------------------------------------------------------- 3.3 권한그룹


def test_3_3_groups(db):
    with db() as s:
        groups = {g.group_cd: g for g in s.scalars(select(SyRoleGroup))}
        assert sorted(groups) == sorted(["SYSADMIN", "EXEC", "PMO", "PM", "GENERAL", "PARTNER", "AUDIT"])
        assert all(g.is_system and g.use_yn for g in groups.values())
        assert {k: code_name(g.scope_cd) for k, g in groups.items()} == {
            "SYSADMIN": "참여 프로젝트", "EXEC": "전사", "PMO": "전사", "PM": "참여 프로젝트", "GENERAL": "참여 프로젝트",
            "PARTNER": "참여 프로젝트", "AUDIT": "참여 프로젝트"}
        assert {k for k, g in groups.items() if g.secret_excel_yn} == {"EXEC", "PMO"}
        assert {k for k, g in groups.items() if g.partner_allowed_yn} == {"PARTNER"}
        assert groups["SYSADMIN"].group_name == "시스템 관리자" and groups["AUDIT"].group_name == "보안감사"


# ---------------------------------------------------------------- 8.1 메뉴


EXPECTED_MENUS = (
    [f"DSH0{i}" for i in range(1, 6)] + [f"PRJ0{i}" for i in range(1, 8)] + [f"MFG0{i}" for i in range(1, 7)]
    + [f"MYW0{i}" for i in range(1, 4)] + [f"USR0{i}" for i in range(1, 4)] + [f"RPT0{i}" for i in range(1, 9)]
    + [f"SET{i:02d}" for i in range(1, 14)] + [f"PIN{i:02d}" for i in range(1, 16)])


def test_8_1_menu_codes_match_the_design(db):
    with db() as s:
        rows = {m.menu_cd: m for m in s.scalars(select(SyMenu))}
        assert sorted(k for k, m in rows.items() if m.up_menu_seq) == sorted(EXPECTED_MENUS)
        tops = {k: m for k, m in rows.items() if m.up_menu_seq is None}
        assert list(sorted(tops, key=lambda k: tops[k].sort_no)) == ["DSH", "PRJ", "PIN", "MFG", "MYW", "USR", "RPT", "SET"]
        assert {code_name(m.menu_kind_cd) for k, m in rows.items() if k.startswith("PIN")} == {"프로젝트 안 메뉴"}
        assert {code_name(m.menu_kind_cd) for k, m in rows.items() if k.startswith("SET")} == {"설정"}
        assert code_name(rows["DSH01"].menu_kind_cd) == "좌측 메뉴"


def test_8_1_phase_two_menus_are_off(db):
    off = {"DSH04", "DSH05", "PRJ02", "PRJ07", "MYW02", "MYW03", "USR03", "RPT03", "RPT04", "RPT05", "RPT06", "RPT07", "RPT08"}
    with db() as s:
        rows = {m.menu_cd: m for m in s.scalars(select(SyMenu)) if m.up_menu_seq}
        assert {k for k, m in rows.items() if m.phase == 2} == off
        assert {k for k, m in rows.items() if not m.use_yn} == off
        assert all(m.use_yn for k, m in rows.items() if k not in off)


def test_8_1_screen_ids_owner_docs_and_partner_menus(db):
    with db() as s:
        rows = {m.menu_cd: m for m in s.scalars(select(SyMenu))}
    assert (rows["PRJ04"].screen_id, rows["PRJ04"].owner_doc) == ("03-04", "03")
    assert (rows["SET11"].screen_id, rows["SET11"].owner_doc) == ("01-11", "01")
    assert (rows["SET06"].screen_id, rows["SET06"].owner_doc) == ("02-13", "02")
    assert (rows["SET08"].screen_id, rows["SET08"].owner_doc) == ("04-06", "04")
    assert (rows["PIN14"].screen_id, rows["PIN14"].owner_doc) == ("03-08", "03")
    assert (rows["RPT08"].screen_id, rows["RPT08"].owner_doc) == ("04-12", "04")
    assert (rows["MFG03"].screen_id, rows["MFG03"].owner_doc) == ("05-04", "05")
    assert rows["PRJ01"].url == "/project-center"
    assert {k for k, m in rows.items() if m.partner_ok_yn} == {"DSH03", "PRJ01", "MYW01", "PIN01", "PIN04", "PIN11"}


@pytest.mark.parametrize("menu_cd, groups", [
    ("DSH01", {"SYSADMIN", "EXEC", "PMO", "PM", "GENERAL"}),
    ("DSH03", {"SYSADMIN", "EXEC", "PMO", "PM", "GENERAL", "PARTNER", "AUDIT"}),
    ("DSH04", {"SYSADMIN", "EXEC", "PMO", "PM"}),
    ("PRJ01", {"SYSADMIN", "EXEC", "PMO", "PM", "GENERAL", "PARTNER"}),
    ("PRJ04", {"SYSADMIN", "PMO", "PM", "GENERAL"}),
    ("PRJ05", {"EXEC", "PMO", "PM"}),  # 시스템 관리자는 원가를 보지 않는다
    ("MYW02", {"SYSADMIN", "EXEC", "PMO", "PM", "GENERAL", "AUDIT"}),
    ("RPT01", {"SYSADMIN", "EXEC", "PMO", "PM"}),
    ("RPT03", {"EXEC", "PMO", "PM"}),
    ("RPT06", {"EXEC", "PMO", "PM", "GENERAL"}),
    ("SET01", {"SYSADMIN"}),
    ("SET06", {"SYSADMIN", "PMO"}),
    ("SET07", {"SYSADMIN", "PMO", "PM"}),
    ("SET12", {"SYSADMIN", "AUDIT"}),
    ("SET13", {"SYSADMIN"}),
    ("PIN01", {"SYSADMIN", "EXEC", "PMO", "PM", "GENERAL", "PARTNER", "AUDIT"}),
    ("PIN04", {"SYSADMIN", "EXEC", "PMO", "PM", "GENERAL", "PARTNER", "AUDIT"}),
    ("PIN02", {"SYSADMIN", "EXEC", "PMO", "PM", "GENERAL", "AUDIT"}),  # PARTNER를 뺀 모든 그룹
    ("PIN07", {"SYSADMIN", "EXEC", "PMO", "PM", "GENERAL", "AUDIT"}),
])
def test_8_1_menu_auth(db, menu_cd, groups):
    with db() as s:
        got = set(s.scalars(select(SyRoleGroup.group_cd).join(SyMenuAuth, SyMenuAuth.group_seq == SyRoleGroup.group_seq)
                            .join(SyMenu, SyMenu.menu_seq == SyMenuAuth.menu_seq).where(SyMenu.menu_cd == menu_cd)))
    assert got == groups


def test_8_1_top_level_menus_have_no_auth_rows_and_settings_always_for_sysadmin(db):
    with db() as s:
        top_auth = s.scalar(select(func.count()).select_from(SyMenuAuth).join(SyMenu, SyMenu.menu_seq == SyMenuAuth.menu_seq)
                            .where(SyMenu.up_menu_seq.is_(None)))
        assert top_auth == 0
        sysadmin = s.scalars(select(SyRoleGroup).where(SyRoleGroup.group_cd == "SYSADMIN")).one()
        for i in range(1, 14):
            m = s.scalars(select(SyMenu).where(SyMenu.menu_cd == f"SET{i:02d}")).one()
            assert s.get(SyMenuAuth, (m.menu_seq, sysadmin.group_seq)) is not None  # 5.7절 규칙 2


# ---------------------------------------------------------------- 3.5 설정


def test_3_5_config_seed(db):
    with db() as s:
        rows = {c.config_key: c for c in s.scalars(select(SyConfig)) if c.owner_doc == "01"}  # 02~06의 설정은 그 문서가 더한다
    assert len(rows) == 30 and all(k.startswith("01.") for k in rows)
    assert {c.value_type for c in rows.values()} == {"숫자", "글", "시각", "예아니오", "비밀"}
    r = rows["01.login.pw_min_len"]
    assert (r.value_text, r.min_val, r.max_val, r.config_group) == ("9", 8, 20, "로그인·비밀번호")
    assert rows["01.nt.smtp_password"].value_type == "비밀" and rows["01.nt.smtp_password"].value_enc is None
    assert rows["01.if.retry_first_sec"].value_text == "60" and rows["01.if.clock_skew_sec"].value_text == "300"
    assert rows["01.nt.prereq_wait_min"].value_text == "30" and rows["01.keep.if_payload_days"].value_text == "30"
    assert rows["01.site.base_url"].value_text == "https://pms.example.local"
    assert {c.config_group for c in rows.values()} == {"일반", "로그인·비밀번호", "조직·사용자", "알림·메일", "엑셀 다운로드", "연동", "기록 보관"}


# ---------------------------------------------------------------- 4.9 예약 작업


def test_4_9_jobs_and_morning_batch_order(db):
    with db() as s:
        jobs = {j.task_name: j for j in s.scalars(select(SyJob))}
    names12 = {"NT.DAILY", "NT.MAIL.SEND", "IF.OUTBOX.DISPATCH", "SY.SYNC.CHECK", "SY.SESSION.PURGE", "SY.LOG.PURGE", "WK.DELAY.JUDGE",
               "PJ.FORECAST", "gr.daily", "MF.DAILY", "PJ.STATUS", "rp_daily_snapshot"}
    assert names12 <= set(jobs)  # 02~06이 더한 다른 작업이 있을 수 있다
    daily = jobs["NT.DAILY"]
    assert daily.run_time == time(9, 0) and daily.wait_max_min == 30 and daily.timeout_action == "실행"
    assert daily.prereq_tasks == "WK.DELAY.JUDGE,PJ.FORECAST,gr.daily,MF.DAILY,PJ.STATUS,rp_daily_snapshot"
    assert {k: (j.run_time, j.prereq_tasks, j.owner_doc) for k, j in jobs.items() if k in (
        "WK.DELAY.JUDGE", "PJ.FORECAST", "gr.daily", "MF.DAILY", "PJ.STATUS", "rp_daily_snapshot")} == {
        "WK.DELAY.JUDGE": (time(6, 0), None, "03"), "PJ.FORECAST": (time(6, 0), "WK.DELAY.JUDGE", "02"),
        "gr.daily": (time(6, 0), "WK.DELAY.JUDGE", "04"), "MF.DAILY": (time(6, 0), "PJ.FORECAST", "05"),
        "PJ.STATUS": (time(6, 20), "PJ.FORECAST", "02"), "rp_daily_snapshot": (time(6, 30), "gr.daily,MF.DAILY,PJ.STATUS", "06")}
    assert (code_name(jobs["NT.MAIL.SEND"].job_kind_cd), jobs["NT.MAIL.SEND"].interval_min) == ("간격", 1)
    assert (code_name(jobs["IF.OUTBOX.DISPATCH"].job_kind_cd), jobs["IF.OUTBOX.DISPATCH"].interval_min) == ("간격", 1)
    assert jobs["SY.SYNC.CHECK"].run_time == time(8, 0) and jobs["SY.SESSION.PURGE"].interval_min == 10
    assert (code_name(jobs["SY.LOG.PURGE"].job_kind_cd), jobs["SY.LOG.PURGE"].run_day, jobs["SY.LOG.PURGE"].run_time) == ("매월", 1, time(3, 0))
    assert all(j.timeout_action == "실행" and j.use_yn for k, j in jobs.items() if k in names12)
    assert sum(1 for k, j in jobs.items() if k in names12 and j.owner_doc == "01") == 6


# ---------------------------------------------------------------- 7.8 알림 규칙


def test_7_8_seeded_rules(db):
    with db() as s:
        rules = {r.rule_cd: r for r in s.scalars(select(NtRule)) if r.owner_doc == "01"}  # 02~06의 규칙은 그 문서가 더한다
    assert sorted(rules) == sorted(["SY-ACCOUNT-NEW", "SY-PW-RESET", "SY-ACCOUNT-LOCKED", "SY-ADMIN-CHANGE", "SY-SECRET-DOWNLOAD",
                                    "SY-ROLE-REVIEW", "SY-OWNER-GONE", "SY-PM-GONE", "SY-MAIL-FAIL", "IF-FAILED", "IF-HOLD-AGED",
                                    "IF-SYNC-MISSING"])
    view = {k: (code_name(r.timing_cd), code_name(r.importance_cd), code_name(r.mail_group_cd), r.mail_yn, r.screen_yn, r.mandatory_yn)
            for k, r in rules.items()}
    assert view["SY-ACCOUNT-NEW"] == ("즉시", "보통", "단독", True, False, True)
    assert view["SY-ACCOUNT-LOCKED"] == ("즉시", "높음", "단독", False, True, False)
    assert view["SY-ADMIN-CHANGE"] == ("즉시", "높음", "단독", True, True, True)
    assert view["SY-SECRET-DOWNLOAD"] == ("즉시", "높음", "단독", False, True, True)
    assert view["SY-ROLE-REVIEW"] == ("일일", "보통", "일일 알림 메일", True, True, False)
    assert view["SY-OWNER-GONE"] == ("일일", "높음", "일일 알림 메일", True, True, True)
    assert view["SY-PM-GONE"] == ("즉시", "긴급", "단독", True, True, True)
    assert view["SY-MAIL-FAIL"] == ("즉시", "보통", "단독", False, True, False)
    assert view["IF-FAILED"] == ("즉시", "높음", "단독", True, True, True)
    assert view["IF-HOLD-AGED"] == ("일일", "보통", "일일 알림 메일", True, True, False)
    assert view["IF-SYNC-MISSING"] == ("일일", "높음", "일일 알림 메일", True, True, True)
    # 01의 즉시 규칙은 메일 묶음이 모두 단독, 일일 규칙은 일일 알림 메일. 일일 규칙만 대상 추출 처리 이름을 가진다
    assert all((v[0] == "즉시") == (v[2] == "단독") for v in view.values())
    assert {k for k, r in rules.items() if r.extractor} == {k for k, v in view.items() if v[0] == "일일"}
    assert all(r.line_tpl and r.title_tpl and r.link_tpl and r.owner_doc == "01" and r.use_yn for r in rules.values())
    assert not any("{temp_password}" in r.line_tpl for r in rules.values())  # 임시 비밀번호는 알림 기록에 남기지 않는다


# ---------------------------------------------------------------- 5.14 연동 계정, 3.4 시스템 계정


def test_5_14_if_accounts_have_no_keys(db):
    with db() as s:
        accts = {a.account_id: a for a in s.scalars(select(IfAccount))}
    assert sorted(accts) == ["erp-to-pms", "hub-to-pms", "hubx-to-pms", "pms-to-erp"]  # 허브 둘은 AI 02 1절
    recv, send = accts["erp-to-pms"], accts["pms-to-erp"]
    assert (code_name(recv.direction_cd), code_name(recv.peer_system_cd)) == ("받음", "ERP")
    assert (code_name(send.direction_cd), code_name(send.peer_system_cd)) == ("보냄", "ERP")
    assert recv.allowed_if.split(",") == ["IF-PMS-01", "IF-PMS-02", "IF-PMS-03", "IF-PMS-04", "IF-PMS-06", "IF-PMS-07", "IF-PMS-08",
                                          "IF-PMS-09", "IF-PMS-10"]
    assert send.allowed_if.split(",") == ["IF-PMS-04", "IF-PMS-05"] and send.base_url == "http://127.0.0.1:8100"
    assert all(a.key_hash is None and a.key_enc is None and a.use_yn for a in accts.values())
    assert (accts["hub-to-pms"].allowed_if, accts["hubx-to-pms"].allowed_if) == ("IF-AI-01,IF-AI-02,IF-AI-04", "IF-AI-11,IF-AI-12")
    assert all(code_name(accts[k].peer_system_cd) == "허브" and code_name(accts[k].direction_cd) == "받음"
               for k in ("hub-to-pms", "hubx-to-pms"))


def test_3_4_system_users(db):
    with db() as s:
        users = {u.login_id: u for u in s.scalars(select(SyUser))}
        assert {"SYSTEM", "SYSTEM-ERP", "pmsadmin"} <= set(users)  # 시연 조직·사용자(800번대 seed)도 들어 있다
        admin = users["pmsadmin"]
        assert verify_password(admin.pw_hash, "Admin!2026") and code_name(admin.pw_type_cd) == "정상"
        assert code_name(admin.user_kind_cd) == "시스템" and code_name(admin.acct_status_cd) == "사용" and admin.emp_no is None
        assert [g.group_cd for g in s.scalars(select(SyRoleGroup).join(SyRoleGroupMember).where(SyRoleGroupMember.user_seq == admin.user_seq))] == ["SYSADMIN"]
        for login_id, name in (("SYSTEM", "시스템"), ("SYSTEM-ERP", "시스템(ERP)")):
            assert users[login_id].user_name == name and users[login_id].pw_hash is None
            assert s.scalar(select(func.count()).select_from(SyRoleGroupMember).where(SyRoleGroupMember.user_seq == users[login_id].user_seq)) == 0


# ---------------------------------------------------------------- 추가 함수: 멱등


def test_add_majors_is_idempotent_and_extends(db):
    spec = Major("2999", "시험 대분류", ["가", Minor("나", num_val=5, ext_cd="X1"), ("다", 7)], fixed=False, system=False,
                 ext_source="ERP 9999", owner_doc="02")
    with db() as s:
        add_majors(s, [spec])
        add_majors(s, [spec])  # 두 번 불러도 같다
        mj = s.get(SyCodeMajor, "2999")
        assert (mj.major_name, mj.owner_doc, mj.fixed_yn, mj.system_yn, mj.ext_source) == ("시험 대분류", "02", False, False, "ERP 9999")
        rows = s.scalars(select(SyCode).where(SyCode.major_cd == "2999").order_by(SyCode.code_cd)).all()
        assert [(r.code_cd, r.code_name, r.num_val, r.ext_cd, r.sort_no) for r in rows] == [
            ("2999001", "가", None, None, 1), ("2999002", "나", 5, "X1", 2), ("2999003", "다", 7, None, 3)]
        add_majors(s, [Major("2999", "무시됨", ["라", "가"])])  # 대분류는 그대로, 없는 소분류만 다음 번호로
        assert s.get(SyCodeMajor, "2999").major_name == "시험 대분류"
        assert [r.code_cd for r in s.scalars(select(SyCode).where(SyCode.major_cd == "2999").order_by(SyCode.code_cd))][-1] == "2999004"
        assert code("2999", "나", session=s) == "2999002"  # 코드 캐시가 비워진다
    # 튜플(ERP 방식) 모양도 받는다
    with db() as s:
        add_majors(s, [Major("3999", "시험2", [("가", 1)])])
        assert code("3999", "가", session=s) == "3999001"
        assert s.get(SyCodeMajor, "3999").owner_doc == "03"  # 비우면 대분류 첫 자리


def test_add_config_job_rule_group_menu_grant_are_idempotent(db):
    with db() as s:
        a = add_config(s, "TST.k", "시험", "시험", "숫자", 1)
        assert add_config(s, "TST.k", "다른", "다른", "글", "x") is a and a.value_text == "1"
        with pytest.raises(ValueError):
            add_config(s, "TST.bad", "시험", "시험", "없는형식", 1)
        j = add_job(s, "시험 작업", "TST.JOB", "매일", time(5, 0), prereq=["A", "B"], wait_max_min=10, owner_doc="03")
        assert add_job(s, "다른", "TST.JOB", "간격", interval_min=3) is j
        assert (j.prereq_tasks, j.wait_max_min, j.owner_doc, j.timeout_action) == ("A,B", 10, "03", "실행")
        r = add_rule(s, "TST-NEW", "시험", "03", "즉시", "긴급", "단독", mandatory=True)
        assert add_rule(s, "TST-NEW", "다른", "04", "일일", "보통", "일일 알림 메일") is r and r.rule_name == "시험"
        g = add_group(s, "TSTG", "시험 그룹", "전사", secret_excel=True)
        assert add_group(s, "TSTG", "다른", "부서") is g and g.is_system is False and code_name(g.scope_cd) == "전사"
        m = add_menu(s, "TSTM", "시험 메뉴", "설정", owner_doc="03", phase=2)
        assert add_menu(s, "TSTM", "다른", "설정") is m and m.use_yn is False and m.phase == 2
        grant_menu(s, "TSTG", "TSTM")
        grant_menu(s, "TSTG", "TSTM")
        assert s.scalar(select(func.count()).select_from(SyMenuAuth).where(SyMenuAuth.menu_seq == m.menu_seq)) == 1


def test_menu_seed_table_matches_design_counts():
    assert sum(len(v) for v in menus.MENUS.values()) == 60 and len(menus.TOP) == 8
    assert all(len(p) == 7 for rows in menus.MENUS.values() for *_, p in rows if p is not None)
