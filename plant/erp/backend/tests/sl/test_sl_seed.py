"""ERP 05 영업 기준 seed: 코드 4001~4010, 프로세스 메뉴·프로그램(2차), 채번, 환경설정, 그룹 권한."""

from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.numbering import next_no

from erp.modules.sy.models import (
    SyEnv, SyExtKeyRule, SyGroupDetailAuth, SyGroupMenuAuth, SyMajorCode, SyMinorCode, SyProcMenu, SyProcMenuItem, SyProgram, SyUserGroup,
)


IDS = ["FrmWSLEstimate", "FrmWSLEstimateList", "FrmWSLServiceCfg", "FrmWSLService", "FrmWSLServiceList", "FrmWSLServiceProc",
       "FrmWSLServiceProcList"]


def test_codes_4001_to_4010(db):  # 3.4절 표 4001~4006, 4007~4010(자체)
    with db() as s:
        majors = {m.major_cd: m.major_name for m in s.scalars(select(SyMajorCode).where(SyMajorCode.major_cd.like("4%")))}
        assert majors == {"4001": "출고구분(영업)", "4002": "위탁구분", "4003": "견적상태", "4004": "서비스접수유형", "4005": "서비스처리유형",
                          "4006": "유무상구분", "4007": "견적행구분", "4008": "견적품목구분", "4009": "서비스처리행구분", "4010": "서비스진행상태"}
        minors = lambda m: [x.minor_name for x in s.scalars(select(SyMinorCode).where(SyMinorCode.major_cd == m).order_by(SyMinorCode.minor_cd))]  # noqa: E731
        assert minors("4001") == ["정상판매", "무상출고"] and minors("4002") == ["일반"] and minors("4003") == ["작성", "확정", "수주", "실주"]
        assert minors("4004") == ["고장", "정기점검", "부품요청", "기술지원"] and minors("4005") == ["현장수리", "부품교체", "원격지원", "회수수리"]
        assert minors("4006") == ["유상", "무상"] and minors("4010") == ["접수", "처리중", "완료", "취소"]
        assert code("4003", "수주") == "4003003"


def test_menus_and_programs(db):  # 2절: 영업 화면 7개, 모두 2차
    with db() as s:
        progs = {p.program_name: p for p in s.scalars(select(SyProgram).where(SyProgram.program_id.in_(IDS)))}
        assert set(progs) == {"견적입력", "견적조회", "서비스관리기준설정", "서비스접수", "서비스접수조회", "서비스처리", "서비스처리조회"}
        assert all(p.phase == 2 for p in progs.values())
        assert code_name(progs["견적입력"].screen_kind) == "입력" and code_name(progs["견적조회"].screen_kind) == "조회"
        assert code_name(progs["서비스처리조회"].screen_kind) == "조회" and code_name(progs["서비스관리기준설정"].screen_kind) == "입력"
        assert progs["견적입력"].api_prefix == "/api/v1/sl/FrmWSLEstimate"
        menus = {m.proc_menu_name: m for m in s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id.in_(["SLE-001", "SLS-001"])))}
        assert set(menus) == {"[영업] 견적", "[영업] 서비스관리(B2B)"}
        assert {code_name(m.main_menu) for m in menus.values()} == {"영업/수출"}
        n = {name: len(s.scalars(select(SyProcMenuItem).where(SyProcMenuItem.proc_menu_seq == m.proc_menu_seq)).all()) for name, m in menus.items()}
        assert n == {"[영업] 견적": 2, "[영업] 서비스관리(B2B)": 5}


def test_numbering_rules_4_6(db):  # 4.6절 견적번호·서비스접수번호 = YYYYMMDD + 4자리
    from datetime import date

    with db() as s:
        assert {r.rule_cd for r in s.scalars(select(SyExtKeyRule).where(SyExtKeyRule.rule_cd.in_(["SL_ESTIMATE", "SL_SERVICE"])))} == {"SL_ESTIMATE", "SL_SERVICE"}  # 02의 SL_PJT_*는 02 것
        assert next_no("SL_ESTIMATE", date(2026, 12, 9), session=s) == "202612090001"
        assert next_no("SL_ESTIMATE", date(2026, 12, 9), session=s) == "202612090002"
        assert next_no("SL_SERVICE", date(2026, 12, 9), session=s) == "202612090001"  # 규칙마다 따로 센다


def test_service_cfg_env_5_3(db):  # 5.3절 시트 1 관리 기준
    with db() as s:
        env = {e.env_key: e for e in s.scalars(select(SyEnv).where(SyEnv.env_key.like("SL_%")))}
        assert set(env) == {"SL_WARRANTY_MONTHS", "SL_FREE_RULE", "SL_PROC_DEPT", "SL_SALES_ACCT", "SL_FREE_OUT_KIND"}
        assert env["SL_WARRANTY_MONTHS"].env_value == "24" and env["SL_WARRANTY_MONTHS"].value_type == "number"
        assert env["SL_FREE_RULE"].env_value == "보증기간 내 무상" and env["SL_SALES_ACCT"].env_value == "40400"
        assert env["SL_FREE_OUT_KIND"].env_value == "A/S무상출고" and env["SL_PROC_DEPT"].env_value is None


def _perm(s, group, menu_id):
    g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == group)).one()
    m = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id == menu_id)).one()
    if s.get(SyGroupMenuAuth, (g.group_seq, m.proc_menu_seq)) is None:
        return None
    d = s.get(SyGroupDetailAuth, (g.group_seq, m.proc_menu_seq))
    return "RW" if d.can_rw else ("R" if d.can_read else None)


def test_group_permissions_8(db):  # 8절: 견적 = 영업, 서비스 = 영업(읽고쓰기) + 품질·생산(읽기)
    with db() as s:
        assert _perm(s, "영업/수출", "SLE-001") == "RW" and _perm(s, "품질", "SLE-001") is None and _perm(s, "회계", "SLE-001") is None
        assert _perm(s, "영업/수출", "SLS-001") == "RW" and _perm(s, "품질", "SLS-001") == "R" and _perm(s, "생산", "SLS-001") == "R"
        assert _perm(s, "구매/수입", "SLS-001") is None and _perm(s, "프로젝트", "SLS-001") is None
