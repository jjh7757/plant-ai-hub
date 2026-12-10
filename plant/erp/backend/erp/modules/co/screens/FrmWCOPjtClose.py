"""프로젝트제조결산처리(통합) (ERP 06 5.10절, 4.1·4.3절, 7.11절) — 프로세스 메뉴 `COS-002` [PJT원가/수익성] 제조원가, 처리 화면.

- 조회조건(설계서의 머리): 회계단위*, 원가연월*, ☐전체선택. 이 화면에 문서 머리가 없어 조회조건에 둔다.
- 탭 `1. 원가계산준비(마감 및 집계)` / `2. 원가 계산`: 단계 시트(고정 목록, `close_engine.STEPS`). 대분류 행(1. 2. 3. 4.)은 고를 수 없다.
  열: 선택, 표준재고단가에적용(회색, 쓰지 않음), 결산처리명, 처리화면실행, 완료여부, 오류여부, 시작시간, 종료시간, 처리결과, 조회화면실행, 작업자.
- [결산처리]: 고른 단계(☐전체선택이면 모든 단계)를 위에서 아래로 돈다. 앞 단계가 완료되지 않으면 멈추고, 단계 오류는 처리결과에 남는다.
- [결산처리취소]: 고른 단계 가운데 가장 앞 단계부터 마지막 단계까지의 결과를 지운다. 두 버튼은 Action권한(`CO.CLOSE.RUN`·`CO.CLOSE.CANCEL`).
- [전월 배부방법 복사처리](탭 1): 프로젝트제조배부방법등록의 [전월데이터복사]와 같은 처리.
- 처리화면실행·조회화면실행: 버튼 칸은 화면 틀에 없어 시트의 Jump 두 개(`처리화면`·`조회화면`)로 둔다. 고른 행의 화면을 회계단위·원가연월 조건으로 연다.
- 마감된 달은 두 버튼이 막힌다(서버). 이 화면은 결산 실행 틀(`close_engine`)만 부르고 계산은 하지 않는다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Errors, Invalid
from plant_common.screen import Action, F, Jump, Screen, ScreenContext, Sheet, Tab, screen
from plant_common.screen.save import required_errors

from ...hr.models import HrEmp
from ...sy.models import SyUser
from .. import alloc_services as al
from .. import close_engine as ce
from ..master_services import month_end

COLS = [
    F("sel", "선택", "check", width=50),
    F("std_price_apply", "표준재고단가에적용", "check", readonly=True, width=80),
    F("step_name", "결산처리명", readonly=True, width=300),
    F("proc_label", "처리화면실행", readonly=True, width=200),
    F("is_done", "완료여부", "check", readonly=True, width=70),
    F("is_error", "오류여부", "check", readonly=True, width=70),
    F("start_time", "시작시간", "datetime", readonly=True, width=150),
    F("end_time", "종료시간", "datetime", readonly=True, width=150),
    F("result_msg", "처리결과", readonly=True, width=360),
    F("view_label", "조회화면실행", readonly=True, width=170),
    F("worker_nm", "작업자", readonly=True, width=110),
    F("step_code", "단계", hidden=True),
    F("is_header", "대분류", "check", hidden=True),
    F("is_skipped", "건너뜀", "check", hidden=True),
    F("proc_program", "처리화면", hidden=True),
    F("view_program", "조회화면", hidden=True),
    F("acc_unit_seq", "회계단위", "int", hidden=True),
    F("yyyymm", "원가연월", "yyyymm", hidden=True),
]


def cond_for(program_id: str, acc: int, ym: str, step_code: str | None = None) -> dict:
    """처리화면·조회화면을 열 때의 조회조건(대상 화면의 조건 이름)."""
    first, last = f"{ym[:4]}-{ym[4:]}-01", month_end(ym).isoformat()
    if program_id == "FrmWCOCloseSlip":  # 전표처리구분은 단계로 정한다(5.14절)
        from .. import close_slip as cs

        kind = next((k for k in cs.KINDS.values() if k.step == step_code), cs.PJT)
        return {"acc_unit_seq": acc, "yyyymm": ym, "slip_kind": kind.name}
    if program_id == "FrmWCOCloseCheckList" and step_code == "T2_4_1_POSTCHECK":
        return {"acc_unit_seq": acc, "yyyymm": ym, "check_kind": "결산 후"}
    if program_id in ("FrmWCOPjtStockList",):
        return {"acc_unit_seq": acc, "yyyymm_from": ym, "yyyymm_to": ym}
    if program_id in ("FrmWCOPjtCostList", "FrmWCOPjtCogsList"):
        return {"acc_unit_seq": acc, "ym_from": ym, "ym_to": ym}
    if program_id == "FrmWACSlipList":
        return {"acc_unit_seq": acc, "acct_date_from": first, "acct_date_to": last}
    if program_id == "FrmWLGLedgerList":
        return {"io_date_from": first, "io_date_to": last}
    if program_id == "FrmWCOCloseCheckList":
        return {"acc_unit_seq": acc, "yyyymm": ym, "check_kind": "결산 전"}
    return {"acc_unit_seq": acc, "yyyymm": ym}


def worker_names(s, rows: list[dict]) -> None:
    ids = {r["worker_seq"] for r in rows if r.get("worker_seq")}
    users = {u.user_seq: u for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_(ids or [-1])))}
    emps = {e.emp_seq: e for e in s.scalars(select(HrEmp).where(HrEmp.emp_seq.in_({u.emp_seq for u in users.values() if u.emp_seq} or [-1])))}
    for r in rows:
        u = users.get(r.get("worker_seq"))
        r["worker_nm"] = (emps[u.emp_seq].emp_name if u and u.emp_seq in emps else u.user_id) if u else None


@screen("FrmWCOPjtClose")
class PjtCloseScreen(Screen):
    name = "프로젝트제조결산처리(통합)"
    kind = "처리"
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("yyyymm", "원가연월", "yyyymm", required=True, default="this_month"),
        F("select_all", "전체선택", "check"),
    ]
    actions = [
        Action(id="run", label="결산처리", need="rw", scope="none", send=["cond", "sheets"], action_cd="CO.CLOSE.RUN",
               ask="고른 결산 단계를 처리하시겠습니까?"),
        Action(id="cancel", label="결산처리취소", need="rw", scope="none", send=["cond", "sheets"], action_cd="CO.CLOSE.CANCEL",
               ask="고른 단계부터 마지막 단계까지의 결산 결과를 지웁니다. 계속하시겠습니까?"),
        Action(id="copy_prev", label="전월 배부방법 복사처리", need="rw", scope="none", send=["cond"],
               ask="전월에 등록한 프로젝트 배부방법을 이 달로 복사할까요?"),
    ]
    tabs = [Tab(id="t1", label=ce.T1, blocks=["tab1"]), Tab(id="t2", label=ce.T2, blocks=["tab2"])]
    sheets = [
        Sheet(id="tab1", label=ce.T1, key=["step_code"], columns=COLS, row_add=False, row_delete=False),
        Sheet(id="tab2", label=ce.T2, key=["step_code"], columns=COLS, row_add=False, row_delete=False),
    ]
    jumps = [
        Jump(id="proc_t1", label="처리화면", target="FrmWCOPjtMatPrice", from_="tab1"),
        Jump(id="view_t1", label="조회화면", target="FrmWCOPjtStockList", from_="tab1"),
        Jump(id="proc_t2", label="처리화면", target="FrmWCOUnitAlloc", from_="tab2"),
        Jump(id="view_t2", label="조회화면", target="FrmWCOPjtCostList", from_="tab2"),
    ]

    @staticmethod
    def _cond(cond: dict | None) -> tuple[int, str]:
        c = cond or {}
        errs = Errors()
        required_errors(PjtCloseScreen.cond, c, "cond", None, errs)
        errs.raise_if_any()
        return int(c["acc_unit_seq"]), ce.check_month(c["yyyymm"])

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        acc, ym = self._cond(cond)
        rows = ce.step_rows(ctx.session, acc, ym)
        worker_names(ctx.session, rows)
        for r in rows:
            r["acc_unit_seq"], r["yyyymm"] = acc, ym
        return {"head": None, "sheets": {"tab1": {"rows": [r for r in rows if r["tab_no"] == 1]},
                                         "tab2": {"rows": [r for r in rows if r["tab_no"] == 2]}}}

    def _picked(self, ctx: ScreenContext, rows: list[dict] | None) -> list[str]:
        if (ctx.cond or {}).get("select_all"):
            return [d.code for d in ce.RUN_STEPS]
        codes = []
        for sid in ("tab1", "tab2"):
            for r in (ctx.sheets or {}).get(sid, []) or []:
                if r.get("sel") and r.get("step_code"):
                    codes.append(r["step_code"])
        for r in rows or []:
            if r.get("step_code") and r.get("sel", True):
                codes.append(r["step_code"])
        codes = [c for c in codes if c in ce.STEP_BY_CODE and not ce.STEP_BY_CODE[c].header]
        if not codes:
            raise Invalid("처리할 결산 단계를 고르십시오(대분류 행은 고를 수 없습니다).")
        return codes

    def action_run(self, ctx: ScreenContext, key, rows, params) -> dict:
        acc, ym = self._cond(ctx.cond)
        r = ce.execute(ctx.session, acc_unit_seq=acc, yyyymm=ym, codes=self._picked(ctx, rows), user_seq=ctx.user.user_seq,
                       company_seq=ctx.user.company_seq)
        return {"message": r["message"], "result": {"done": r["done"], "error": r["error"], "stopped": r["stopped"]}}

    def action_cancel(self, ctx: ScreenContext, key, rows, params) -> dict:
        acc, ym = self._cond(ctx.cond)
        first = min(self._picked(ctx, rows), key=ce.step_index)
        r = ce.cancel(ctx.session, acc_unit_seq=acc, yyyymm=ym, from_code=first, user_seq=ctx.user.user_seq, company_seq=ctx.user.company_seq)
        return {"message": r["message"], "result": {"cleared": r["cleared"], "error": r["error"]}}

    def action_copy_prev(self, ctx: ScreenContext, key, rows, params) -> dict:
        acc, ym = self._cond(ctx.cond)
        n = al.copy_prev_methods(ctx.session, acc, ym)
        return {"message": f"전월 배부방법 {n}건을 복사했습니다."}

    def _open(self, rows: list[dict], which: str) -> dict:
        r = rows[0] if rows else None
        if not r or not r.get("step_code"):
            raise Invalid("단계 행을 고르십시오.")
        pid = r.get(f"{which}_program")
        if not pid:
            raise Invalid("이 단계에는 " + ("처리화면" if which == "proc" else "조회화면") + "이 없습니다.")
        return {"program_id": pid, "cond": cond_for(pid, int(r["acc_unit_seq"]), r["yyyymm"], r.get("step_code"))}

    def jump_proc_t1(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return self._open(rows, "proc")

    def jump_view_t1(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return self._open(rows, "view")

    def jump_proc_t2(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return self._open(rows, "proc")

    def jump_view_t2(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return self._open(rows, "view")
