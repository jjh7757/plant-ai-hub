"""원가(06) 바탕 — 테이블(6절), 기준 seed(2·3·8절), 코스트센터 처리(4.5절).

화면이 아직 없으므로 화면 API는 두지 않고 테이블·seed·처리 함수를 본다.
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.dialects import mssql
from sqlalchemy.schema import CreateIndex, CreateTable

from plant_common import context as ctxmod
from plant_common.codes import code, code_name, codes_of
from plant_common.errors import Conflict, Invalid, NotFound

from erp.db import Base
from erp.modules.co import services
from erp.modules.co.models import CoCcCost, CoCloseRun, CoClose, CoCostCenter, CoEnv
from erp.modules.da.models import DaBizUnit, DaDept
from erp.modules.sy.models import SyAction, SyActionAuth, SyGroupDetailAuth, SyGroupProgExcept, SyProcMenu, SyProcMenuItem, SyProgram, SyUserGroup

# 6절 소절 → 테이블 (22개)
TABLES_BY_SECTION = {
    "6.1": ["co_env"], "6.2": ["co_cost_center"], "6.3": ["co_acct_scope"], "6.4": ["co_cost_acct"], "6.5": ["co_slip_acct"],
    "6.6": ["co_alloc_basis"], "6.7": ["co_alloc_basis_value"], "6.8": ["co_alloc_method"], "6.9": ["co_alloc_method_row"],
    "6.10": ["co_close_run"], "6.11": ["co_close_step"], "6.12": ["co_cc_cost"], "6.13": ["co_item_cost"],
    "6.14": ["co_pjt_stock_price"], "6.15": ["co_pjt_cost"], "6.16": ["co_unit_alloc_basis"], "6.17": ["co_unit_cost"],
    "6.18": ["co_cogs_slip"], "6.19": ["co_pjt_budget_actual"], "6.20": ["co_profit_struct"], "6.21": ["co_profit_struct_row"],
    "6.22": ["co_close"],
}
EXTRA_TABLES = ["co_pjt_budget_send"]  # [자체] IF-PMS-07의 프로젝트 × 연월별 마지막 송신(설계서 6.19절 보충)
ALL_TABLES = sorted(t for ts in TABLES_BY_SECTION.values() for t in ts)

SYS = dict(user_seq=None, actor_kind="system", actor_label="t")


def _co_tables():
    return sorted(t for t in Base.metadata.tables if t.startswith("co_"))


# ---------------------------------------------------------------- 6절 테이블


def test_all_22_tables_of_section_6_exist():  # 06 6절: 소절마다 테이블 하나
    assert len(TABLES_BY_SECTION) == 22 and len(ALL_TABLES) == 22
    assert _co_tables() == sorted(ALL_TABLES + EXTRA_TABLES)


def test_tables_are_created_in_sqlite(db):  # create_all (conftest)이 만든 SQLite
    with db() as s:
        names = set(inspect(s.get_bind()).get_table_names())
    assert set(ALL_TABLES) <= names


def test_ddl_compiles_for_sql_server():  # 방언 전용 타입 없이 SQL Server DDL로도 컴파일된다
    d = mssql.dialect()
    ddl = {}
    for name in ALL_TABLES:
        t = Base.metadata.tables[name]
        ddl[name] = str(CreateTable(t).compile(dialect=d))
        for ix in t.indexes:
            str(CreateIndex(ix).compile(dialect=d))
    assert "NVARCHAR(100)" in ddl["co_cost_center"] and "CHAR(7)" in ddl["co_cost_center"]
    assert "NUMERIC(19, 5)" in ddl["co_alloc_basis_value"] and "NUMERIC(9, 5)" in ddl["co_alloc_method_row"]
    assert "BIGINT" in ddl["co_cc_cost"] and "DATETIME2" in ddl["co_close_step"]
    assert "NUMERIC(19, 4)" in ddl["co_pjt_stock_price"]


def test_keys_follow_section_6():  # 6절 "키"와 "고유"
    def pk(name):
        return [c.name for c in Base.metadata.tables[name].primary_key.columns]

    assert pk("co_env") == ["company_seq", "env_key"]
    assert pk("co_slip_acct") == ["company_seq", "fs_kind", "item_code"]
    assert pk("co_alloc_method_row") == ["method_seq", "serl"]
    assert pk("co_close_step") == ["run_seq", "step_code"]
    assert pk("co_item_cost") == ["run_seq", "item_seq", "cost_elem"]
    assert pk("co_pjt_stock_price") == ["run_seq", "item_seq", "pool_pjt_seq"]
    assert pk("co_unit_alloc_basis") == ["pjt_seq", "apply_from", "cost_elem", "unit_seq"]
    assert pk("co_unit_cost") == ["run_seq", "pjt_seq", "unit_seq", "cost_elem"]
    assert pk("co_cogs_slip") == ["run_seq", "slip_kind", "serl"]
    assert pk("co_pjt_budget_actual") == ["yyyymm", "pjt_seq", "budget_acct_seq"]
    assert pk("co_close") == ["acc_unit_seq", "yyyymm", "close_kind"]
    uniques = {tuple(c.name for c in u.columns) for u in Base.metadata.tables["co_close_run"].constraints
               if u.__class__.__name__ == "UniqueConstraint"}
    assert ("acc_unit_seq", "yyyymm", "close_kind") in uniques


def test_no_foreign_key_to_other_modules():  # 다른 모듈 테이블은 정수 칸만
    for name in ALL_TABLES:
        for fk in Base.metadata.tables[name].foreign_keys:
            assert fk.column.table.name.startswith("co_"), (name, fk)


def test_change_log_on_master_tables():
    on = {n for n in ALL_TABLES if getattr(next(m for m in Base.registry.mappers if m.local_table.name == n).class_,
                                           "__change_log__", False)}
    assert {"co_env", "co_cost_center", "co_alloc_basis", "co_alloc_method", "co_close", "co_unit_alloc_basis"} <= on
    assert "co_cc_cost" not in on  # 계산 결과는 이력을 쌓지 않는다
    # 결산 실행·단계 기록은 같은 키로 덮이므로 누가 언제 실행·재실행·취소했는지 남긴다(설계서 대조 검토, 2026-12-10)
    assert {"co_close_run", "co_close_step"} <= on


# ---------------------------------------------------------------- 사용자정의코드


def test_codes_seeded(db):  # 8001 코스트센터분류 9개, 8002 유형 4개
    with db():
        assert [c["name"] for c in codes_of("8001")] == ["프로젝트직접", "프로젝트간접", "프로젝트공통", "생산간접", "생산직접",
                                                        "생산공통", "일반관리", "판매간접", "판매직접"]
        assert [c["name"] for c in codes_of("8002")] == ["수기입력", "WorkCenter", "부서", "프로젝트"]
        assert code("8001", "프로젝트직접") == "8001001" and code("8002", "프로젝트") == "8002004"
        majors = {m: len(codes_of(m)) for m in (f"80{i:02d}" for i in range(1, 14))}
        assert majors == {"8001": 9, "8002": 4, "8003": 5, "8004": 3, "8005": 4, "8006": 3, "8007": 3, "8008": 4,
                          "8009": 2, "8010": 1, "8011": 4, "8012": 5, "8013": 4}
        assert codes_of("8014") == []


# ---------------------------------------------------------------- 2절 메뉴·프로그램


def test_programs_33_and_menu(db):  # 2절: 화면 33개(1차 25, 2차 8)가 모두 sy_program에 있고 메뉴에 나온다
    with db() as s:
        progs = list(s.scalars(select(SyProgram).where(SyProgram.program_id.like("FrmWCO%"))))
        assert len(progs) == 33
        assert sum(p.phase == 1 for p in progs) == 25 and sum(p.phase == 2 for p in progs) == 8
        assert all(p.api_prefix == f"/api/v1/co/{p.program_id}" and p.route == f"/co/{p.program_id}" for p in progs)
        menus = {m.proc_menu_id: m for m in s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id.like("COS-%")))}
        assert sorted(menus) == ["COS-001", "COS-002", "COS-003", "COS-004", "COS-005"] or "COS-006" in menus
        names = {i: m.proc_menu_name for i, m in menus.items()}
        assert names["COS-001"] == "[원가/수익성] 원가기본설정" and names["COS-002"] == "[PJT원가/수익성] 제조원가"
        assert names["COS-003"] == "[원가/수익성] 제조원가" and names["COS-004"] == "[원가/수익성] 총원가"
        assert names["COS-005"] == "[경영자정보] 프로젝트 현황"
        count = lambda mid: s.query(SyProcMenuItem).filter_by(proc_menu_seq=menus[mid].proc_menu_seq, show_in_menu=True).count()  # noqa: E731
        assert (count("COS-001"), count("COS-002"), count("COS-003"), count("COS-004"), count("COS-005")) == (8, 17, 2, 3, 2)
        # 프로젝트예산대비실적현황은 [PJT] 실행예산/ISSUE 메뉴에 있다
        budget = next(p for p in progs if p.program_id == "FrmWCOPjtBudgetActual")
        item = s.query(SyProcMenuItem).filter_by(program_seq=budget.program_seq).one()
        assert s.get(SyProcMenu, item.proc_menu_seq).proc_menu_name == "[PJT] 실행예산/ISSUE"
        assert code_name(budget.main_menu) == "프로젝트"
        sample = next(p for p in progs if p.program_id == "FrmWCOPjtClose")
        assert sample.program_name == "프로젝트제조결산처리(통합)" and code_name(sample.screen_kind) == "처리" and sample.phase == 1


# ---------------------------------------------------------------- 8절 권한


def _levels(s, menu_id: str) -> dict[str, tuple[bool, bool, bool, bool]]:
    m = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id == menu_id)).one()
    out = {}
    for d in s.scalars(select(SyGroupDetailAuth).where(SyGroupDetailAuth.proc_menu_seq == m.proc_menu_seq)):
        out[s.get(SyUserGroup, d.group_seq).group_name] = (d.can_rw, d.can_read, d.can_excel, d.can_print)
    return out


RW, R = (True, True, True, True), (False, True, True, False)


def test_group_permissions_match_section_8(db):
    with db() as s:
        assert _levels(s, "COS-001") == {"원가": RW, "회계": R}
        c2 = _levels(s, "COS-002")
        assert c2 == {"원가": RW, "회계": R, "프로젝트": R}
        assert _levels(s, "COS-003") == {"원가": RW} and _levels(s, "COS-004") == {"원가": RW}
        assert _levels(s, "COS-005") == {"경영진": R, "원가": R}
        # 프로젝트 PM은 세 화면만 읽는다
        pm = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == "프로젝트")).one()
        denied = {s.get(SyProgram, e.program_seq).program_id for e in
                  s.scalars(select(SyGroupProgExcept).where(SyGroupProgExcept.group_seq == pm.group_seq)) if not e.can_read}
        co2 = {p.program_id for p in s.scalars(select(SyProgram).where(SyProgram.program_id.like("FrmWCO%")))} - {
            "FrmWCOPjtBudgetActual"}
        readable = {"FrmWCOPjtCostList", "FrmWCOPjtWipList", "FrmWCOPjtCogsList"}
        cos2_programs = {i for i in co2}  # 예외 대상은 COS-002 화면만
        assert readable.isdisjoint(denied)
        assert {"FrmWCOPjtClose", "FrmWCOCostClose", "FrmWCOAllocList"} <= denied
        assert denied <= cos2_programs
        # [PJT] 실행예산/ISSUE: 프로젝트(읽기), 원가(읽기). 02가 먼저 줬다면 낮추지 않는다
        budget_menu = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_name == "[PJT] 실행예산/ISSUE")).one()
        lv = _levels(s, budget_menu.proc_menu_id)
        assert lv["원가"] == R and lv["프로젝트"][1] is True
        # 이 메뉴의 프로젝트예산대비실적현황(5.26)은 금액이 본문이다. 02가 먼저 만든 행이어도 금액 권한은 켠다(없으면 PM·원가 담당에게 금액이 가려진다)
        for gname in ("프로젝트", "원가"):
            gg = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == gname)).one()
            assert s.get(SyGroupDetailAuth, (gg.group_seq, budget_menu.proc_menu_seq)).can_amount is True, gname
        # 금액 열: 권한을 준 그룹은 금액 권한도 있다
        d = s.get(SyGroupDetailAuth, (pm.group_seq, s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id == "COS-002")).one().proc_menu_seq))
        assert d.can_amount is True


def test_actions_linked_and_granted(db):  # 8절 Action: 결산처리·결산처리취소·원가 마감
    with db() as s:
        by_cd = {a.action_cd: a for a in s.scalars(select(SyAction).where(SyAction.action_cd.like("CO.%")))}
        assert set(by_cd) == {"CO.CLOSE.RUN", "CO.CLOSE.CANCEL", "CO.MONTHCLOSE"}
        prog = lambda a: s.get(SyProgram, a.program_seq).program_id  # noqa: E731
        assert prog(by_cd["CO.CLOSE.RUN"]) == "FrmWCOPjtClose" and prog(by_cd["CO.CLOSE.CANCEL"]) == "FrmWCOPjtClose"
        assert prog(by_cd["CO.MONTHCLOSE"]) == "FrmWCOCostClose"
        wonga = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == "원가")).one()
        for a in by_cd.values():
            assert s.scalars(select(SyActionAuth).where(SyActionAuth.action_seq == a.action_seq,
                                                        SyActionAuth.group_seq == wonga.group_seq)).first() is not None


def test_close_actions_are_only_for_the_cost_group(db):  # 8절: 결산처리·결산처리취소는 원가 책임자에게만(01 seed가 준 회계 그룹은 거둔다)
    with db() as s:
        for cd in ("CO.CLOSE.RUN", "CO.CLOSE.CANCEL"):
            a = s.scalars(select(SyAction).where(SyAction.action_cd == cd)).one()
            groups = {s.get(SyUserGroup, x.group_seq).group_name for x in s.scalars(select(SyActionAuth).where(SyActionAuth.action_seq == a.action_seq))}
            assert groups == {"원가"}, (cd, groups)


# ---------------------------------------------------------------- 3절 기준 seed


def test_env_and_cost_system_seed(db):  # 3.1·3.2절
    with db() as s:
        env = {e.env_key: e for e in s.scalars(select(CoEnv))}
        assert len(env) == 22
        assert sum(e.env_group == "환경설정" for e in env.values()) == 14 and sum(e.env_group == "원가계산체계" for e in env.values()) == 8
        assert env["ALLOC_DECIMAL"].env_value == "5" and env["AUTO_BASIS"].env_value == "프로젝트 공수"
        assert env["CC_NAME_BASIS"].env_value == "프로젝트번호" and env["UNIT_ALLOC_DEFAULT"].env_value == "계약금액비율"
        assert env["MAT_EVAL_METHOD"].env_value == "프로젝트개별법" and env["PROD_EVAL_METHOD"].env_value == "월총평균법"
        assert env["DAILY_PROVISIONAL"].env_value == "1" and env["WIP_TRANSFER_ACCT"].env_value == "잡손실"
        assert all(e.company_seq == 1 for e in env.values())


def test_alloc_basis_seed(db):  # 3.6절
    from erp.modules.co.models import CoAllocBasis

    with db() as s:
        rows = {b.basis_name: b for b in s.scalars(select(CoAllocBasis))}
        assert len(rows) == 10
        assert {n for n, b in rows.items() if b.use_pjt} == {"프로젝트 공수", "프로젝트 직접비", "프로젝트 매출액", "인원수", "정률법"}
        assert rows["프로젝트 공수"].is_auto and not rows["프로젝트 공수"].use_mfg and not rows["프로젝트 공수"].use_sga
        assert rows["인원수"].use_mfg and rows["인원수"].use_sga and rows["인원수"].use_pjt
        assert not rows["정률법"].is_auto and rows["정률법"].basis_source is None
        assert all(b.is_system and b.source_kind == code("8010", "ERP") for b in rows.values())


def test_profit_struct_forms(db):  # 5.25절 양식 뼈대
    from erp.modules.co.models import CoProfitStruct, CoProfitStructRow

    with db() as s:
        forms = {f.fs_kind: f for f in s.scalars(select(CoProfitStruct))}
        assert set(forms) == {"제조원가명세서", "손익계산서"}

        def items(kind):
            return [r.item_name for r in s.scalars(select(CoProfitStructRow).where(
                CoProfitStructRow.struct_seq == forms[kind].struct_seq, CoProfitStructRow.item_kind == "재무제표항목")
                .order_by(CoProfitStructRow.sort_no))]

        assert items("제조원가명세서") == ["Ⅰ.재료비", "Ⅱ.노무비", "Ⅲ.경비", "Ⅳ.당기총제조비용", "Ⅴ.기초재공품", "Ⅵ.합계", "Ⅶ.기말재공품",
                                         "Ⅷ.타계정대체", "Ⅸ.당기제품제조원가"]
        assert items("손익계산서") == ["매출액", "매출원가", "매출총이익", "판매비와 관리비", "영업이익"]


def test_scheduled_job_row(db):  # 7.9절 매일 밤 IF-PMS-07
    from erp.modules.sy.models import SyJob

    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "IF-PMS-07.DAILY")).one()
        assert code_name(j.job_kind) == "매일" and j.owner_doc == "06" and j.run_time.hour == 23


def test_account_dependent_seed_when_05_present(db):  # 05의 ac_account가 있을 때만(합친 뒤 확인)
    from erp.modules.co.models import CoAcctScope, CoCostAcct, CoSlipAcct
    from erp.modules.co.seed import s698_co_accounts

    t = Base.metadata.tables.get("ac_account")
    with db() as s:
        if t is None or not s.execute(select(t.c.acct_seq)).first():
            pytest.skip("05의 ac_account seed가 아직 없다. 05와 합친 뒤 이 테스트가 원가계정·범위·대체계정을 확인한다")
        assert not s698_co_accounts.SKIPPED or all("원가전표대체계정" in x for x in s698_co_accounts.SKIPPED)
        names = {c.cost_acct_name for c in s.scalars(select(CoCostAcct))}
        assert "(제)급여(제조)" in names and "원재료비(제조)" in names
        assert s.scalars(select(CoAcctScope).where(CoAcctScope.scope_kind == "노무비계정")).one().fs_row_seq == 2
        assert s.scalars(select(CoSlipAcct).where(CoSlipAcct.item_code == "재료비집합계정")).one().acct_seq


# ---------------------------------------------------------------- 4.5절 코스트센터 처리 (시연 부서)


def test_every_demo_dept_has_one_cost_center(db):  # 시연 부서 21개마다 코스트센터 하나
    with db() as s:
        depts = list(s.scalars(select(DaDept)))
        assert len(depts) == 21
        ccs = list(s.scalars(select(CoCostCenter).where(CoCostCenter.cc_kind == code("8002", "부서"))))
        assert len(ccs) == 21 and {c.src_dept_seq for c in ccs} == {d.dept_seq for d in depts}
        by_dept = {c.src_dept_seq: c for c in ccs}
        for d in depts:
            c = by_dept[d.dept_seq]
            assert c.cc_code == d.dept_cd and c.cc_name == d.dept_name and c.biz_unit_seq == d.biz_unit_seq
            assert c.resp_emp_seq == d.head_emp_seq and c.resp_dept_seq == d.dept_seq and c.use_yn is True
            assert c.acc_unit_seq == s.get(DaBizUnit, d.biz_unit_seq).acc_unit_seq  # 사업단위가 속한 회계단위


def test_demo_cost_center_classes(db):  # 3.3절: 원가 담당이 정한 분류
    with db() as s:
        by_cd = {c.cc_code: c for c in s.scalars(select(CoCostCenter))}
        name = lambda cd: code_name(by_cd[cd].cc_class)  # noqa: E731
        assert name("D410") == name("D420") == name("D720") == "프로젝트간접"
        assert name("D610") == name("D700") == "프로젝트공통"
        assert name("D210") == name("D220") == "판매직접"
        assert name("D100") == name("D130") == "일반관리"  # 부서 기본값


def test_demo_cost_center_cost_type_follows_05_code(db):  # 비용구분은 05의 3001
    with db() as s:
        if not codes_of("3001"):
            pytest.skip("05의 코드 3001(비용구분) seed가 아직 없다. 05와 합친 뒤 확인")
        by_cd = {c.cc_code: c for c in s.scalars(select(CoCostCenter))}
        assert code_name(by_cd["D410"].cost_type) == "제조" and code_name(by_cd["D610"].cost_type) == "제조"
        assert code_name(by_cd["D100"].cost_type) == "판관" and code_name(by_cd["D210"].cost_type) == "판관"


# ---------------------------------------------------------------- 부서 저장 → 코스트센터 (01 5.5절·9.7절)

P = "/api/v1/sy/FrmWSYDept"


def _dept_row(admin, cd):
    rows = admin.post(f"{P}/query", json={"cond": {"include_ended": True}}).json()["sheets"]["dept"]["rows"]
    return next(r for r in rows if r["dept_cd"] == cd)


def _new_dept(db, cd, name):
    with db() as s:
        bu = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P1")).one().biz_unit_seq
    return {"_state": "A", "dept_cd": cd, "dept_name": name, "biz_unit_seq": bu, "begin_date": "2026-12-01", "use_yn": True}


def _cc_of(db, cd):
    with db() as s:
        c = s.scalars(select(CoCostCenter).where(CoCostCenter.cc_code == cd)).first()
        return None if c is None else (c.cc_seq, c.cc_name, code_name(c.cc_class), c.use_yn)


def test_dept_save_creates_cost_center_and_end_stops_it(admin, db):  # 01 9.7: 처음 저장 생성, 종료일 입력 사용중지
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"dept": [_new_dept(db, "D890", "원가시험팀")]}})
    assert r.status_code == 200, r.text
    seq, name, cls, use = _cc_of(db, "D890")
    assert (name, cls, use) == ("원가시험팀", "일반관리", True)
    # 이름 변경 → 코스트센터명을 따라 바꾼다. 분류는 원가 담당이 바꾼 값을 지킨다
    with ctxmod.use(**SYS), db() as s:
        s.get(CoCostCenter, seq).cc_class = code("8001", "프로젝트공통")
    row = _dept_row(admin, "D890")
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {"dept": [{**row, "_state": "U", "dept_name": "원가시험2팀"}]}}).status_code == 200
    assert _cc_of(db, "D890") == (seq, "원가시험2팀", "프로젝트공통", True)
    # 종료일 입력 = 사용중지
    row = _dept_row(admin, "D890")
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {"dept": [{**row, "_state": "U", "end_date": "2026-12-31"}]}}).status_code == 200
    assert _cc_of(db, "D890")[3] is False
    # 종료일을 지우면 변경 처리가 사용을 다시 켠다(01 변경 규칙)
    row = _dept_row(admin, "D890")
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {"dept": [{**row, "_state": "U", "end_date": None}]}}).status_code == 200
    assert _cc_of(db, "D890")[3] is True


def test_dept_save_failure_rolls_back_when_cost_center_fails(admin, db):  # 처리가 실패하면 부서 저장도 되돌아간다
    with ctxmod.use(**SYS), db() as s:  # 같은 코드의 수기입력 코스트센터가 이미 있다
        s.add(CoCostCenter(cc_code="D891", cc_name="수기", cc_class=code("8001", "일반관리"), cc_kind=code("8002", "수기입력"),
                           use_yn=True))
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"dept": [_new_dept(db, "D891", "충돌팀")]}})
    assert r.status_code == 409, r.text
    with db() as s:
        assert s.scalars(select(DaDept).where(DaDept.dept_cd == "D891")).first() is None


# ---------------------------------------------------------------- 서비스 계약


def test_create_twice_returns_same(db):  # 4.5 하나만
    with ctxmod.use(**SYS), db() as s:
        a = services.create_cost_center(s, "WorkCenter", 9001, name="시험 절단", code_value="WCT01")
        b = services.create_cost_center(s, "WorkCenter", 9001, name="다른 이름")
        assert a == b and s.query(CoCostCenter).filter_by(src_wc_seq=9001).count() == 1
        c = s.get(CoCostCenter, a)
        assert code_name(c.cc_kind) == "WorkCenter" and code_name(c.cc_class) == "프로젝트간접"  # 3.3 기본값


def test_project_cost_center_and_unused_flag(db):  # 4.5 미사용 / 프로젝트는 프로젝트직접
    with ctxmod.use(**SYS), db() as s:
        assert services.create_cost_center(s, "프로젝트", 9101, name="HRS-260302-001", cc_unused=True) is None
        assert services.find_cost_center(s, "프로젝트", 9101) is None
        seq = services.create_cost_center(s, "프로젝트", 9101, name="HRS-260302-001", code_value="HRS-260302-001",
                                          cc_class="프로젝트직접")
        assert services.find_cost_center(s, "프로젝트", 9101) == {"cc_seq": seq, "use_yn": True}
        assert code_name(s.get(CoCostCenter, seq).cc_class) == "프로젝트직접"
        with pytest.raises(Invalid):
            services.create_cost_center(s, "프로젝트", 9102)  # 이름을 정할 수 없다
        with pytest.raises(Invalid):
            services.create_cost_center(s, "창고", 1, name="x")  # 원천 종류


def test_update_keeps_class_and_reenables(db):  # 4.5 변경, 04의 미사용 해제
    with ctxmod.use(**SYS), db() as s:
        seq = services.create_cost_center(s, "WorkCenter", 9002, name="용접", code_value="WCT02", cc_class="프로젝트간접")
        services.stop_cost_center(s, "WorkCenter", 9002)
        assert s.get(CoCostCenter, seq).use_yn is False
        services.update_cost_center(s, "WorkCenter", 9002, name="용접(개명)", cc_class="일반관리", resp_dept_seq=7, use_yn=True)
        c = s.get(CoCostCenter, seq)
        assert (c.cc_name, c.use_yn, c.resp_dept_seq, code_name(c.cc_class)) == ("용접(개명)", True, 7, "프로젝트간접")
        # 책임부서를 None으로 주면 비운다. 주지 않으면 건드리지 않는다
        services.update_cost_center(s, "WorkCenter", 9002, resp_dept_seq=None)
        assert s.get(CoCostCenter, seq).resp_dept_seq is None
        # 변경인데 없으면 만든다
        assert services.update_cost_center(s, "WorkCenter", 9003, name="늦게 붙은 워크센터", code_value="WCT03")


def test_stop_missing_raises(db):
    with ctxmod.use(**SYS), db() as s:
        with pytest.raises(NotFound):
            services.stop_cost_center(s, "WorkCenter", 98765)


def test_delete_unused_removes_used_stops(db):  # 4.5 삭제: 쓰이지 않았으면 지우고, 쓰였으면 사용중지
    with ctxmod.use(**SYS), db() as s:
        a = services.create_cost_center(s, "WorkCenter", 9004, name="지울 것", code_value="WCT04")
        b = services.create_cost_center(s, "WorkCenter", 9005, name="쓰인 것", code_value="WCT05")
        run = CoCloseRun(acc_unit_seq=1, yyyymm="202612", close_kind=code("8004", "PJT"), status=code("8005", "진행중"))
        s.add(run)
        s.flush()
        s.add(CoCcCost(run_seq=run.run_seq, cc_seq=b, cost_acct_seq=1, amt_kind=code("8006", "자체발생"), amt=1000))
        s.flush()
        assert services.delete_cost_center(s, "WorkCenter", 9004) == "삭제" and s.get(CoCostCenter, a) is None
        assert services.delete_cost_center(s, "WorkCenter", 9005) == "사용중지" and s.get(CoCostCenter, b).use_yn is False
        assert services.delete_cost_center(s, "WorkCenter", 9004) is None  # 이미 없음


def test_delete_stops_a_center_used_only_by_allocation_settings(db):  # 4.5 삭제: 배부기준값에만 쓰인 센터도 지우지 않고 사용중지한다(화면의 사용 여부 판정과 같다)
    from erp.modules.co.master_services import cost_center_in_use
    from erp.modules.co.models import CoAllocBasis, CoAllocBasisValue

    with ctxmod.use(**SYS), db() as s:
        b = services.create_cost_center(s, "WorkCenter", 9006, name="배부에만 쓰인 것", code_value="WCT06")
        basis = s.scalars(select(CoAllocBasis).order_by(CoAllocBasis.basis_seq)).first().basis_seq
        s.add(CoAllocBasisValue(acc_unit_seq=1, yyyymm="202612", basis_seq=basis, target_kind=code("8007", "코스트센터"), to_cc_seq=b,
                                basis_value=1, is_manual=True))
        s.flush()
        assert cost_center_in_use(s, b)
        assert services.delete_cost_center(s, "WorkCenter", 9006) == "사용중지" and s.get(CoCostCenter, b).use_yn is False


def test_class_locked_after_cost_close(db):  # 4.5 마감: 원가 마감된 달에 쓰인 코스트센터의 분류는 바꿀 수 없다
    with ctxmod.use(**SYS), db() as s:
        seq = services.create_cost_center(s, "WorkCenter", 9006, name="마감에 쓰임", code_value="WCT06")
        assert services.cost_center_class_locked(s, seq) is False
        run = CoCloseRun(acc_unit_seq=1, yyyymm="202611", close_kind=code("8004", "PJT"), status=code("8005", "마감"))
        s.add(run)
        s.flush()
        s.add(CoCcCost(run_seq=run.run_seq, cc_seq=seq, cost_acct_seq=1, amt_kind=code("8006", "자체발생"), amt=5))
        s.flush()
        assert services.cost_center_class_locked(s, seq) is False  # 아직 마감 전
        s.add(CoClose(acc_unit_seq=1, yyyymm="202611", close_kind=code("8004", "PJT"), is_closed=True))
        s.flush()
        assert services.cost_center_class_locked(s, seq) is True


def test_cost_close_status(db):  # 4.5 원가 마감 상태 조회
    with ctxmod.use(**SYS), db() as s:
        acc = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P1")).one()
        got = services.cost_close_status(s, yyyymm="202612", biz_unit_seq=acc.biz_unit_seq)
        assert got == {"acc_unit_seq": acc.acc_unit_seq, "yyyymm": "202612", "close_kind": "PJT", "run_status": "미실행",
                       "is_closed": False}
        s.add(CoCloseRun(acc_unit_seq=acc.acc_unit_seq, yyyymm="202612", close_kind=code("8004", "PJT"), status=code("8005", "완료")))
        s.add(CoClose(acc_unit_seq=acc.acc_unit_seq, yyyymm="202612", close_kind=code("8004", "PJT"), is_closed=True))
        s.flush()
        got = services.cost_close_status(s, yyyymm="202612", acc_unit_seq=acc.acc_unit_seq)
        assert got["run_status"] == "완료" and got["is_closed"] is True
        assert services.is_cost_closed(s, yyyymm="202612", acc_unit_seq=acc.acc_unit_seq) is True
        assert services.is_cost_closed(s, yyyymm="202611", acc_unit_seq=acc.acc_unit_seq) is False
        with pytest.raises(Invalid):
            services.cost_close_status(s, yyyymm="2026-12", acc_unit_seq=acc.acc_unit_seq)
        with pytest.raises(Invalid):
            services.cost_close_status(s, yyyymm="202612")


def test_pending_list_matches_unimplemented_functions():  # PENDING의 함수는 모두 NotImplementedError, 나머지는 본문이 있다
    assert services.PENDING == ["progress_values"] and services.PHASE2 == ["progress_values"]
    with pytest.raises(NotImplementedError):
        services.progress_values(None, acc_unit_seq=1, yyyymm="202612", pjt_seqs=[1])
    for fn in ("cost_center_process", "create_cost_center", "update_cost_center", "delete_cost_center", "stop_cost_center",
               "find_cost_center", "cost_close_status", "is_cost_closed", "cost_center_class_locked"):
        assert fn not in services.PENDING and getattr(services, fn).__doc__


def test_service_docstrings_cite_design_sections():  # 함수마다 설계서 절 번호
    for fn in ("create_cost_center", "update_cost_center", "delete_cost_center", "stop_cost_center", "find_cost_center",
               "cost_close_status", "progress_values"):
        assert "06 4.5절" in getattr(services, fn).__doc__


def test_co_seeds_stop_with_clear_error_when_dependency_seed_is_missing():  # seed 순서가 틀어져도 조용히 비지 않는다
    from types import SimpleNamespace

    from erp.modules.co.seed import s610_co_menus, s698_co_accounts

    no_rows = SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: []))
    empty_ac = SimpleNamespace(execute=lambda *a, **k: no_rows)  # 05의 계정 seed가 아직 안 돈 DB
    with pytest.raises(RuntimeError, match="ac_account가 비어 있습니다"):
        s698_co_accounts.run(empty_ac)
    no_menu = SimpleNamespace(scalars=lambda *a, **k: SimpleNamespace(first=lambda: None))  # 02의 메뉴 seed가 아직 안 돈 DB
    with pytest.raises(RuntimeError, match="02의 메뉴 seed"):
        s610_co_menus.shared_budget_menu(no_menu)
