"""구매(pu) 바탕: 테이블(6.1~6.14), 기준 seed(2·3·8절), 등록형 확장점·코드도움 (ERP 03).

화면은 아직 없다. 시연 seed(발주·입고 견본)도 이번 단계에 없으므로 기준 seed만 본다.
"""

from datetime import date

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.dialects import mssql
from sqlalchemy.schema import CreateTable

from plant_common import context as ctxmod
from plant_common.codes import code, code_name
from plant_common.numbering import next_no
from plant_common.screen import HelpRequest
from plant_common.screen.codehelp import HELPS
from plant_common.web import Principal

from erp.db import Base
from erp.lookups import LOOKUPS
from erp.modules.da import services as da_services
from erp.modules.da.models import DaCust, DaDept, DaItem, DaUnit, DaWh
from erp.modules.hr.models import HrEmp
from erp.modules.pu.models import PuPrice, PuReq, PuReqRow
from erp.modules.pu.programs import PHASE1_IDS, PROGRAM_IDS
from erp.modules.sy.models import (
    SyAction, SyApprDocCfg, SyApprDocProg, SyConfirmAuth, SyEnv, SyGroupDetailAuth, SyJob, SyMajorCode,
    SyMinorCode, SyProcMenu, SyProcMenuItem, SyProgram, SyUser, SyUserGroup,
)
from erp.modules.sy.services import screen_auth, user_group_seqs

COMMON = {"company_seq", "biz_unit_seq", "created_by", "created_at", "updated_by", "updated_at"}
AMOUNTS = ["amt_sum", "vat_sum", "tot_sum", "krw_amt_sum", "krw_vat_sum", "krw_tot_sum"]
ROW_AMT = ["price", "amt", "is_vat_incl", "vat_rate", "vat_amt", "tot_amt", "krw_amt", "krw_vat"]
PJT = ["pjt_seq", "unit_seq", "wbs_key"]
FROM = ["from_kind", "from_seq", "from_serl"]
STOP = ["is_stopped", "stopped_at", "stopped_by"]
APPR = ["appr_status", "appr_doc_id", "appr_round"]

# 설계서 6절의 칸(공통 칸 제외). 소절 번호가 곧 표 번호.
EXPECT = {
    "pu_price": ["price_seq", "item_seq", "cust_seq", "cur_code", "pu_unit", "price", "is_vat_incl", "valid_from", "valid_to",
                 "is_default", "maker", "is_confirmed", "is_unused", "remark"],  # 6.1
    "pu_req": ["req_seq", "req_no", "doc_kind", "req_date", "dept_seq", "emp_seq", "req_kind", "req_type", "is_confirmed",
               "confirmed_at", "confirmed_by", *APPR, "remark"],  # 6.2
    "pu_req_row": ["req_seq", "serl", *PJT, "item_seq", "unit_code", "req_qty", "due_req_date", "in_out_kind", "wh_seq",
                   "cust_seq", "maker", "budget_acct_seq", "appro_qty", "progress", *STOP, *FROM, "remark"],  # 6.3
    "pu_appro": ["appro_seq", "appro_no", "doc_kind", "appro_date", "dept_seq", "emp_seq", *AMOUNTS, *APPR, "is_confirmed",
                 "confirmed_at", "confirmed_by", "confirm_fail_msg", "remark", "attach_group_seq"],  # 6.4 (첨부 2026-12-11)
    "pu_appro_row": ["appro_seq", "serl", *PJT, "item_seq", "pu_unit", "in_out_kind", "cust_seq", "maker", "due_req_date",
                     "appro_qty", "cur_code", "ex_rate", *ROW_AMT, "wh_seq", "budget_acct_seq", "po_qty", "progress", *STOP,
                     *FROM],  # 6.5
    "pu_po": ["po_seq", "po_no", "doc_kind", "po_date", "dept_seq", "emp_seq", "in_out_kind", "cust_seq", "cur_code", "ex_rate",
              "amd_rev", "is_bulk", *AMOUNTS, "supply_qty", *APPR, "remark"],  # 6.6
    "pu_po_row": ["po_seq", "serl", *PJT, "item_seq", "unit_code", "maker", "due_date", "orig_due_date", "po_qty", *ROW_AMT,
                  "wh_seq", "budget_acct_seq", "delv_qty", "in_qty", "delv_progress", "in_progress", "delay_reason", *STOP,
                  *FROM],  # 6.7
    "pu_po_due_hist": ["hist_seq", "po_seq", "po_serl", "chg_no", "before_due_date", "after_due_date", "chg_reason",
                       "vendor_reply_date", "delay_reason", "entry_screen"],  # 6.8 (created_by·created_at는 공통)
    "pu_delv": ["delv_seq", "delv_no", "doc_kind", "delv_date", "dept_seq", "emp_seq", "cust_seq", "in_out_kind", "cur_code",
                "ex_rate", *AMOUNTS, "remark"],  # 6.9
    "pu_delv_row": ["delv_seq", "serl", *PJT, "item_seq", "unit_code", "maker", "delv_qty", *ROW_AMT, "wh_seq", "evid_code",
                    "lot_seq", "split_from_serl", "insp_kind", "insp_req_seq", "pass_qty", "fail_qty", "in_qty", "in_progress",
                    *FROM, "remark"],  # 6.10
    "pu_in": ["in_seq", "in_no", "doc_kind", "in_date", "dept_seq", "emp_seq", "cust_seq", "in_out_kind", "cur_code", "ex_rate",
              "in_kind", "remark"],  # 6.11
    "pu_in_row": ["in_seq", "serl", *PJT, "item_seq", "unit_code", "in_qty", "in_price", "in_amt", "vat_amt", "tot_amt",
                  "krw_amt", "krw_vat", "wh_seq", "lot_seq", "settle_status", "settle_seq", "settle_serl", *FROM, "delv_seq",
                  "delv_serl"],  # 6.12
    "pu_settle": ["settle_seq", "settle_no", "doc_kind", "acc_date", "cust_seq", "tax_inv_date", "evid_code", "pay_due_date",
                  "pay_method", "settle_unit", "krw_amt_sum", "krw_vat_sum", "summary", "slip_seq", "slip_no",
                  "is_canceled"],  # 6.13
    "pu_settle_row": ["settle_seq", "serl", *FROM, "pjt_seq", "unit_seq", "item_seq", "qty", "krw_amt", "krw_vat",
                      "tax_inv_date"],  # 6.14
}


def _ctx():
    return ctxmod.use(user_seq=None, actor_kind="system", actor_label="test")


# ---------------------------------------------------------------- 테이블 (6절)


def test_fourteen_tables_with_design_columns(db):  # 03 6.1~6.14: 표 14개, 칸이 설계서와 같다
    assert len(EXPECT) == 14
    with db() as s:
        insp = inspect(s.get_bind())
        names = {n for n in insp.get_table_names() if n.startswith("pu_")}
        assert names == set(EXPECT)
        for t, cols in EXPECT.items():
            got = {c["name"] for c in insp.get_columns(t)} - COMMON
            assert got == set(cols), (t, sorted(got ^ set(cols)))


def test_column_types_and_keys():  # 개요 4.7 수량 5자리·단가 4자리·원화 정수, 6.1 유일, 6.3 복합 키
    t = Base.metadata.tables
    assert str(t["pu_po_row"].c.po_qty.type) == "NUMERIC(19, 5)"
    assert str(t["pu_po_row"].c.price.type) == "NUMERIC(19, 4)"
    assert str(t["pu_po"].c.ex_rate.type) == "NUMERIC(19, 4)"
    assert str(t["pu_po"].c.krw_amt_sum.type) == "BIGINT"
    assert str(t["pu_appro_row"].c.vat_rate.type) == "NUMERIC(5, 2)"
    assert str(t["pu_req_row"].c.progress.type) == "CHAR(7)"
    assert str(t["pu_req"].c.doc_kind.type) == "CHAR(3)"
    assert [c.name for c in t["pu_req_row"].primary_key.columns] == ["req_seq", "serl"]
    uq = {tuple(sorted(c.name for c in u.columns)) for u in t["pu_price"].constraints if u.__class__.__name__ == "UniqueConstraint"}
    assert ("cur_code", "cust_seq", "item_seq", "valid_from") in uq
    assert "updated_at" not in t["pu_po_due_hist"].c and "created_at" in t["pu_po_due_hist"].c  # 6.8 수정·삭제하지 않는 이력


def test_ddl_compiles_for_sql_server():  # SQL Server 방언으로 DDL이 만들어진다
    for name in EXPECT:
        ddl = str(CreateTable(Base.metadata.tables[name]).compile(dialect=mssql.dialect()))
        assert f"CREATE TABLE {name}" in ddl
    ddl = str(CreateTable(Base.metadata.tables["pu_po_row"]).compile(dialect=mssql.dialect()))
    assert "DATETIME2(0)" in ddl and "BIT NOT NULL" in ddl and "NUMERIC(19, 5)" in ddl


def test_no_foreign_key_to_other_modules():  # 다른 모듈의 테이블은 정수 칸만(외래 키 없음). 01 마스터와 자기 모듈 안만 건다
    allowed = ("da_", "hr_", "pu_")
    for name in EXPECT:
        for fk in Base.metadata.tables[name].foreign_keys:
            assert fk.column.table.name.startswith(allowed), (name, fk.target_fullname)


def test_price_change_log_on(db):  # pu_price는 변경 이력을 남긴다([자체])
    assert getattr(PuPrice, "__change_log__", False)
    with _ctx(), db() as s:
        it, cu = s.scalars(select(DaItem)).first(), s.scalars(select(DaCust)).first()
        un = s.scalars(select(DaUnit)).first()
        p = PuPrice(item_seq=it.item_seq, cust_seq=cu.cust_seq, cur_code="KRW", pu_unit=un.unit_seq, price=1000,
                    valid_from=date(2026, 1, 1))
        s.add(p)
        s.flush()
        from erp.modules.sy.models import SyDataChangeLog

        assert s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "pu_price")).first() is not None
        s.rollback()


# ---------------------------------------------------------------- 기준 seed (3.2·2·8.1·3.3·9절)


def test_seed_codes(db):  # 03 3.2 대분류 5001~5014(5004는 04 `6030`, 5014 정산단위는 2026-12-09에 더함)
    with db() as s:
        majors = {m.major_cd: m for m in s.scalars(select(SyMajorCode).where(SyMajorCode.major_cd.like("5%")))}
        assert sorted(majors) == ["5001", "5002", "5003"] + [f"50{n:02d}" for n in range(5, 15)]
        assert len(majors) == 13
        assert all(m.reg_program_variant == "구매" for m in majors.values())
        minors = {k: [m.minor_name for m in s.scalars(select(SyMinorCode).where(SyMinorCode.major_cd == k)
                                                      .order_by(SyMinorCode.sort_order))] for k in majors}
        assert minors["5001"] == ["프로젝트재료자원", "기타요청"]
        assert minors["5005"] == ["작성", "완료", "중단"]
        assert minors["5006"] == ["미완료", "완료"]
        assert minors["5007"] == ["미입고", "입고완료"] and minors["5008"] == ["미정산", "정산"]
        assert minors["5009"] == ["협력사 생산 지연", "원소재 입고 지연", "사양 변경", "당사 요청", "기타"]
        assert minors["5010"] == ["외주제작", "외주용역"] and minors["5011"] == ["선급금", "중도금", "잔금"]
        assert minors["5012"] == ["일반", "납품자동", "검사자동"] and minors["5013"] == ["외상", "현금", "어음"]
        assert minors["5014"] == ["건별", "구매처별"]
        assert sum(len(v) for v in minors.values()) == 2 + 2 + 3 + 3 + 2 + 2 + 2 + 5 + 2 + 3 + 3 + 3 + 2
        assert code("5009", "당사 요청") == "5009004" and code_name("5008002") == "정산"
        unused = s.scalars(select(SyMinorCode).where(SyMinorCode.minor_cd == "5003003")).one()
        assert unused.minor_name == "직수입" and unused.use_yn is False  # 3.2 직수입은 사용 안 함


def test_seed_process_menus_and_programs(db):  # 03 2절: 구매 25개(1차 14·2차 11) + 외주 7개(2차) = 32, 1차 14
    with db() as s:
        menus = {m.proc_menu_id: m for m in s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id.like("PUR-%")))}
        assert sorted(menus) == ["PUR-001", "PUR-002", "PUR-003", "PUR-004", "PUR-005", "PUR-006"]
        assert {m.proc_menu_name for m in menus.values()} == {
            "[구매] 기본정보", "[구매] 구매(요청·품의·발주)", "[구매] 입고(납품 및 입고)", "[PJT구매] 구매발주계획",
            "[PJT구매] 구매입고", "[PJT외주] 외주계약"}
        assert all(code_name(m.main_menu) == "구매/수입" for m in menus.values())
        progs = list(s.scalars(select(SyProgram).where(SyProgram.program_id.like("FrmWPU%"))))
        assert len(progs) == 25 == len(PROGRAM_IDS) and len({p.program_id for p in progs}) == 25
        assert sum(1 for p in progs if p.phase == 1) == 14 == len(PHASE1_IDS)
        assert sum(1 for p in progs if p.phase == 2) == 11
        p = next(p for p in progs if p.program_id == "FrmWPUPjtPo")
        assert p.program_name == "프로젝트구매발주입력" and code_name(p.screen_kind) == "입력"
        assert p.route == "/pu/FrmWPUPjtPo" and p.api_prefix == "/api/v1/pu/FrmWPUPjtPo"
        kinds = {p.program_name: code_name(p.screen_kind) for p in progs}
        assert kinds["프로젝트구매입고정산처리"] == "처리" and kinds["프로젝트자재구매진행조회"] == "조회"
        # 메뉴에 나온다: 프로그램마다 메뉴 항목이 있고 업무메뉴에 보인다(화면 코드가 없어 "준비 중")
        items = list(s.scalars(select(SyProcMenuItem).where(SyProcMenuItem.program_seq.in_([p.program_seq for p in progs]))))
        assert len(items) == 25 and all(i.show_in_menu for i in items)
        per_menu = {}
        for i in items:
            per_menu.setdefault(i.proc_menu_seq, []).append(i)
        by_id = {mid: len(per_menu.get(m.proc_menu_seq, [])) for mid, m in menus.items() if mid != "PUR-006"}  # 006은 외주 테스트
        assert by_id == {"PUR-001": 2, "PUR-002": 6, "PUR-003": 4, "PUR-004": 6, "PUR-005": 7}
        assert code_name(items[0].elem_kind)


def test_numbering_rules_are_01s(db):  # 03 4.5: 채번 규칙 아홉은 01 seed에 있다(03은 더하지 않는다). 견본 번호
    with db() as s:
        assert next_no("PU_REQ", date(2026, 12, 4), session=s) == "PUPOReq202612040001"
        assert next_no("PU_APPRO", date(2026, 12, 4), session=s) == "PUApproReq202612040001"
        assert next_no("PU_DELV", date(2026, 12, 18), session=s) == "PUDelv202612180001"
        assert next_no("PU_IN", date(2026, 12, 18), session=s) == "PUIn202612180001"
        assert next_no("PU_SETTLE", date(2026, 12, 31), session=s) == "PUSettle202612310001"
        assert next_no("PU_PO", date(2026, 12, 5), session=s) == "PUPO202612050001"
        assert next_no("PU_PO", date(2026, 12, 5), session=s) == "PUPO202612050002"  # 날짜별 일련번호


EXPECTED_AUTH = {  # 8.1절 표를 그룹 이름으로 옮긴 것. RW / R
    "PUR-001": {"구매/수입": "RW", "관리자": "R", "회계": "R", "영업/수출": "R", "생산": "R", "품질": "R", "프로젝트": "R"},
    "PUR-002": {"구매/수입": "RW", "관리자": "R", "인사": "R", "회계": "R", "영업/수출": "R", "생산": "R", "품질": "R",
                "프로젝트": "R"},
    "PUR-003": {"구매/수입": "RW", "관리자": "R", "회계": "R", "생산": "R", "품질": "R", "프로젝트": "R"},
    "PUR-004": {"구매/수입": "RW", "관리자": "R", "회계": "R", "생산": "R", "프로젝트": "R"},
    "PUR-005": {"구매/수입": "RW", "관리자": "R", "회계": "R", "생산": "R", "품질": "R", "프로젝트": "R"},
}


def test_seed_group_auth_matches_8_1(db):  # 03 8.1 그룹 권한. 협력사(소속 외 근로자)에는 주지 않는다
    with db() as s:
        rows = s.execute(select(SyProcMenu.proc_menu_id, SyUserGroup.group_name, SyGroupDetailAuth)
                         .join(SyGroupDetailAuth, SyGroupDetailAuth.proc_menu_seq == SyProcMenu.proc_menu_seq)
                         .join(SyUserGroup, SyUserGroup.group_seq == SyGroupDetailAuth.group_seq)
                         .where(SyProcMenu.proc_menu_id.in_(list(EXPECTED_AUTH)))).all()
        got = {}
        for mid, g, d in rows:
            got.setdefault(mid, {})[g] = "RW" if d.can_rw else "R"
            assert d.can_read and d.can_excel and d.can_print == d.can_rw and not d.can_amount
        assert got == EXPECTED_AUTH
        assert all("협력사" not in v for v in got.values())


def _principal(s, user_id: str) -> Principal:
    u = s.scalars(select(SyUser).where(SyUser.user_id == user_id)).one()
    return Principal(user_seq=u.user_seq, user_id=u.user_id, emp_seq=u.emp_seq, group_seqs=tuple(user_group_seqs(s, u.user_seq)))


def test_effective_auth_exceptions(db, make_user):  # 8.1: 환경설정은 구매팀장만 쓰기, 요청 부서는 요청입력만 쓰기, 회계는 정산만 쓰기
    make_user("pu_buyer", ["구매/수입"])
    make_user("pu_acct", ["회계"])
    make_user("pu_dsgn", ["프로젝트"])
    with db() as s:
        buyer, acct, dsgn = _principal(s, "pu_buyer"), _principal(s, "pu_acct"), _principal(s, "pu_dsgn")
        a = lambda p, pid: screen_auth(s, p, pid)  # noqa: E731
        assert a(buyer, "FrmWPUPjtPo").can_rw and a(buyer, "FrmWPUPrice").can_rw
        assert a(buyer, "FrmWPUEnv").can_read and not a(buyer, "FrmWPUEnv").can_rw  # 구매팀원은 환경설정을 읽기만
        assert a(acct, "FrmWPUPjtSettle").can_rw and not a(acct, "FrmWPUPjtIn").can_rw and a(acct, "FrmWPUPjtIn").can_read
        assert a(acct, "FrmWPUSettle").can_rw and not a(acct, "FrmWPUIn").can_rw
        assert a(dsgn, "FrmWPUPjtReq").can_rw and a(dsgn, "FrmWPUPjtProgress").can_read
        assert not a(dsgn, "FrmWPUPjtProgress").can_rw and not a(dsgn, "FrmWPUPjtPo").can_rw
        assert a(dsgn, "FrmWPUReq").can_rw and not a(dsgn, "FrmWPUPo").can_rw
        boss = s.scalars(select(SyUser).where(SyUser.user_id == "100009")).first()  # 구매팀장 노은정
        assert boss is not None
        assert screen_auth(s, _principal(s, "100009"), "FrmWPUEnv").can_rw  # 사용자 예외


def test_seed_env_3_3(db):  # 03 3.3 구매환경설정 아홉 키와 기본값
    want = {"PU_DIRECT_PO": ("check", "0"), "PU_AUTO_IN_NOINSP": ("check", "1"), "PU_AUTO_IN_PASS": ("check", "1"),
            "PU_OVER_DELV_RATE": ("number", "0"), "PU_BUDGET_CTRL": ("check", "0"), "PU_BUDGET_ACCT_PU": ("text", "직접재료비"),
            "PU_BUDGET_ACCT_OS_MAKE": ("text", "외주가공비"), "PU_BUDGET_ACCT_OS_SVC": ("text", "외주용역비"),
            "PU_KRW_ROUND": ("text", "절사")}
    with db() as s:
        envs = {e.env_key: e for e in s.scalars(select(SyEnv).where(SyEnv.env_key.like("PU_%")))}
        assert {k: (e.value_type, e.env_value) for k, e in envs.items()} == want
        assert all(e.env_node == "구매/외주" and e.owner_doc == "03" and not e.is_developer for e in envs.values())
        from plant_common.settings import env_bool, env_int

        assert env_bool("PU_AUTO_IN_PASS", False, session=s) is True and env_bool("PU_BUDGET_CTRL", True, session=s) is False
        assert env_int("PU_OVER_DELV_RATE", 9, session=s) == 0


def test_seed_action_appr_job_confirm(db):  # 8.1 Action 연결, 9.1 결재 연동 화면, IF-PMS-08 예약 작업, 확정권한
    with db() as s:
        act = s.scalars(select(SyAction).where(SyAction.action_cd == "PU.SETTLE.CANCEL")).one()
        prog = s.get(SyProgram, act.program_seq)
        assert prog.program_id == "FrmWPUPjtSettle"
        dp = {c.doc_kind_cd: [s.get(SyProgram, p.program_seq).program_id for p in s.scalars(
            select(SyApprDocProg).where(SyApprDocProg.doc_kind_seq == c.doc_kind_seq))]
            for c in s.scalars(select(SyApprDocCfg))}
        assert dp["ApprovalReqPMS"] == ["FrmWPUPjtAppro"] and dp["ApprovalReq"] == ["FrmWPUAppro"]
        row = s.scalars(select(SyApprDocProg).join(SyApprDocCfg, SyApprDocCfg.doc_kind_seq == SyApprDocProg.doc_kind_seq)
                        .where(SyApprDocCfg.doc_kind_cd == "ApprovalReqPMS")).one()
        assert (row.seq_ctrl_name, row.no_ctrl_name, row.head_table) == ("appro_seq", "appro_no", "pu_appro")
        job = s.scalars(select(SyJob).where(SyJob.task_name == "IF-PMS-08.PROCURE")).one()
        assert code_name(job.job_kind) == "매일" and job.owner_doc == "03" and job.use_yn
        ca = s.scalars(select(SyConfirmAuth).where(SyConfirmAuth.confirm_target == code("1020", "구매요청"))).all()
        boss = s.scalars(select(SyUser).where(SyUser.user_id == "100009")).one()
        assert [c.user_seq for c in ca] == [boss.user_seq] and ca[0].can_confirm and ca[0].can_cancel


# ---------------------------------------------------------------- 처리 계약 (services.py)


def test_pending_list_matches_stubs():  # PENDING은 NotImplementedError를 던지는 함수 목록과 같다
    import inspect as pyinspect

    from erp.modules.pu import services

    funcs = {n: f for n, f in vars(services).items() if pyinspect.isfunction(f) and f.__module__ == services.__name__
             and not n.startswith("_")}
    stubs = {n for n, f in funcs.items() if "NotImplementedError" in pyinspect.getsource(f)}
    assert stubs == set(services.PENDING)
    for n in services.PENDING:
        assert "ERP 03" in (funcs[n].__doc__ or ""), n  # docstring에 설계서 절 번호
    assert "confirm_appro" not in services.PENDING and "build_appro_body" not in services.PENDING  # 결재 연동 묶음에서 구현
    assert "procurement_status_rows" not in services.PENDING  # 발주·납기·진행조회 묶음에서 구현(tests/pu/test_FrmWPUPjtProgress.py)
    assert "create_purchase_in" not in services.PENDING  # 납품·입고·정산 묶음에서 구현(tests/pu/test_FrmWPUPjtIn.py)


def _kit(s):
    return (s.scalars(select(DaItem)).first(), s.scalars(select(DaCust).order_by(DaCust.cust_seq)).all(),
            s.scalars(select(DaUnit)).first())


def test_lookup_purchase_price(db):  # 03 7.5: 확정·사용 중·기간 안의 단가, 기본거래처 또는 지정 거래처, 없으면 None
    with _ctx(), db() as s:
        it, custs, un = _kit(s)
        a, b = custs[0], custs[1]

        def add(cust, price, frm, to=None, **kw):
            s.add(PuPrice(item_seq=it.item_seq, cust_seq=cust.cust_seq, cur_code=kw.pop("cur", "KRW"), pu_unit=un.unit_seq,
                          price=price, valid_from=frm, valid_to=to, **kw))

        add(a, 48000, date(2026, 1, 1), is_default=True, is_confirmed=True)
        add(a, 50000, date(2026, 7, 1), is_default=True, is_confirmed=True)  # 7월부터 새 단가
        add(b, 47000, date(2026, 1, 1), is_confirmed=True, cur="USD")
        add(b, 1, date(2026, 1, 1), is_confirmed=False, cur="EUR", is_default=True)  # 미확정은 쓰지 않는다
        s.flush()
        from erp.modules.pu.services import lookup_purchase_price as look

        r = look(s, it.item_seq, date(2026, 3, 1))
        assert (r.cust_seq, r.cur_code, r.price, r.pu_unit) == (a.cust_seq, "KRW", 48000, un.unit_seq)
        assert look(s, it.item_seq, date(2026, 8, 1)).price == 50000  # (2) 적용 기간
        r = look(s, it.item_seq, date(2026, 8, 1), b.cust_seq)  # (2) 거래처를 바꾸면 그 거래처의 단가
        assert (r.cust_seq, r.cur_code, r.price) == (b.cust_seq, "USD", 47000)  # 환산은 부른 쪽이 한다
        assert look(s, it.item_seq, date(2025, 12, 31)) is None  # (3) 맞는 단가가 없으면 비운다
        assert look(s, it.item_seq, date(2026, 3, 1), custs[2].cust_seq) is None
        s.rollback()


def test_bom_progress_qty_counts_requests_minus_stopped_remainder(db):  # 03 7.1 재료자원 진행수량 조회 처리
    from erp.modules.os.models import OsContractReq, OsContractReqRow
    from erp.modules.pu.services import bom_progress_qty, bom_progress_total

    with _ctx(), db() as s:
        it, _custs, un = _kit(s)
        dept, emp = s.scalars(select(DaDept)).first(), s.scalars(select(HrEmp)).first()
        req = PuReq(req_no="T-REQ-1", doc_kind="PJT", req_date=date(2026, 12, 4), dept_seq=dept.dept_seq, emp_seq=emp.emp_seq,
                    req_kind=code("5001", "프로젝트재료자원"), is_confirmed=True)
        s.add(req)
        s.flush()
        common = dict(req_seq=req.req_seq, item_seq=it.item_seq, unit_code=un.unit_seq, due_req_date=date(2027, 2, 15),
                      in_out_kind=code("5003", "내수"), progress=code("5005", "작성"), from_kind="PJBOM", from_seq=900)
        s.add_all([
            PuReqRow(serl=1, req_qty=100, from_serl=1, unit_seq=11, **common),
            PuReqRow(serl=2, req_qty=50, from_serl=1, unit_seq=12, **common),
            PuReqRow(serl=3, req_qty=40, appro_qty=15, from_serl=2, is_stopped=True, **common),  # 중단: 미진행 25를 뺀다
            PuReqRow(serl=4, req_qty=7, from_serl=3, **{**common, "from_seq": 901}),  # 다른 프로젝트
        ])
        oreq = OsContractReq(creq_no="T-OREQ-1", creq_date=date(2026, 12, 4), emp_seq=emp.emp_seq, dept_seq=dept.dept_seq,
                             os_type=code("5010", "외주제작"))
        s.add(oreq)
        s.flush()
        s.add(OsContractReqRow(creq_seq=oreq.creq_seq, serl=1, item_seq=it.item_seq, qty=24, ctr_qty=0, from_kind="PJBOM",
                               from_seq=900, from_serl=1, progress=code("5005", "작성")))
        s.flush()
        rows = {b.bom_serl: b for b in bom_progress_qty(s, 900)}
        assert sorted(rows) == [1, 2]
        assert rows[1].qty == 174 and rows[1].by_unit == {11: 100, 12: 50, None: 24}  # 구매요청 150 + 외주요청 24, 호기별
        assert rows[2].qty == 15  # 40 − (40 − 15)
        assert [b.qty for b in bom_progress_qty(s, 900, 5)] == [0]  # 요청이 없어도 0인 한 건(02가 0으로 되돌린다)
        assert bom_progress_total(s, 900, 1) == 174
        s.rollback()


def test_receive_slip_deleted_clears_settle(db):  # 05 9절 전표 삭제 통지 → 정산취소 가능 (03 5.15)
    from erp.modules.pu.models import PuSettle
    from erp.modules.pu.services import receive_slip_deleted

    with _ctx(), db() as s:
        cu = s.scalars(select(DaCust)).first()
        st = PuSettle(settle_no="T-ST-1", doc_kind="PJT", acc_date=date(2026, 12, 31), cust_seq=cu.cust_seq,
                      tax_inv_date=date(2026, 12, 31), evid_code="3001001", settle_unit="5013001", slip_seq=77, slip_no="X-1")
        s.add(st)
        s.flush()
        assert receive_slip_deleted(s, "PUSETTLE", st.settle_seq, 78) is False  # 다른 전표면 건드리지 않는다
        assert st.slip_seq == 77
        assert receive_slip_deleted(s, "PUSETTLE", st.settle_seq, 77) is True
        assert st.slip_seq is None and st.slip_no is None
        assert receive_slip_deleted(s, "PUSETTLE", st.settle_seq, 77) is True  # 이미 비었으면 참
        assert receive_slip_deleted(s, "OSSETTLE", st.settle_seq, 77) is False  # 이 모듈의 종류가 아니다
        s.rollback()


# ---------------------------------------------------------------- 등록형 확장점·코드도움


def _reasons(s, table, seq):
    """구매 쪽 검사 함수를 직접 부른다. 다른 모듈의 시험이 전역 등록 목록(`IN_USE`)을 비우거나 바꿔도 흔들리지 않게 한다."""
    from erp.modules.pu.codehelps import links

    fn = {"da_cust": links._cust_in_use, "da_item": links._item_in_use, "da_wh": links._wh_in_use,
          "da_unit": links._unit_in_use}[table]
    r = fn(s, seq)
    return [r] if r else []


def test_in_use_checks_registered(db):  # 모듈 구현 안내 6절: 구매 문서가 쓴 거래처·품목·단위는 01 화면에서 지울 수 없다
    with _ctx(), db() as s:
        it, custs, un = _kit(s)
        wh = s.scalars(select(DaWh)).first()
        assert not any("구매" in r for r in _reasons(s, "da_cust", custs[0].cust_seq))  # 쓰기 전
        s.add(PuPrice(item_seq=it.item_seq, cust_seq=custs[0].cust_seq, cur_code="KRW", pu_unit=un.unit_seq, price=1,
                      valid_from=date(2026, 1, 1)))
        dept, emp = s.scalars(select(DaDept)).first(), s.scalars(select(HrEmp)).first()
        req = PuReq(req_no="T-REQ-2", doc_kind="GEN", req_date=date(2026, 12, 4), dept_seq=dept.dept_seq, emp_seq=emp.emp_seq,
                    req_kind=code("5001", "기타요청"))
        s.add(req)
        s.flush()
        s.add(PuReqRow(req_seq=req.req_seq, serl=1, item_seq=it.item_seq, unit_code=un.unit_seq, req_qty=1,
                       due_req_date=date(2027, 1, 1), in_out_kind=code("5003", "내수"), progress=code("5005", "작성"),
                       wh_seq=wh.wh_seq))
        s.flush()
        assert any("구매" in r for r in _reasons(s, "da_cust", custs[0].cust_seq))
        assert not any("구매" in r for r in _reasons(s, "da_cust", custs[3].cust_seq))
        assert any("구매" in r for r in _reasons(s, "da_item", it.item_seq))
        assert any("구매" in r for r in _reasons(s, "da_wh", wh.wh_seq))
        assert any("구매" in r for r in _reasons(s, "da_unit", un.unit_seq))
        from erp.modules.pu.codehelps.links import _item_unit_in_use

        assert "구매" in _item_unit_in_use(s, it.item_seq, un.unit_seq)
        assert _item_unit_in_use(s, it.item_seq, un.unit_seq + 999) is None

        s.rollback()


def test_document_codehelps_and_lookups(db):  # 코드도움 `pu_*`와 register_lookup
    for kind in ("pu_req", "pu_appro", "pu_po", "pu_delv", "pu_in"):
        assert kind in HELPS and kind in LOOKUPS
    with _ctx(), db() as s:
        dept, emp = s.scalars(select(DaDept)).first(), s.scalars(select(HrEmp)).first()
        for no, kind in (("T-REQ-A", "PJT"), ("T-REQ-B", "GEN")):
            s.add(PuReq(req_no=no, doc_kind=kind, req_date=date(2026, 12, 4), dept_seq=dept.dept_seq, emp_seq=emp.emp_seq,
                        req_kind=code("5001", "기타요청")))
        s.flush()
        rows = HELPS["pu_req"].fn(HelpRequest(session=s, user=None, q="REQ-A", program_id=None, ctx={}))
        assert [r["pu_req_cd"] for r in rows] == ["T-REQ-A"]
        rows = HELPS["pu_req"].fn(HelpRequest(session=s, user=None, q="T-REQ", program_id=None, ctx={"doc_kind": "GEN"}))
        assert [r["pu_req_cd"] for r in rows] == ["T-REQ-B"]
        from erp.lookups import fill_help

        out = fill_help(s, [{"pu_req_seq": rows[0]["pu_req_seq"]}], "pu_req_seq", "pu_req")
        assert out[0]["pu_req_cd"] == "T-REQ-B"
        s.rollback()
