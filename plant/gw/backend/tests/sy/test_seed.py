"""01 3절 기준정보 seed가 설계서 표의 행을 다 넣었는지(3.1~3.8절, 2.1절, 4.7절, 8.1·8.2절)."""

from __future__ import annotations

from datetime import time

from sqlalchemy import func, select

from plant_common import jobs
from plant_common.codes import code, code_name

from gw.modules.ifm.models import IfAccount
from gw.modules.sy.models import (
    SyCode, SyCodeMajor, SyEnv, SyExtKeyRule, SyFunc, SyGroupFuncAuth, SyGroupMenuAuth, SyJob, SyJobRun, SyLoginPolicy,
    SyProcMenu, SyProgExcept, SyProgram, SyRetention, SyShortcut, SyUser, SyUserGroup,
)

GW_MAJOR_COUNT = 30  # 1501~1530


def test_code_majors_3_2(db):  # 01 3.1·3.2: 그룹웨어 대분류 30개, 모두 고정, 코드 = 대분류 + 순번 3자리
    with db() as s:
        gw = list(s.scalars(select(SyCodeMajor).where(SyCodeMajor.code_owner == "GW", SyCodeMajor.owner_doc == "01")
                            .order_by(SyCodeMajor.major_cd)))  # 02 이후 문서의 대분류(25xx~)는 owner_doc이 다르다
        assert [m.major_cd for m in gw] == [f"15{i:02d}" for i in range(1, GW_MAJOR_COUNT + 1)]
        assert all(m.is_fixed and m.owner_doc == "01" for m in gw)
        assert code("1501", "잠김", session=s) == "1501003"
        assert code("1502", "미설정", session=s) == "1502001"
        assert code("1503", "2단계인증실패", session=s) == "1503007"
        assert code("1519", "수신", session=s) == "1519006"  # 예약유형
        assert code("1528", "작성 화면 열기 기록", session=s) == "1528014"
        assert code("1525", "보안감사", session=s) == "1525011"
        assert s.scalar(select(func.count()).select_from(SyCode).where(SyCode.major_cd == "1528")) == 14
        # 등급의 추가 열 `수준`
        assert s.get(SyCodeMajor, "1508").attr1_name == "수준"
        assert [s.get(SyCode, f"1508{i:03d}").attr1 for i in range(1, 5)] == ["1", "2", "3", "4"]


def test_erp_code_majors_3_2(db):  # 01 3.2 아래 표: ERP에서 받는 코드 2001~2006(code_owner = ERP)
    with db() as s:
        erp = list(s.scalars(select(SyCodeMajor).where(SyCodeMajor.code_owner == "ERP").order_by(SyCodeMajor.major_cd)))
        assert [m.major_cd for m in erp] == ["2001", "2002", "2003", "2004", "2005", "2006"]
        assert code("2001", "외부사원", session=s) == "2001002"
        assert code("2003", "퇴직", session=s) == "2003003"
        assert code_name("2005006", session=s) == "대표"


def test_numbering_rules_3_3(db):  # 01 3.3: 채번 규칙 넷
    with db() as s:
        rules = {r.rule_cd: r for r in s.scalars(select(SyExtKeyRule))}
        assert set(rules) == {"AP_DOC_ID", "AP_DOC_NO", "EX_DRAFT_NO", "FM_SEAL_USE"}
        r = rules["AP_DOC_NO"]
        assert (r.pattern, r.date_kind, r.serial_len, r.max_len, r.owner_doc) == ("(P)-(A)-(B)", "YYYY", 4, 30, "03")
        assert (rules["AP_DOC_ID"].pattern, rules["AP_DOC_ID"].date_kind, rules["AP_DOC_ID"].serial_len) == \
               ("GW(A)-(B)", "YYYYMMDD", 6)
        assert rules["EX_DRAFT_NO"].pattern == "EX(A)-(B)" and rules["FM_SEAL_USE"].pattern == "SEAL-(A)-(B)"
        assert all(x.auto_yn for x in rules.values())


def test_env_items_3_4(db):  # 01 3.4: 환경설정 항목
    with db() as s:
        envs = {e.env_key: e for e in s.scalars(select(SyEnv))}
        for key in ("sy.company_name", "sy.base_url", "sy.doc_retain_years", "acct.auto_create", "acct.setup_link_valid_min",
                    "acct.setup_link_daily_limit", "acct.login_next_prefixes", "og.root_name", "og.show_external",
                    "og.missing_hours", "og.page_size", "db.widget_rows", "db.count_refresh_sec", "att.retain_years",
                    "att.block_download_grade", "att.max_file_mb", "att.allowed_ext", "nt.smtp_enabled", "nt.smtp_host",
                    "nt.smtp_user", "nt.smtp_password", "nt.mail_from", "nt.remind_biz_days",
                    "nt.remind_interval_biz_days", "nt.remind_max", "nt.prereq_wait_min", "nt.inbox_hide_read_days",
                    "if.erp_base_url", "if.retry_max", "if.retry_first_min", "if.sig_skew_sec", "if.http_timeout_sec",
                    "if.body_log_mode", "if.hold_aged_hours", "if.key_valid_days", "if.key_expire_warn_days",
                    "if.key_overlap_max_min"):
            assert key in envs, key
        assert len([e for e in envs.values() if e.owner_doc == "01"]) == 37  # 02 이후 문서의 항목(fm.·al.)은 owner_doc이 다르다
        assert envs["acct.setup_link_valid_min"].env_value == "30" and envs["acct.setup_link_daily_limit"].env_value == "3"
        assert envs["att.block_download_grade"].env_value == code("1508", "대외비", session=s)
        assert envs["att.block_download_grade"].value_type == "code"
        assert envs["nt.smtp_password"].value_type == "secret" and envs["nt.smtp_enabled"].env_value == "0"
        assert envs["acct.login_next_prefixes"].env_value == \
            "/dashboard,/org,/approval/,/approval/compose/erp/,/settings/,/me"


def test_groups_and_accounts_3_5(db):  # 01 3.5: 권한그룹 넷과 시스템 계정 셋
    with db() as s:
        g = {x.group_cd: x for x in s.scalars(select(SyUserGroup))}
        assert set(g) == {"GENERAL", "APPRADMIN", "SYSADMIN", "AUDIT"}
        assert all(x.is_system for x in g.values())
        assert g["GENERAL"].is_auto and not g["GENERAL"].mfa_required
        assert all(g[c].mfa_required for c in ("APPRADMIN", "SYSADMIN", "AUDIT"))
        assert g["AUDIT"].exclusive_with == "SYSADMIN,APPRADMIN"
        assert g["SYSADMIN"].exclusive_with == "AUDIT" and g["APPRADMIN"].exclusive_with == "AUDIT"
        users = {u.user_id: u for u in s.scalars(select(SyUser))}
        # 시스템 계정은 셋뿐이다. 사람 계정은 조직 시연 seed(`og/seed`)가 따로 넣는다
        assert {uid for uid, u in users.items() if u.is_system} == {"gwadmin", "SYSTEM", "SYSTEM-ERP"}
        assert users["gwadmin"].is_super and users["gwadmin"].can_login and users["gwadmin"].emp_seq is None
        assert not users["SYSTEM"].can_login and not users["SYSTEM-ERP"].can_login
        assert not users["SYSTEM"].is_super and users["SYSTEM"].is_system
        assert users["SYSTEM"].pw_hash is None and code_name(users["SYSTEM"].pw_type) == "미설정"
        assert users["gwadmin"].pw_hash and "Admin" not in users["gwadmin"].pw_hash  # 해시만 둔다


def test_login_policy_5_11(db):  # 01 5.11: 로그인 정책 한 줄의 seed 값
    with db() as s:
        p = s.get(SyLoginPolicy, 1)
        assert (p.pw_min_len, p.pw_repeat_limit, p.pw_valid_days, p.fail_limit, p.reuse_limit) == (9, 3, 90, 5, 3)
        assert (p.req_digit, p.req_upper, p.req_lower, p.req_special) == (True, False, True, True)
        assert (p.session_timeout_min, p.lock_screen_min, p.dormant_days) == (30, 15, 90)
        assert (p.mfa_use, p.mfa_target, p.mfa_code_len, p.mfa_code_valid_min, p.mfa_fail_limit) == (True, "admin", 6, 5, 5)
        assert p.mfa_methods == code("1505", "E-mail", session=s)


def test_menus_and_programs_2_1(db):  # 01 2·2.1: 메뉴 묶음 여덟(+상단 탭)과 01 화면 25개
    with db() as s:
        menus = {m.proc_menu_cd: m.proc_menu_name for m in s.scalars(select(SyProcMenu))}
        assert menus == {"TOP": "상단 탭", "SY-USER": "사용자·권한", "SY-ORGFORM": "조직도 / 결재양식 설정",
                         "SY-ERPMAP": "ERP 연동 매핑 설정", "SY-SLIPFLD": "전표필드 연동정의", "SY-NOTICE": "알림 규칙 / 알림 연동",
                         "SY-AUDIT": "감사 로그 / 보관 정책", "SY-IF": "연동 관리", "SY-SYS": "시스템"}
        progs = {p.program_id: p for p in s.scalars(select(SyProgram))}
        progs = {k: v for k, v in progs.items() if k.startswith("01-")}  # 02 이후 문서의 화면은 그 문서의 seed가 더한다
        assert sorted(progs) == [f"01-{i:02d}" for i in range(1, 26)]
        seq = {m.proc_menu_cd: m.proc_menu_seq for m in s.scalars(select(SyProcMenu))}
        assert [p for p in progs if progs[p].all_staff] == [f"01-0{i}" for i in range(1, 7)]
        assert progs["01-01"].proc_menu_seq is None and progs["01-05"].proc_menu_seq is None
        assert progs["01-03"].proc_menu_seq == seq["TOP"] and progs["01-04"].proc_menu_seq == seq["TOP"]
        assert progs["01-07"].proc_menu_seq == seq["SY-USER"] and progs["01-12"].proc_menu_seq == seq["SY-ORGFORM"]
        assert progs["01-17"].proc_menu_seq == seq["SY-NOTICE"] and progs["01-18"].proc_menu_seq == seq["SY-AUDIT"]
        assert progs["01-21"].proc_menu_seq == seq["SY-IF"] and progs["01-23"].proc_menu_seq == seq["SY-SYS"]
        assert (progs["01-07"].api_prefix, progs["01-12"].api_prefix, progs["01-19"].api_prefix) == \
               ("sy/01-07", "og/01-12", "if/01-19")
        assert progs["01-17"].api_prefix == "nt/01-17" and progs["01-03"].api_prefix == "dashboard"
        assert code_name(progs["01-21"].screen_kind) == "처리" and code_name(progs["01-11"].screen_kind) == "설정"
        assert all(p.phase == 1 and p.use_yn for p in progs.values())


def test_screen_rights_8_1(db):  # 01 8.1: 묶음 권한 표와 01 화면 예외
    def level(row):
        return (row.can_rw, row.can_read, row.can_excel, row.can_print)

    RW, R, r = (True,) * 4, (False, True, True, False), (False, True, False, False)
    with db() as s:
        gid = {g.group_cd: g.group_seq for g in s.scalars(select(SyUserGroup))}
        mid = {m.proc_menu_cd: m.proc_menu_seq for m in s.scalars(select(SyProcMenu))}

        def got(g, m):
            row = s.get(SyGroupMenuAuth, (gid[g], mid[m]))
            return level(row) if row else None

        assert [got(g, "SY-USER") for g in ("GENERAL", "APPRADMIN", "SYSADMIN", "AUDIT")] == [None, None, RW, R]
        assert [got(g, "SY-ORGFORM") for g in ("GENERAL", "APPRADMIN", "SYSADMIN", "AUDIT")] == [None, RW, r, R]
        assert [got(g, "SY-NOTICE") for g in ("GENERAL", "APPRADMIN", "SYSADMIN", "AUDIT")] == [None, r, RW, R]
        assert [got(g, "SY-AUDIT") for g in ("APPRADMIN", "SYSADMIN", "AUDIT")] == [None, r, R]
        assert [got(g, "SY-IF") for g in ("APPRADMIN", "SYSADMIN", "AUDIT")] == [None, RW, R]
        assert [got(g, "SY-SYS") for g in ("APPRADMIN", "SYSADMIN", "AUDIT")] == [None, RW, r]
        assert got("APPRADMIN", "SY-ERPMAP") == RW and got("AUDIT", "SY-SLIPFLD") == R and got("SYSADMIN", "SY-ERPMAP") == r
        assert all(got("GENERAL", m) is None for m in mid)  # 일반은 관리 화면 묶음 권한이 없다

        def exc(pid, g):
            p = s.scalars(select(SyProgram).where(SyProgram.program_id == pid)).one()
            row = s.scalars(select(SyProgExcept).where(SyProgExcept.program_seq == p.program_seq,
                                                       SyProgExcept.group_seq == gid[g])).first()
            return level(row) if row else None

        assert exc("01-12", "SYSADMIN") == RW and exc("01-12", "APPRADMIN") == (False,) * 4
        assert exc("01-25", "SYSADMIN") == RW and exc("01-18", "SYSADMIN") == RW and exc("01-24", "SYSADMIN") == r


def test_func_rights_8_2(db):  # 01 8.2: 기능 권한(01 몫 8개, 02~04 몫 11개)
    with db() as s:
        funcs = {f.func_cd: f for f in s.scalars(select(SyFunc))}
        assert len(funcs) == 19
        for cd in ("SY.USER.RESET", "SY.AUTH.GRANT", "SY.GRADE.GRANT", "SY.POLICY.EDIT", "SY.JOB.RUN", "SY.AUDIT.EXPORT",
                   "IF.KEY.MANAGE", "IF.RESEND", "FM.FORM.NOHEAD", "AL.ABSENCE.OTHERS", "AP.LINE.CHANGE", "EX.EXPORT"):
            assert cd in funcs, cd
        gid = {g.group_seq: g.group_cd for g in s.scalars(select(SyUserGroup))}
        granted: dict[str, set[str]] = {}
        for a in s.scalars(select(SyGroupFuncAuth)):
            granted.setdefault(s.get(SyFunc, a.func_seq).func_cd, set()).add(gid[a.group_seq])
        assert granted["SY.USER.RESET"] == {"SYSADMIN"} and granted["SY.AUDIT.EXPORT"] == {"AUDIT"}
        assert granted["IF.RESEND"] == {"SYSADMIN"} and granted["FM.FORM.NOHEAD"] == {"APPRADMIN"}
        assert granted["EX.EXPORT"] == {"APPRADMIN", "AUDIT"} and granted["FM.SEAL.EXPORT"] == {"AUDIT"}
        prog = {p.program_seq: p.program_id for p in s.scalars(select(SyProgram))}
        assert prog[funcs["SY.USER.RESET"].program_seq] == "01-07" and prog[funcs["IF.RESEND"].program_seq] == "01-21"


def test_shortcuts_if_accounts_retention_3_6_to_3_8(db):  # 01 3.6·3.7·3.8
    with db() as s:
        sc = list(s.scalars(select(SyShortcut).order_by(SyShortcut.sort_order)))
        assert [(code_name(x.kind), x.label, x.url) for x in sc] == [
            ("시스템", "ERP", "https://erp.example.local/"), ("시스템", "PMS", "https://pms.example.local/"),
            ("시스템", "MES", "https://mes.example.local/")]
        acc = {a.account_id: a for a in s.scalars(select(IfAccount))}
        assert set(acc) == {"erp-to-gw", "gw-to-erp", "hub-to-gw", "hubx-to-gw"}  # 허브 계정 둘은 AI 02 1절
        assert acc["erp-to-gw"].allowed_if == "IF-GW-01,IF-GW-02,IF-GW-04,IF-GW-05"
        assert code_name(acc["erp-to-gw"].direction) == "받음" and code_name(acc["gw-to-erp"].direction) == "보냄"
        assert all(a.key_status == "없음" and a.key_hash is None and a.sig_key_enc is None and a.key_enc is None
                   for a in acc.values())  # 인증키 없이
        ret = {code_name(r.target_cd): r for r in s.scalars(select(SyRetention))}
        assert len(ret) == 14
        assert (ret["로그인 기록"].keep_value, ret["로그인 기록"].keep_unit, ret["로그인 기록"].min_value) == (2, "년", 1)
        assert (ret["계정 변경 기록"].keep_value, ret["계정 변경 기록"].min_value) == (5, 3)
        assert (ret["연동 대기열 본문"].keep_value, ret["연동 대기열 본문"].keep_unit, ret["연동 대기열 본문"].min_value) == (30, "일", 7)
        assert code_name(ret["연동 대기열 본문"].purge_kind) == "본문 비움"
        assert ret["결재 처리 이력"].keep_value is None and code_name(ret["결재 처리 이력"].purge_kind) == "정리 안 함"
        assert ret["직인 사용 기록"].keep_value is None and ret["첨부 파일"].keep_value is None
        assert code_name(ret["첨부 파일"].purge_kind) == "파일 삭제"
        assert ret["첨부 열람 기록"].keep_value == 10 and ret["첨부 열람 기록"].min_value == 10
        assert ret["작성 화면 열기 기록"].keep_value == 2


def test_jobs_4_7(db):  # 01 4.7: 예약 작업 표(01 12개 + 02~04 4개)와 매일 배치의 선행 관계
    with db() as s:
        jobs_ = {j.task_name: j for j in s.scalars(select(SyJob))}
        assert len(jobs_) == 16
        assert sum(1 for j in jobs_.values() if j.owner_doc == "01") == 12
        assert {k for k, j in jobs_.items() if j.owner_doc != "01"} == {"AL.DAILY", "EX.DRAFT.EXPIRE", "EX.DAILY", "AP.DAILY"}
        d = jobs_["IF.OUTBOX.DISPATCH"]
        assert code_name(d.job_kind) == "간격" and d.interval_min == 1
        assert jobs_["SY.SESSION.PURGE"].interval_min == 10 and jobs_["EX.DRAFT.EXPIRE"].interval_min == 5
        assert jobs_["SY.USER.EXPIRE"].run_time == time(0, 10) and jobs_["SY.USER.DORMANT"].run_time == time(1, 0)
        assert code_name(jobs_["SY.LOG.PURGE"].job_kind) == "매월" and jobs_["SY.LOG.PURGE"].run_day == 1
        assert jobs_["SY.LOG.PURGE"].run_time == time(3, 0) and jobs_["SY.ATTACH.PURGE"].run_time == time(3, 30)
        # 아침 배치: 점검 → 판정 → 리마인더 → 알림
        assert jobs_["SY.ORG.CHECK"].prereq_tasks is None and jobs_["IF.KEY.CHECK"].prereq_tasks is None
        assert jobs_["AL.DAILY"].prereq_tasks == "SY.ORG.CHECK" and jobs_["EX.DAILY"].prereq_tasks == "SY.ORG.CHECK"
        assert jobs_["AP.DAILY"].prereq_tasks == "SY.ORG.CHECK,AL.DAILY,EX.DAILY"
        assert jobs_["NT.REMIND"].prereq_tasks == "SY.ORG.CHECK,AP.DAILY"
        assert set(jobs_["NT.DAILY"].prereq_tasks.split(",")) == {"SY.ORG.CHECK", "IF.KEY.CHECK", "AL.DAILY", "EX.DAILY",
                                                                   "AP.DAILY", "NT.REMIND"}
        assert jobs_["NT.DAILY"].wait_max_min == 30 and jobs_["NT.DAILY"].run_time == time(8, 10)
        # 주말: 02 점검은 주말에도, 03·04 점검·리마인더·일일 알림은 건너뜀
        assert not jobs_["AL.DAILY"].skip_weekend
        assert all(jobs_[k].skip_weekend for k in ("AP.DAILY", "EX.DAILY", "NT.REMIND", "NT.DAILY"))
        assert all(j.timeout_action == "실행" for j in jobs_.values())


def test_unregistered_job_does_not_crash_runner(app, db, monkeypatch):  # 01 4.7: 처리가 등록되지 않은 작업을 만나도 실행기는 죽지 않는다
    assert "SY.ATTACH.PURGE" in jobs.JOBS
    monkeypatch.delitem(jobs.JOBS, "SY.ATTACH.PURGE")  # 작업 함수가 없는 상태를 만든다
    run_seq = jobs.run_task_now("SY.ATTACH.PURGE")
    with db() as s:
        run = s.get(SyJobRun, run_seq)
        assert code_name(run.gw_result) == "실패" and "등록되지 않은 처리" in run.gw_detail and run.error_count == 1
        assert code_name(run.run_kind) == "예약"
    jobs.run_due()  # 시각이 된 작업이 있어도 예외 없이 돈다
