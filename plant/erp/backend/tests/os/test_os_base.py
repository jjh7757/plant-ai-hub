"""외주(os) 바탕: 테이블(6.15~6.22), 기준 seed(2·8.1절), 코드도움·확장점, 서비스 계약 (ERP 03). 화면은 모두 2차이고 아직 없다."""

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
from erp.lookups import LOOKUPS, fill_help
from erp.modules.da import services as da_services
from erp.modules.da.models import DaCust, DaDept, DaItem, DaUnit
from erp.modules.hr.models import HrEmp
from erp.modules.os.models import OsContract, OsContractItem, OsContractReq, OsContractReqRow, OsSettle
from erp.modules.os.programs import PROGRAM_IDS
from erp.modules.sy.models import (
    SyApprDocCfg, SyApprDocProg, SyConfirmAuth, SyGroupDetailAuth, SyProcMenu, SyProcMenuItem, SyProgram, SyUser,
    SyUserGroup,
)
from erp.modules.sy.services import screen_auth, user_group_seqs

COMMON = {"company_seq", "biz_unit_seq", "created_by", "created_at", "updated_by", "updated_at"}
PJT = ["pjt_seq", "unit_seq", "wbs_key"]
FROM = ["from_kind", "from_seq", "from_serl"]
STOP = ["is_stopped", "stopped_at", "stopped_by"]
CONFIRM = ["is_confirmed", "confirmed_at", "confirmed_by"]

# 설계서 6.15~6.22의 칸(공통 칸 제외). `attach_group_seq`(os_contract)는 설계서 6절에 없고 5.23절 첨부파일관리 탭 때문에 더했다.
EXPECT = {
    "os_contract_req": ["creq_seq", "creq_no", "creq_date", "emp_seq", "dept_seq", "os_type", "cur_code", "ex_rate", "req_name",
                        "req_motive", "remark"],  # 6.15
    "os_contract_req_row": ["creq_seq", "serl", *PJT, "is_std_item", "item_seq", "qty", "price", "amt", "ctr_proc_kind",
                            "budget_acct_seq", *CONFIRM, "ctr_qty", "progress", *STOP, *FROM],  # 6.16
    "os_contract": ["ctr_seq", "ctr_no", "rev", "is_current", "rev_reason", "ctr_name", "ctr_from", "ctr_to", "cust_seq",
                    "ctr_date", "os_type", "emp_seq", "dept_seq", "cur_code", "ex_rate", "ctr_amt", "status", *CONFIRM,
                    "appr_status", "appr_doc_id", "appr_round", "confirm_fail_msg", "remark", "attach_group_seq"],  # 6.17
    "os_contract_item": ["ctr_seq", "serl", *PJT, "item_seq", "qty", "price", "price_unit", "amt", "vat_amt", "tot_amt",
                         "krw_price", "krw_amt", "due_date", "delv_qty", "last_delv_date", "budget_acct_seq", *FROM],  # 6.18
    "os_contract_pay_cond": ["ctr_seq", "serl", "pay_cond", "pay_rate", "pay_amt", "pay_vat", "tot_pay", "krw_pay_amt",
                             "krw_pay_vat", "krw_tot_pay", "pay_due_date"],  # 6.19
    "os_pay_plan": ["plan_seq", "ctr_seq", "item_serl", "cond_serl", *PJT, "pay_rate", "pay_amt", "pay_vat", "tot_pay",
                    "krw_pay_amt", "krw_pay_vat", "krw_tot_pay", "pay_due_date", "is_confirmed", *STOP, "settle_status",
                    "settle_seq"],  # 6.20
    "os_settle": ["settle_seq", "settle_no", "settle_date", "cust_seq", "emp_seq", "dept_seq", "tax_inv_date", "evid_code",
                  "krw_amt_sum", "krw_vat_sum", "krw_tot_sum", "slip_seq", "slip_no", "remark"],  # 6.21
    "os_settle_row": ["settle_seq", "serl", "from_kind", "from_seq", "ctr_seq", *PJT, "item_seq", "cur_code", "pay_amt", "pay_vat",
                      "tot_pay", "krw_amt", "krw_vat", "krw_tot", "summary", "budget_acct_seq", "cc_seq"],  # 6.22
}


def _ctx():
    return ctxmod.use(user_seq=None, actor_kind="system", actor_label="test")


def test_eight_tables_with_design_columns(db):  # 03 6.15~6.22: 표 8개, 칸이 설계서와 같다
    assert len(EXPECT) == 8
    with db() as s:
        insp = inspect(s.get_bind())
        assert {n for n in insp.get_table_names() if n.startswith("os_")} == set(EXPECT)
        for t, cols in EXPECT.items():
            got = {c["name"] for c in insp.get_columns(t)} - COMMON
            assert got == set(cols), (t, sorted(got ^ set(cols)))


def test_types_keys_and_unique():  # 6.17 유일 (company_seq, ctr_no, rev), 6.19 지급비율 (7,4), 원화는 정수
    t = Base.metadata.tables
    uq = {tuple(sorted(c.name for c in u.columns)) for u in t["os_contract"].constraints if u.__class__.__name__ == "UniqueConstraint"}
    assert ("company_seq", "ctr_no", "rev") in uq
    assert str(t["os_contract_pay_cond"].c.pay_rate.type) == "NUMERIC(7, 4)"
    assert str(t["os_contract_item"].c.qty.type) == "NUMERIC(19, 5)" and str(t["os_contract_item"].c.krw_amt.type) == "BIGINT"
    assert str(t["os_contract"].c.rev.type) == "CHAR(2)"
    assert [c.name for c in t["os_contract_item"].primary_key.columns] == ["ctr_seq", "serl"]
    assert [c.name for c in t["os_pay_plan"].primary_key.columns] == ["plan_seq"]


def test_ddl_compiles_for_sql_server():
    for name in EXPECT:
        ddl = str(CreateTable(Base.metadata.tables[name]).compile(dialect=mssql.dialect()))
        assert f"CREATE TABLE {name}" in ddl


def test_no_foreign_key_to_other_modules():  # 다른 모듈의 테이블은 정수 칸만. 외래 키는 외주 안(머리-명세)뿐이다
    for name in EXPECT:
        for fk in Base.metadata.tables[name].foreign_keys:
            assert fk.column.table.name.startswith("os_"), (name, fk.target_fullname)


def test_seed_menu_programs_and_auth(db, make_user):  # 03 2절 [PJT외주] 7개(2차), 8.1절 권한
    with db() as s:
        menu = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id == "PUR-006")).one()
        assert menu.proc_menu_name == "[PJT외주] 외주계약" and code_name(menu.main_menu) == "구매/수입"
        progs = list(s.scalars(select(SyProgram).where(SyProgram.program_id.like("FrmWOS%"))))
        assert len(progs) == 7 == len(PROGRAM_IDS) and all(p.phase == 2 for p in progs)
        names = {p.program_id: (p.program_name, code_name(p.screen_kind)) for p in progs}
        assert names == {
            "FrmWOSReq": ("프로젝트외주계약요청입력", "입력"), "FrmWOSReqList": ("프로젝트외주계약요청조회", "조회"),
            "FrmWOSContract": ("프로젝트외주계약입력", "입력"), "FrmWOSPayGen": ("프로젝트외주계약지급내역생성", "팝업"),
            "FrmWOSConfirm": ("프로젝트외주계약확정입력", "처리"), "FrmWOSPayPlanList": ("프로젝트외주지급예정내역조회", "조회"),
            "FrmWOSSettle": ("프로젝트외주정산처리입력", "입력")}
        assert all(p.api_prefix == f"/api/v1/os/{p.program_id}" for p in progs)
        items = list(s.scalars(select(SyProcMenuItem).where(SyProcMenuItem.proc_menu_seq == menu.proc_menu_seq)))
        assert len(items) == 7 and all(i.show_in_menu for i in items)
        rows = s.execute(select(SyUserGroup.group_name, SyGroupDetailAuth).join(
            SyGroupDetailAuth, SyGroupDetailAuth.group_seq == SyUserGroup.group_seq).where(
            SyGroupDetailAuth.proc_menu_seq == menu.proc_menu_seq)).all()
        assert {g: ("RW" if d.can_rw else "R") for g, d in rows} == {"구매/수입": "RW", "회계": "R", "프로젝트": "R", "관리자": "R"}
    make_user("os_acct", ["회계"])
    make_user("os_pm", ["프로젝트"])
    with db() as s:
        def pr(uid):
            u = s.scalars(select(SyUser).where(SyUser.user_id == uid)).one()
            return Principal(user_seq=u.user_seq, user_id=uid, emp_seq=u.emp_seq, group_seqs=tuple(user_group_seqs(s, u.user_seq)))

        assert screen_auth(s, pr("os_acct"), "FrmWOSSettle").can_rw and not screen_auth(s, pr("os_acct"), "FrmWOSContract").can_rw
        assert screen_auth(s, pr("os_pm"), "FrmWOSContract").can_read and not screen_auth(s, pr("os_pm"), "FrmWOSContract").can_rw


def test_seed_appr_confirm_auth_and_numbering(db):  # 9.1 PjtOSContract 화면, 8.1 확정권한 `프로젝트외주계약`, 4.5 채번(01 seed)
    with db() as s:
        row = s.scalars(select(SyApprDocProg).join(SyApprDocCfg, SyApprDocCfg.doc_kind_seq == SyApprDocProg.doc_kind_seq)
                        .where(SyApprDocCfg.doc_kind_cd == "PjtOSContract")).one()
        assert s.get(SyProgram, row.program_seq).program_id == "FrmWOSContract"
        assert (row.seq_ctrl_name, row.no_ctrl_name, row.head_table) == ("ctr_seq", "ctr_no", "os_contract")
        boss = s.scalars(select(SyUser).where(SyUser.user_id == "100009")).one()
        ca = s.scalars(select(SyConfirmAuth).where(SyConfirmAuth.confirm_target == code("1020", "프로젝트외주계약"))).all()
        assert [c.user_seq for c in ca] == [boss.user_seq]
        assert next_no("OS_REQ", date(2026, 12, 4), session=s) == "202612040001"
        assert next_no("OS_CONTRACT", date(2026, 12, 6), session=s) == "202612060001"
        assert next_no("OS_SETTLE", date(2026, 12, 31), session=s) == "202612310001"
        assert code("5010", "외주용역") == "5010002" and code("5011", "잔금") == "5011003"  # 코드는 구매 seed가 넣는다


def test_pending_list_matches_stubs():
    import inspect as pyinspect

    from erp.modules.os import services

    funcs = {n: f for n, f in vars(services).items() if pyinspect.isfunction(f) and f.__module__ == services.__name__
             and not n.startswith("_")}
    stubs = {n for n, f in funcs.items() if "NotImplementedError" in pyinspect.getsource(f)}
    assert stubs == set(services.PENDING)
    assert all("ERP 03" in (funcs[n].__doc__ or "") for n in services.PENDING)
    with pytest.raises(NotImplementedError):
        services.confirm_contract(None, 1, None)


def _contract(s, no="T-OC-1", rev="00", cust=None, current=True):
    dept, emp = s.scalars(select(DaDept)).first(), s.scalars(select(HrEmp)).first()
    cust = cust or s.scalars(select(DaCust)).first()
    c = OsContract(ctr_no=no, rev=rev, is_current=current, ctr_name="헤더 노즐 가공 외주", cust_seq=cust.cust_seq,
                   ctr_date=date(2026, 12, 6), os_type=code("5010", "외주제작"), emp_seq=emp.emp_seq, dept_seq=dept.dept_seq,
                   cur_code="KRW", status=code("1018", "작성"))
    s.add(c)
    s.flush()
    return c


def test_contract_request_progress_subtracts_stopped_remainder(db):  # 03 7.1 외주 부분
    from erp.modules.os.services import contract_request_progress

    with _ctx(), db() as s:
        it = s.scalars(select(DaItem)).first()
        dept, emp = s.scalars(select(DaDept)).first(), s.scalars(select(HrEmp)).first()
        r = OsContractReq(creq_no="T-OR-1", creq_date=date(2026, 12, 4), emp_seq=emp.emp_seq, dept_seq=dept.dept_seq,
                          os_type=code("5010", "외주제작"))
        s.add(r)
        s.flush()
        base = dict(creq_seq=r.creq_seq, item_seq=it.item_seq, progress=code("5005", "작성"), from_kind="PJBOM", from_seq=910)
        s.add_all([OsContractReqRow(serl=1, qty=24, from_serl=7, unit_seq=31, **base),
                   OsContractReqRow(serl=2, qty=10, ctr_qty=4, from_serl=7, is_stopped=True, **base),  # 미진행 6을 뺀다
                   OsContractReqRow(serl=3, qty=5, from_serl=8, **base),
                   OsContractReqRow(serl=4, qty=1, from_serl=7, **{**base, "from_seq": 911})])
        s.flush()
        got = sorted(contract_request_progress(s, 910), key=lambda x: (x[0], x[1] is None, x[1] or 0))
        assert got == [(7, 31, 24), (7, None, 4), (8, None, 5)]
        assert contract_request_progress(s, 910, 8) == [(8, None, 5)]
        s.rollback()


def test_receive_slip_deleted_clears_os_settle(db):  # 05 9절 전표 삭제 통지 (03 5.27)
    from erp.modules.os.services import receive_slip_deleted

    with _ctx(), db() as s:
        cu = s.scalars(select(DaCust)).first()
        dept, emp = s.scalars(select(DaDept)).first(), s.scalars(select(HrEmp)).first()
        st = OsSettle(settle_no="T-OS-1", settle_date=date(2026, 12, 31), cust_seq=cu.cust_seq, emp_seq=emp.emp_seq,
                      dept_seq=dept.dept_seq, slip_seq=5, slip_no="S-5")
        s.add(st)
        s.flush()
        assert receive_slip_deleted(s, "OSSETTLE", st.settle_seq, 6) is False
        assert receive_slip_deleted(s, "OSSETTLE", st.settle_seq, 5) is True and st.slip_seq is None and st.slip_no is None
        assert receive_slip_deleted(s, "PUSETTLE", st.settle_seq, 5) is False
        s.rollback()


def test_codehelps_lookups_and_in_use(db):  # 코드도움 os_creq·os_contract, 확장점(거래처·품목·단위)
    assert {"os_creq", "os_contract"} <= set(HELPS) and {"os_creq", "os_contract"} <= set(LOOKUPS)
    with _ctx(), db() as s:
        it, un = s.scalars(select(DaItem)).first(), s.scalars(select(DaUnit)).first()
        custs = s.scalars(select(DaCust).order_by(DaCust.cust_seq)).all()
        c0 = _contract(s, "T-OC-1", "00", custs[0], current=False)
        c1 = _contract(s, "T-OC-1", "01", custs[0])
        s.add(OsContractItem(ctr_seq=c1.ctr_seq, serl=1, item_seq=it.item_seq, qty=1, price_unit=un.unit_seq,
                             due_date=date(2027, 1, 1)))
        s.flush()
        rows = HELPS["os_contract"].fn(HelpRequest(session=s, user=None, q="T-OC", program_id=None, ctx={}))
        assert [(r["os_contract_cd"], r["rev"]) for r in rows] == [("T-OC-1", "01")]  # 현재 차수만
        assert c0.ctr_seq != c1.ctr_seq  # 6.17 차수마다 새 키
        assert fill_help(s, [{"os_contract_seq": c1.ctr_seq}], "os_contract_seq", "os_contract")[0]["os_contract_cd"] == "T-OC-1"

        from erp.modules.os.codehelps import links

        fns = {"da_cust": links._cust_in_use, "da_item": links._item_in_use, "da_unit": links._unit_in_use}

        def reasons(table, *a):  # 구매 쪽과 같이, 전역 등록 목록 대신 외주 검사 함수를 직접 부른다
            r = fns[table](s, *a)
            return [r] if r else []

        assert any("외주" in r for r in reasons("da_cust", custs[0].cust_seq))
        assert not any("외주" in r for r in reasons("da_cust", custs[4].cust_seq))
        assert any("외주" in r for r in reasons("da_item", it.item_seq))
        assert any("외주" in r for r in reasons("da_unit", un.unit_seq))
        assert "외주" in links._item_unit_in_use(s, it.item_seq, un.unit_seq)
        s.rollback()
