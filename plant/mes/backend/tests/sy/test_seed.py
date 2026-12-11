"""01 기준 seed 검증: 코드(3.2), 채번 규칙(3.3), 환경설정(3.4), 그룹·시스템 계정(3.5), 프로그램(2절), 권한(8.1~8.3)."""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.codes import code

from mes.modules.sy.models import (
    SyCode, SyCodeMajor, SyDataAuth, SyEnv, SyExtKeyRule, SyFunc, SyGroupFuncAuth, SyGroupMenuAuth, SyJob,
    SyLoginPolicy, SyProcMenu, SyProcMenuItem, SyProgExcept, SyProgram, SyUser, SyUserGroup,
)
from mes.modules.sy.seed import s100_codes, s110_menus, s120_groups, s130_numbering, s140_env


def _count(s, model, *where):
    return s.scalar(select(func.count()).select_from(model).where(*where))


def test_mes_majors_1501_to_1535(db):  # 01 3.2
    with db() as s:
        mes = list(s.scalars(select(SyCodeMajor).where(SyCodeMajor.code_owner == "MES")
                             .where(SyCodeMajor.major_cd.like("15%")).order_by(SyCodeMajor.major_cd)))
        assert [m.major_cd for m in mes] == [str(n) for n in range(1501, 1536)]
        assert all(m.is_fixed and m.owner_doc == "01" for m in mes)
        expected_minors = sum(len(m[2]) for m in s100_codes.MES_MAJORS)
        assert _count(s, SyCode, SyCode.major_cd.like("15%")) == expected_minors == 156  # 155 + 상대시스템 1518 `허브`(AI 02 1절)


def test_minor_order_and_names(db):  # 01 3.2: 끝 3자리 = 표의 순서
    with db() as s:
        assert code("1501", "영구사용", session=s) == "1501001"
        assert code("1501", "영구중지", session=s) == "1501005"
        assert code("1503", "다른공장", session=s) == "1503010"
        assert code("1504", "퇴직·휴직", session=s) == "1504007"
        assert code("1530", "단말정지", session=s) == "1530014"
        assert code("1532", "불량원인", session=s) == "1532017"
        assert code("1535", "인증", session=s) == "1535002"


def test_grade_extra_column_level(db):  # 01 3.2 1511 추가 열 `수준`
    with db() as s:
        m = s.get(SyCodeMajor, "1511")
        assert (m.attr1_name, m.attr1_type) == ("수준", "number")
        assert [s.get(SyCode, f"1511{i:03d}").attr1 for i in range(1, 5)] == ["1", "2", "3", "4"]


def test_erp_received_majors_sample(db):  # 01 3.2 아래 표: ERP 코드는 code_owner ERP, 이름은 ERP seed 그대로
    with db() as s:
        erp = {m.major_cd: m for m in s.scalars(select(SyCodeMajor).where(SyCodeMajor.code_owner == "ERP"))}
        assert set(erp) == {"2001", "2002", "2003", "2006", "1101", "1102", "1104", "1105", "1107", "1111", "1114",
                            "6010", "6011", "6012", "6031", "6032", "6033", "6034", "6035", "6036"}
        assert erp["6011"].owner_doc == "02" and erp["6034"].owner_doc == "05"
        assert code("2001", "외부사원", session=s) == "2001002"
        assert code("2003", "재직", session=s) == "2003001"
        assert code("6033", "SW", session=s) == "6033003"
        assert code("6036", "재검사대기", session=s) == "6036003"
        assert code("2006", "NDE", session=s) == "2006011"
        assert code("1111", "현장창고", session=s) == "1111002"


def test_numbering_rules_15(db):  # 01 3.3
    with db() as s:
        rules = {r.rule_cd: r for r in s.scalars(select(SyExtKeyRule))}
        assert len(rules) == 15 == len(s130_numbering.RULES)
        assert rules["QI_INSP"].pattern == "QI-(A)-(B)" and rules["QI_INSP"].serial_len == 5
        assert rules["SY_TERM"].unit_c == "공장" and rules["SY_TERM"].pattern == "POP-(C)-(B)"
        assert rules["QI_ITP"].serial_len == 0 and rules["DB_BOOK"].pattern == "DB-(P)"
        assert rules["PP_RESULT"].owner_doc == "03" and rules["PP_RESULT"].date_kind == "YYYYMMDD"


def test_env_items(db):  # 01 3.4
    with db() as s:
        envs = {e.env_key: e for e in s.scalars(select(SyEnv))}
        keys = [k for _, k, *_ in s140_env.items(s)]
        assert set(keys) <= set(envs) and len(keys) == 38
        assert envs["sy.company_name"].env_value == s140_env.COMPANY_NAME and "(가칭)" in s140_env.COMPANY_NAME
        assert envs["pop.idle_logout_min"].env_value == "5"
        assert envs["doc.default_max_grade"].env_value == code("1511", "대외비", session=s)
        assert envs["doc.ext_max_grade"].env_value == code("1511", "사내", session=s)
        assert envs["nt.smtp_password"].value_type == "secret" and envs["nt.smtp_password"].env_value == ""


def test_groups_9_and_flags(db):  # 01 3.5
    with db() as s:
        gs = {g.group_cd: g for g in s.scalars(select(SyUserGroup))}
        assert list(gs) == [g[0] for g in s120_groups.GROUPS] and len(gs) == 9
        assert {k for k, g in gs.items() if g.pop_group} == {"FOREMAN", "WORKER", "INSPECTOR"}
        assert {k for k, g in gs.items() if g.allow_ext} == {"WORKER"}
        assert {k for k, g in gs.items() if g.is_system} == {"SYSADMIN", "AUDIT"}


def test_system_accounts_and_policy(db):  # 01 3.5, 5.11
    with db() as s:
        us = {u.user_id: u for u in s.scalars(select(SyUser).where(SyUser.is_system == True))}  # noqa: E712
        assert set(us) == {"mesadmin", "SYSTEM", "SYSTEM-ERP"}
        assert us["mesadmin"].is_super and us["mesadmin"].can_login and us["mesadmin"].worker_seq is None
        assert not us["SYSTEM"].can_login and not us["SYSTEM-ERP"].can_login
        assert all(u.pw_hash.startswith("$argon2id$") for u in us.values())  # 원문을 저장하지 않는다(6.0)
        p = s.get(SyLoginPolicy, 1)
        assert (p.pw_min_len, p.pw_repeat_limit, p.pw_valid_days, p.fail_limit, p.reuse_limit) == (9, 3, 90, 5, 3)
        assert (p.session_timeout_min, p.lock_screen_min, p.dormant_days) == (30, 15, 90)


def test_programs_38_and_api_prefix(db):  # 01 2절, 9.4
    with db() as s:
        ps = {p.program_id: p for p in s.scalars(select(SyProgram).where(SyProgram.owner_doc == "01"))}
        assert len(ps) == 38 == len(s110_menus.PROGRAMS)
        assert sum(1 for p in ps.values() if p.phase == 2) == 3
        assert ps["01-01"].proc_menu_seq is None and ps["01-23"].proc_menu_seq is None
        assert ps["01-07"].api_prefix == "sy/01-07" and ps["01-02"].api_prefix == "md/01-02"
        assert ps["01-24"].api_prefix == "nt/01-24" and ps["01-32"].api_prefix == "if/01-32"
        assert ps["01-34"].api_prefix == "md/01-34"
        pop = [p for p in ps.values() if p.program_id.startswith("P")]
        assert len(pop) == 4 and all(p.ext_access and p.api_prefix is None for p in pop)  # 8.1 끝
        assert not any(p.ext_access for p in ps.values() if not p.program_id.startswith("P"))
        menus = [m.proc_menu_name for m in s.scalars(select(SyProcMenu).order_by(SyProcMenu.sort_order))]
        assert menus == [m[1] for m in s110_menus.PROC_MENUS] and len(menus) == 7  # 개요 2.2


def test_proc_menu_figure(db):  # 01 4.1
    with db() as s:
        bas = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_name == "[MES] 기본정보")).one()
        items = list(s.scalars(select(SyProcMenuItem).where(SyProcMenuItem.proc_menu_seq == bas.proc_menu_seq)))
        assert len(items) == len(s110_menus.FIG_BAS)
        first = min(items, key=lambda i: i.serl)
        assert first.elem_kind == "연결" and len(first.link_to_serl.split(",")) == 7


def _menu_auth(s, group_cd, menu_name):
    g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == group_cd)).one()
    m = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_name == menu_name)).one()
    row = s.get(SyGroupMenuAuth, (g.group_seq, m.proc_menu_seq))
    return None if row is None else (row.can_rw, row.can_read, row.can_excel, row.can_print)


def test_menu_auth_matrix(db):  # 01 8.1 표
    with db() as s:
        assert _menu_auth(s, "SYSADMIN", "[MES] 기본정보") == (True, True, True, True)  # RW
        assert _menu_auth(s, "PRODCTL", "[MES] 기본정보") == (False, True, True, False)  # R
        assert _menu_auth(s, "FOREMAN", "[MES] 기본정보") == (False, True, False, False)  # r
        assert _menu_auth(s, "WORKER", "[MES] 현장공정") is None  # —
        assert _menu_auth(s, "QAMGR", "[MES] 추적·데이터북") == (True, True, True, True)
        assert _menu_auth(s, "AUDIT", "[MES] 연동관리") == (False, True, False, False)
        assert _menu_auth(s, "AUDIT", "[MES] 현장공정") is None
        assert _count(s, SyGroupMenuAuth) == sum(1 for lv in s120_groups.MATRIX.values() for x in lv if x)


def test_screen_exceptions_seed(db):  # 01 8.1 화면 예외
    with db() as s:
        def exc(pid, g):
            p = s.scalars(select(SyProgram).where(SyProgram.program_id == pid)).one()
            gr = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == g)).one()
            r = s.scalars(select(SyProgExcept).where(SyProgExcept.program_seq == p.program_seq,
                                                     SyProgExcept.group_seq == gr.group_seq)).first()
            return None if r is None else (r.can_rw, r.can_read, r.can_excel, r.can_print)

        assert exc("01-09", "PRODCTL") == (False, False, False, False)
        assert exc("01-30", "AUDIT") == (False, False, False, False)
        assert exc("01-02", "PRODCTL") == (True, True, True, True)
        assert exc("01-06", "PRODCTL") == (False, True, False, False)
        assert exc("01-25", "AUDIT") == (False, True, True, False) and exc("01-25", "SYSADMIN") == (False, True, False, False)
        assert exc("01-25", "QAMGR") == (False, False, False, False)
        assert exc("01-21", "QAMGR") == (False, True, False, False)
        assert exc("01-15", "PRODCTL") is None  # 예외 없는 화면은 폴더 값


def test_funcs_and_grants(db):  # 01 8.2 (01 몫)
    with db() as s:
        fs = {f.func_cd: f for f in s.scalars(select(SyFunc).where(SyFunc.owner_doc == "01"))}
        assert set(fs) == {f[0] for f in s120_groups.FUNCS} and len(fs) == 9
        assert fs["POP.LOGIN"].func_kind == "POP" and fs["SY.PIN.ISSUE"].func_kind == "SCR"

        def granted(fcd):
            q = (select(SyUserGroup.group_cd).join(SyGroupFuncAuth, SyGroupFuncAuth.group_seq == SyUserGroup.group_seq)
                 .where(SyGroupFuncAuth.func_seq == fs[fcd].func_seq))
            return set(s.scalars(q))

        assert granted("POP.LOGIN") == {"FOREMAN", "WORKER", "INSPECTOR"}
        assert granted("SY.PIN.ISSUE") == {"PRODCTL", "FOREMAN"}
        assert granted("MD.DOC.APPROVE.IS") == {"QAMGR"}


def test_data_auth_seed(db):  # 01 8.3 (공장 P1 행은 P1이 생긴 뒤 s299)
    with db() as s:
        pk, gk = code("1527", "공장", session=s), code("1527", "등급", session=s)
        rows = list(s.scalars(select(SyDataAuth)))
        gcd = {g.group_seq: g.group_cd for g in s.scalars(select(SyUserGroup))}
        all_read = {gcd[r.group_seq] for r in rows if r.auth_kind == pk and r.plant_seq is None}
        assert all_read == {"SYSADMIN", "AUDIT", "VIEWER"}
        grade = {gcd[r.group_seq]: r.max_grade for r in rows if r.auth_kind == gk}
        assert grade == {"QAMGR": code("1511", "통제기술", session=s), "WELDENG": code("1511", "통제기술", session=s)}


def test_jobs_seed_with_prereq(db):  # 01 4.8
    with db() as s:
        jobs = {j.task_name: j for j in s.scalars(select(SyJob).where(SyJob.owner_doc == "01"))}
        assert {"IF.OUTBOX.DISPATCH", "SY.MD.CHECK", "NT.DAILY", "SY.LOG.PURGE"} <= set(jobs)
        assert jobs["NT.DAILY"].wait_max_min == 30 and "RP.DAILY" in jobs["NT.DAILY"].prereq_tasks
        assert jobs["SY.SESSION.PURGE"].interval_min == 10 and jobs["SY.LOG.PURGE"].run_day == 1


def test_seed_helpers_are_idempotent(db):  # 다시 불러도 같은 값이면 오류 없이
    with db() as s:
        n_codes, n_rules = _count(s, SyCode), _count(s, SyExtKeyRule)
        s100_codes.run(s)
        s110_menus.run(s)
        s120_groups.run(s)
        s130_numbering.run(s)
        s140_env.run(s)
        assert _count(s, SyCode) == n_codes and _count(s, SyExtKeyRule) == n_rules
        assert _count(s, SyProgram, SyProgram.owner_doc == "01") == 38
