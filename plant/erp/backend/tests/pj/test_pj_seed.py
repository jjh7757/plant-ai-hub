"""프로젝트 기준 seed: 코드 대분류, 프로그램·프로세스 메뉴·메뉴 항목, 그룹 권한(8.1절), 채번 규칙, 환경설정, 예약 작업, 결재 연동, 마스터 견본."""

from datetime import date

from sqlalchemy import func, select

from plant_common import context as ctxmod
from plant_common.codes import code
from plant_common.numbering import next_no
from plant_common.web.principal import Principal

from erp.modules.pj.models import (
    PjBudgetAcct, PjGrade, PjItemDefault, PjMhUnit, PjPosition, PjProject, PjReportPeriod, PjType,
)
from erp.modules.pj.seed import s619_pj_master
from erp.modules.sy.models import (
    SyApprDocProg, SyEnv, SyExtKeyRule, SyJob, SyMajorCode, SyMinorCode, SyProcMenu, SyProcMenuItem, SyProgram, SyUserGroup,
)
from erp.modules.sy.services import screen_auth

PJ_MENUS = [f"PJT-{i:03d}" for i in range(1, 11)]


def _programs(s):
    return list(s.scalars(select(SyProgram).where(SyProgram.program_id.like("FrmWPJ%"))))


def test_majors_7001_7013(db):  # 02 3.3 대분류 13개
    with db() as s:
        majors = {m.major_cd: m for m in s.scalars(select(SyMajorCode).where(SyMajorCode.major_cd.like("70%")))}
        assert sorted(majors) == [f"70{i:02d}" for i in range(1, 14)]
        assert majors["7010"].major_name == "프로젝트자재조달구분" and majors["7001"].is_fixed and not majors["7010"].is_fixed
        minors = {m.minor_cd: m.minor_name for m in s.scalars(select(SyMinorCode).where(SyMinorCode.major_cd.like("70%")))}
        assert minors["7001002"] == "예산투입진행률" and minors["7003002"] == "확정" and minors["7011004"] == "사급출고"
        assert minors["7010003"] == "BOM 조회" and minors["7013002"] == "주차"
        assert len(minors) == 40
        assert code("7003", "완료", session=s) == "7003003"


def test_7010_flags_are_extra_columns(db):  # 3.3: 네 플래그는 대분류별 추가 열
    with db() as s:
        mj = s.get(SyMajorCode, "7010")
        assert [getattr(mj, f"attr{i}_name") for i in range(1, 5)] == ["구매여부", "외주여부", "phantom Item", "생산의뢰여부"]
        assert mj.attr5_name is None and {getattr(mj, f"attr{i}_type") for i in range(1, 5)} == {"check"}
        flags = {m.minor_name: tuple(getattr(m, f"attr{i}") for i in range(1, 5))
                 for m in s.scalars(select(SyMinorCode).where(SyMinorCode.major_cd == "7010"))}
        assert flags == {"전용자재": ("1", "0", "0", "0"), "공용자재": ("1", "0", "0", "0"), "BOM 조회": ("0", "0", "1", "0"),
                         "사내제작": ("0", "0", "0", "1"), "외주제작": ("0", "1", "0", "0")}


def test_programs_50_by_phase(db):  # 2절: 50개(1차 31, 2차 19). S30은 06이 만든다
    with db() as s:
        progs = _programs(s)
        assert len(progs) == 50
        assert sum(p.phase == 1 for p in progs) == 31 and sum(p.phase == 2 for p in progs) == 19
        by_id = {p.program_id: p for p in progs}
        p = by_id["FrmWPJProject"]
        assert p.program_name == "프로젝트입력" and p.api_prefix == "/api/v1/pj/FrmWPJProject" and p.route == "/pj/FrmWPJProject"
        assert by_id["FrmWPJProjectRev"].screen_kind == code("1014", "팝업") and p.screen_kind == code("1014", "입력")
        assert by_id["FrmWPJInvoice"].phase == 1 and by_id["FrmWPJTaxBillBill"].phase == 2
        assert by_id["FrmWPJProgSales"].phase == 2 and by_id["FrmWPJResMhList"].phase == 2
        assert all(p.main_menu == code("1021", "프로젝트") for p in progs)


def test_process_menus_and_items(db):  # 2.2: 프로세스 메뉴 10개
    with db() as s:
        menus = {m.proc_menu_id: m for m in s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id.like("PJT-%")))}
        assert sorted(menus) == PJ_MENUS
        assert menus["PJT-001"].proc_menu_name == "[PJT] 기본정보" and menus["PJT-008"].proc_menu_name == "[PJT영업] 매출청구(내수)"
        assert menus["PJT-010"].bundle == code("1012", "적기 마감") and menus["PJT-001"].bundle == code("1012", "기본정보")
        # 06이 `[PJT] 실행예산/ISSUE`에 프로젝트예산대비실적현황을 더하므로 02 화면(FrmWPJ…)만 센다
        count = lambda mid: s.scalar(select(func.count()).select_from(SyProcMenuItem).join(  # noqa: E731
            SyProgram, SyProgram.program_seq == SyProcMenuItem.program_seq).where(
            SyProcMenuItem.proc_menu_seq == menus[mid].proc_menu_seq, SyProgram.program_id.like("FrmWPJ%")))
        assert [count(m) for m in PJ_MENUS] == [14, 5, 7, 3, 2, 3, 7, 6, 2, 1]
        prog = {p.program_id: p.program_seq for p in _programs(s)}
        # S14는 기본정보와 적기 마감 두 메뉴에, 팝업 S16은 어느 메뉴에도 없다
        in_menus = lambda pid: s.scalar(select(func.count()).select_from(SyProcMenuItem).where(  # noqa: E731
            SyProcMenuItem.program_seq == prog[pid]))
        assert in_menus("FrmWPJClose") == 2 and in_menus("FrmWPJProjectRev") == 0 and in_menus("FrmWPJProject") == 1
        # 판단 아이콘(프로그램 없는 항목)과 동일 모듈 이동
        names = {i.disp_name for i in s.scalars(select(SyProcMenuItem).where(SyProcMenuItem.program_seq.is_(None),
                 SyProcMenuItem.proc_menu_seq.in_([m.proc_menu_seq for m in menus.values()])))}
        assert names == {"◇매출대상", "◇구매/외주/사내제작", "◇매출인식기준", "[PJT영업] 매출청구(내수)"}


def test_menu_api_shows_phase1_as_not_ready(admin):  # 화면 코드가 아직 없어 메뉴에서는 "준비 중"(implemented false)
    r = admin.get("/api/v1/sy/menu").json()
    main = next(n for n in r["menu"] if n["name"] == "프로젝트")
    pj_menus = [c for c in main["children"] if c["id"].startswith("PJT-")]
    assert [c["id"] for c in pj_menus] == PJ_MENUS
    screens = [sc for c in pj_menus for sc in c["children"] if sc["program_id"].startswith("FrmWPJ")]  # 06이 더한 화면은 뺀다
    assert len(screens) == 31 - 1 + 1  # 1차 31개에서 팝업 S16을 빼고 S14가 두 번
    assert len({sc["program_id"] for sc in screens}) == 30
    assert not any(sc["implemented"] for sc in screens)
    assert all(sc["api_prefix"].startswith("/api/v1/pj/FrmWPJ") for sc in screens)


def _principal(s, group_name):
    g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == group_name)).one()
    return Principal(user_seq=0, user_id="t", group_seqs=(g.group_seq,))


# 8.1절 표(PMO·PM은 `프로젝트` 그룹, 구매·자재는 `구매/수입`)
TABLE_81 = {
    "PJT-001": {"프로젝트": "RW", "영업/수출": "R", "구매/수입": "R", "회계": "R", "원가": "R"},
    "PJT-002": {"프로젝트": "RW", "영업/수출": "RW", "구매/수입": "R", "회계": "R", "원가": "R"},
    "PJT-003": {"프로젝트": "RW", "영업/수출": "", "구매/수입": "", "회계": "", "원가": "R"},
    "PJT-004": {"프로젝트": "RW", "영업/수출": "R", "구매/수입": "R", "회계": "R", "원가": "R"},
    "PJT-005": {"프로젝트": "RW", "영업/수출": "", "구매/수입": "", "회계": "R", "원가": "R"},
    "PJT-006": {"프로젝트": "RW", "영업/수출": "", "구매/수입": "RW", "회계": "", "원가": "R"},
    "PJT-007": {"프로젝트": "R", "영업/수출": "", "구매/수입": "RW", "회계": "", "원가": "R"},
    "PJT-008": {"프로젝트": "R", "영업/수출": "RW", "구매/수입": "", "회계": "RW", "원가": "R"},
    "PJT-009": {"프로젝트": "R", "영업/수출": "RW", "구매/수입": "", "회계": "RW", "원가": "R"},
    "PJT-010": {"프로젝트": "R", "영업/수출": "", "구매/수입": "", "회계": "", "원가": "RW"},
}


def test_group_auth_matches_81(db):  # 02 8.1 권한 표
    first_program = {}
    with db() as s:
        for mid in PJ_MENUS:
            it = s.scalars(select(SyProcMenuItem).join(SyProcMenu, SyProcMenu.proc_menu_seq == SyProcMenuItem.proc_menu_seq)
                           .where(SyProcMenu.proc_menu_id == mid, SyProcMenuItem.program_seq.is_not(None))
                           .order_by(SyProcMenuItem.serl)).first()
            first_program[mid] = s.get(SyProgram, it.program_seq).program_id
        for mid, row in TABLE_81.items():
            pid = first_program[mid]
            for gname, lv in row.items():
                if mid == "PJT-001":
                    pid = "FrmWPJType"  # 예외 없는 화면으로 본다
                if mid == "PJT-010" and gname not in ("프로젝트", "원가"):
                    continue  # S14는 기본정보 메뉴에도 있어 그 메뉴의 읽기 권한이 합쳐진다
                a = screen_auth(s, _principal(s, gname), pid)
                assert (a.can_read, a.can_rw) == (bool(lv), lv == "RW"), (mid, gname, lv, pid)


def test_cost_group_writes_only_budget_structure(db):  # 8.1: 원가는 기본정보에서 예산구조만 읽고쓰기
    with db() as s:
        cost = _principal(s, "원가")
        assert screen_auth(s, cost, "FrmWPJBudgetAcct").can_rw and screen_auth(s, cost, "FrmWPJBudgetStruct").can_rw
        assert screen_auth(s, cost, "FrmWPJType").can_read and not screen_auth(s, cost, "FrmWPJType").can_rw
        assert screen_auth(s, cost, "FrmWPJAuth").can_read and not screen_auth(s, cost, "FrmWPJAuth").can_rw


def test_super_auth_screen_is_read_only_for_groups(db):  # 3.8·S13: 등록·삭제는 Administrator 그룹만
    with db() as s:
        pm = _principal(s, "프로젝트")
        assert screen_auth(s, pm, "FrmWPJAuth").can_rw
        sa = screen_auth(s, pm, "FrmWPJSuperAuth")
        assert sa.can_read and not sa.can_rw
        admin = Principal(user_seq=0, user_id="a", is_admin=True)
        assert screen_auth(s, admin, "FrmWPJSuperAuth").can_rw


def test_cost_group_created_once(db):  # 06도 `원가` 그룹을 더하므로 한 번만 있어야 한다
    with db() as s:
        assert s.scalar(select(func.count()).select_from(SyUserGroup).where(SyUserGroup.group_name == "원가")) == 1


def test_numbering_rules(db):  # 4.5: 프로젝트번호(01) + 아홉 규칙
    with db() as s:
        rules = {r.rule_cd: r for r in s.scalars(select(SyExtKeyRule))}
        mine = ["PJ_BUDGET", "PJ_COST", "PJ_OUT_REQ", "PJ_OUT", "PJ_RET", "SL_PJT_PROG", "SL_PJT_INV", "SL_PJT_TAX", "SL_PJT_RCPT"]
        assert all(c in rules for c in mine) and "PJT_NO" in rules
        assert all(rules[c].pattern == "(A)(B)" and rules[c].serial_len == 4 and rules[c].date_kind == code("1017", "YYYYMMDD") for c in mine)
    with ctxmod.use(user_seq=None, actor_kind="system", actor_label="t"), db() as s:
        assert next_no("PJ_BUDGET", date(2026, 12, 7), session=s) == "202612070001"  # 예: 실행예산번호
        assert next_no("PJ_BUDGET", date(2026, 12, 7), session=s) == "202612070002"
        assert next_no("SL_PJT_INV", date(2027, 9, 30), session=s) == "202709300001"
        s.rollback()


def test_env_items(db):  # 3.9: 프로젝트 노드 세 항목
    with db() as s:
        envs = {e.env_key: e for e in s.scalars(select(SyEnv).where(SyEnv.env_node == "프로젝트"))}
        assert {k: e.env_value for k, e in envs.items()} == {"PJ_CC_NAME_BASIS": "프로젝트번호", "PJ_MH_BASE_UNIT": "Man/Hour",
                                                              "PJ_RES_INPUT_UNIT": "월별"}
        assert all(e.owner_doc == "02" for e in envs.values())


def test_job_row(db):  # 9: IF-PMS-10 실적공수 매일 밤
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "IF-PMS-10.DAILY")).one()
        assert j.job_kind == code("1011", "매일") and j.owner_doc == "02" and j.run_time is not None


def test_appr_budget_program_linked(db):  # 결재 연동 문서 PjtBudget의 화면 연결
    with db() as s:
        rows = list(s.scalars(select(SyApprDocProg)))
        prog = s.scalars(select(SyProgram).where(SyProgram.program_id == "FrmWPJBudget")).one()
        mine = [r for r in rows if r.program_seq == prog.program_seq]
        assert len(mine) == 1 and (mine[0].seq_ctrl_name, mine[0].no_ctrl_name, mine[0].head_table) == ("budget_seq", "budget_no", "pj_budget")


def test_master_samples(db):  # 3.4·3.5·3.2·3.7
    with db() as s:
        units = {u.unit_name: (u.conv_num, u.conv_den, u.is_base) for u in s.scalars(select(PjMhUnit))}
        assert units == {"Man/Hour": (1, 1, True), "Man/Day": (8, 1, False), "Man/Month": (160, 1, False)}
        assert [p.position_name for p in s.scalars(select(PjPosition).order_by(PjPosition.position_seq))] == [
            "PM", "설계", "구매", "제작관리", "품질", "시운전"]
        assert [g.grade_name for g in s.scalars(select(PjGrade).order_by(PjGrade.grade_seq))] == [
            "특급", "고급", "중급", "초급", "기능장", "기능사"]
        top = list(s.scalars(select(PjBudgetAcct).where(PjBudgetAcct.acct_level == 1).order_by(PjBudgetAcct.sort_no)))
        assert [a.acct_name for a in top] == ["재료비", "노무비", "경비", "외주비"]
        subs = list(s.scalars(select(PjBudgetAcct).where(PjBudgetAcct.acct_level == 2).order_by(PjBudgetAcct.sort_no)))
        assert len(subs) == 10 and all(a.progress_sales_yn and a.parent_seq for a in subs)
        assert [a.acct_name for a in subs if a.parent_seq == top[2].budget_acct_seq] == ["여비교통비", "운반비", "검사비", "기타경비"]
        # 프로젝트유형 4개는 `s700_pj_link_master.py`가 넣는다(test_pj_link_seed.py). 프로젝트 견본(시연)은 이 단계에 없다
        assert s.scalar(select(func.count()).select_from(PjType)) == 4 and s.scalar(select(func.count()).select_from(PjProject)) == 0


def test_item_defaults_per_factory(db):  # 3.2: 품목생성기본값 여섯 줄(공장 사업단위마다)
    with db() as s:
        rows = list(s.scalars(select(PjItemDefault)))
        assert len(rows) % 6 == 0 and len(rows) >= 6
        assert len({r.biz_unit_seq for r in rows}) == len(rows) // 6
        assert all(r.item_status_cd == code("1105", "사용") and r.in_out_cd == code("1106", "내자") for r in rows)
        assert sum(r.lot_yn for r in rows) == 4 * (len(rows) // 6)  # 자재·반제품은 Lot 관리, 프로젝트제품은 아님


def test_week_names_follow_thursday_rule(db):  # 3.7: 주차 이름의 연도는 그 주 목요일이 속한 해
    assert s619_pj_master.week_name(date(2025, 12, 29)) == "2026-01W"
    assert s619_pj_master.week_name(date(2026, 12, 28)) == "2026-53W"
    assert s619_pj_master.week_name(date(2027, 1, 4)) == "2027-01W"
    with db() as s:
        names = [p.period_name for p in s.scalars(select(PjReportPeriod).order_by(PjReportPeriod.from_date))]
        assert names[0] == "2026-01W" and "2026-53W" in names and "2027-01W" in names
        assert len(names) == 105 * len(set(r.biz_unit_seq for r in s.scalars(select(PjReportPeriod))))  # 사업단위마다 105주
        first = s.scalars(select(PjReportPeriod).order_by(PjReportPeriod.from_date)).first()
        assert first.from_date == date(2025, 12, 29) and first.to_date == date(2026, 1, 4)
