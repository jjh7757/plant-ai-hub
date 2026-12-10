"""프로젝트원가결산전표처리 (ERP 06 5.14절, 6.18절 `co_cogs_slip`, 05 7.2절 6·7·8번) — 프로세스 메뉴 `COS-002`, 처리 화면.

결산 단계 3-1)·3-2)·3-3)의 처리화면이다(결산처리 화면의 "처리화면실행" Jump가 전표처리구분을 조건에 실어 연다). 처리 본문은 `close_slip.py`.

- 조회조건(설계서의 머리): 회계단위*, 원가연월*, 전표처리구분*(프로젝트재료비대체·프로젝트원가대체·프로젝트매출원가), 부서·처리자·비고(전표의 기표부서·
  기표자·비고로 쓴다). 이 화면에 문서 머리가 없어 조회조건에 둔다. 전표행번호는 시트의 열이다(행마다 전표 행이 다르다).
- 시트: 전표처리구분마다 설계서의 열(응답의 `columns`로 바꾼다). 고칠 수 있는 칸은 처리내역·담당부서뿐이다(금액·계정은 결산 결과 그대로).
- [내역조회]: 저장값이 아니라 결산 결과를 다시 읽어 내역을 새로 만든다(5.14절 ①). 전표가 있으면 "기존 전표를 지운 뒤 조회하십시오"(②).
- 저장: 처리내역·담당부서. 전표가 있는 내역은 고칠 수 없다(행 추가·삭제는 없다).
- [전표처리]: 저장된 내역으로 전표를 만들고(회계일 = 원가연월 말일) 전표입력(자동전표) 창을 연다. 결산 전표 유형은 자동승인을 끈 시스템분개라
  그 창에서 [승인처리]한다(05 3.5절). 처리하면 그 결산 단계의 기록을 남긴다. [결산처리]로 돌리면 이 과정을 승인까지 한 번에 한다(5.10절).
- 마감된 달은 내역조회·저장·전표처리를 모두 막는다(5.15절 ①). 버튼은 Action권한 `CO.CLOSE.RUN`.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Conflict, Errors, Invalid
from plant_common.screen import Action, F, Option, Screen, ScreenContext, Sheet, screen
from plant_common.screen.save import required_errors

from ....lookups import fill_help
from ...ac.models import AcAccount, AcSlip
from ...da.models import DaItemAsset
from ...pj.models import PjProject, PjType, PjUnit
from .. import close_engine as ce
from .. import close_slip as cs
from ..models import CoCloseRun, CoCogsSlip, CoCostCenter

_K = list(cs.KINDS)


def _amt(name: str, label: str) -> F:
    return F(name, label, "amount", amount=True, readonly=True, width=130)


_C = {
    "asset_nm": F("asset_nm", "품목자산분류", readonly=True, width=110),
    "pjt_no": F("pjt_no", "프로젝트번호", readonly=True, width=130),
    "unit_name": F("unit_name", "호기품명", readonly=True, width=150),
    "proc_desc": F("proc_desc", "처리내역", width=130),
    "cost_elem_nm": F("cost_elem_nm", "원가요소", readonly=True, width=80),
    "deliv_date": F("deliv_date", "납품일", "date", readonly=True, width=100),
    "cogs_point_nm": F("cogs_point_nm", "매출원가계상시점", readonly=True, width=120),
    "dr_acct_nm": F("dr_acct_nm", "차변계정명", readonly=True, width=120),
    "dr_cost_type_nm": F("dr_cost_type_nm", "차변비용구분", readonly=True, width=90),
    "dr_amt": _amt("dr_amt", "차변금액"),
    "cr_acct_nm": F("cr_acct_nm", "대변계정명", readonly=True, width=120),
    "cr_cost_type_nm": F("cr_cost_type_nm", "대변비용구분", readonly=True, width=90),
    "cr_amt": _amt("cr_amt", "대변금액"),
    "cc_nm": F("cc_nm", "코스트센터", readonly=True, width=130),
    "dept_seq": F("dept_seq", "담당부서", "help", help="dept", width=130),
    "last_work_at": F("last_work_at", "최종작업시간", "datetime", readonly=True, width=150),
    "slip_row_no": F("slip_row_no", "전표행번호", readonly=True, width=140),
}
_KEYS = [F("run_seq", "결산실행", "int", hidden=True), F("slip_kind", "전표처리구분", hidden=True), F("serl", "행번호", "int", hidden=True)]
COLS = {
    cs.MAT.name: ["asset_nm", "pjt_no", "unit_name", "proc_desc", "dr_acct_nm", "dr_cost_type_nm", "dr_amt", "cr_acct_nm", "cr_cost_type_nm", "cr_amt",
                  "cc_nm", "last_work_at", "slip_row_no"],
    cs.PJT.name: ["proc_desc", "pjt_no", "cost_elem_nm", "dr_acct_nm", "dr_amt", "cr_acct_nm", "cr_amt", "dept_seq", "last_work_at", "slip_row_no"],
    cs.COGS.name: ["pjt_no", "unit_name", "deliv_date", "cogs_point_nm", "dr_acct_nm", "dr_amt", "cr_acct_nm", "cr_amt", "cc_nm", "dept_seq",
                   "last_work_at", "slip_row_no"],
}
ALL_COLS = _KEYS + list(_C.values())


def cols_of(kind: str) -> list[F]:
    return _KEYS + [_C[c] for c in COLS[kind]]


def slip_rows(s, run, kind: cs.SlipKind) -> list[dict]:
    rows = cs.saved_rows(s, run, kind)
    accts = {a.acct_seq: a for a in s.scalars(select(AcAccount).where(AcAccount.acct_seq.in_({x for r in rows for x in (r.dr_acct_seq, r.cr_acct_seq)}
                                                                                              or {-1})))}
    slips = {x.slip_seq: x.slip_no for x in s.scalars(select(AcSlip).where(AcSlip.slip_seq.in_({r.slip_seq for r in rows if r.slip_seq} or {-1})))}
    out = []
    for r in rows:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == r.pjt_seq, PjProject.is_current.is_(True))).first() if r.pjt_seq else None
        u = s.get(PjUnit, r.unit_seq) if r.unit_seq else None
        t = s.get(PjType, p.type_seq) if p else None
        a = s.get(DaItemAsset, int(r.item_class)) if r.item_class and r.item_class.isdigit() else None
        cc = s.get(CoCostCenter, r.cc_seq) if r.cc_seq else None
        dr, cr = accts.get(r.dr_acct_seq), accts.get(r.cr_acct_seq)
        out.append({"run_seq": r.run_seq, "slip_kind": r.slip_kind, "serl": r.serl, "asset_nm": a.asset_name if a else None,
                    "pjt_no": p.pjt_no if p else None, "unit_name": u.unit_name if u else None, "proc_desc": r.proc_desc,
                    "cost_elem_nm": cs.elem_name(s, r.cost_elem), "deliv_date": u.deliv_date if u and u.is_delivered else None,
                    "cogs_point_nm": ((code_name(t.cogs_point_cd, session=s) if t and t.cogs_point_cd else None) or "매출액 발생시") if p else None,
                    "dr_acct_nm": dr.acct_name if dr else None, "dr_cost_type_nm": code_name(dr.cost_type, session=s) if dr and dr.cost_type else None,
                    "dr_amt": r.dr_amt, "cr_acct_nm": cr.acct_name if cr else None,
                    "cr_cost_type_nm": code_name(cr.cost_type, session=s) if cr and cr.cost_type else None, "cr_amt": r.cr_amt,
                    "cc_nm": cc.cc_name if cc else None, "dept_seq": r.dept_seq, "last_work_at": r.last_work_at,
                    "slip_row_no": f"{slips.get(r.slip_seq)}-{r.slip_serl}" if r.slip_seq and r.slip_serl else None})
    fill_help(s, out, "dept_seq", "dept")
    return out


@screen("FrmWCOCloseSlip")
class CloseSlipScreen(Screen):
    name = "프로젝트원가결산전표처리"
    kind = "처리"
    buttons = ["query", "save"]
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("yyyymm", "원가연월", "yyyymm", required=True, default="this_month"),
        F("slip_kind", "전표처리구분", "select", required=True, default=cs.PJT.name, options=[Option(value=k, label=k) for k in _K]),
        F("dept_seq", "부서", "help", help="dept"),
        F("emp_seq", "처리자", "help", help="emp"),
        F("remark", "비고"),
    ]
    actions = [
        Action(id="refresh", label="내역조회", need="rw", scope="none", send=["cond"], action_cd="CO.CLOSE.RUN",
               ask="결산 결과를 다시 읽어 내역을 새로 만듭니다(저장한 처리내역·담당부서는 지워집니다). 계속하시겠습니까?"),
        Action(id="post", label="전표처리", need="rw", scope="none", send=["cond"], action_cd="CO.CLOSE.RUN",
               ask="저장된 내역으로 결산 전표를 만드시겠습니까?"),
    ]
    sheets = [Sheet(id="rows", label="결산전표처리 내역", key=["run_seq", "slip_kind", "serl"], columns=ALL_COLS, editable=True, row_add=False,
                    row_delete=False, total_row=True)]

    @staticmethod
    def _cond(cond: dict | None) -> tuple[int, str, cs.SlipKind]:
        c = cond or {}
        errs = Errors()
        required_errors(CloseSlipScreen.cond, c, "cond", None, errs)
        errs.raise_if_any()
        if c.get("slip_kind") not in cs.KINDS:
            raise Invalid(f"전표처리구분은 {'·'.join(_K)} 중 하나입니다.")
        return int(c["acc_unit_seq"]), ce.check_month(c["yyyymm"]), cs.KINDS[c["slip_kind"]]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        acc, ym, kind = self._cond(cond)
        run = ce.get_run(ctx.session, acc, ym)
        rows = slip_rows(ctx.session, run, kind) if run is not None else []
        total = {"dr_amt": sum(int(r["dr_amt"] or 0) for r in rows), "cr_amt": sum(int(r["cr_amt"] or 0) for r in rows)} if rows else None
        return {"head": None, "sheets": {"rows": {"rows": rows, "columns": cols_of(kind.name), "total": total}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict[str, list[dict]]) -> dict:
        s = ctx.session
        n = 0
        for i, r in enumerate(sheets.get("rows") or []):
            st = r.get("_state")
            if st not in ("U",):
                if st in ("A", "D"):
                    raise Conflict("결산전표처리 내역은 [내역조회]로만 만들고 지웁니다.")
                continue
            row = s.get(CoCogsSlip, (r.get("run_seq"), r.get("slip_kind"), r.get("serl")))
            if row is None:
                raise Conflict("내역이 바뀌었습니다. 다시 조회하십시오.")
            run = s.get(CoCloseRun, row.run_seq)
            ce.assert_open(s, run.acc_unit_seq, run.yyyymm)
            if row.slip_seq or cs.slip_of(s, run, cs.KINDS[row.slip_kind]) is not None:
                raise Conflict(f"전표가 있는 내역({row.serl}행)은 고칠 수 없습니다.")
            if "proc_desc" in r:
                row.proc_desc = str(r["proc_desc"])[:50] if r.get("proc_desc") else None
            if "dept_seq" in r:
                row.dept_seq = r.get("dept_seq") or None
            row.last_work_at = clock.now()
            n += 1
        s.flush()
        return {"key": {}, "message": f"내역 {n}행을 저장했습니다."}

    def action_refresh(self, ctx: ScreenContext, key, rows, params) -> dict:
        acc, ym, kind = self._cond(ctx.cond)
        s = ctx.session
        ce.assert_open(s, acc, ym)
        run = cs.run_for(s, acc, ym)
        cs.steps_before_done(s, run, kind)
        made = cs.rebuild_rows(s, run, kind)
        return {"message": f"{kind.name} 내역 {len(made)}행을 결산 결과에서 다시 만들었습니다." if made else "만들 내역이 없습니다(당월 원가처리대상이 아닙니다)."}

    def action_post(self, ctx: ScreenContext, key, rows, params) -> dict:
        acc, ym, kind = self._cond(ctx.cond)
        s = ctx.session
        ce.assert_open(s, acc, ym)
        run = cs.run_for(s, acc, ym)
        cs.steps_before_done(s, run, kind)
        if cs.slip_of(s, run, kind) is not None:
            raise Conflict("이미 전표가 있습니다. 다시 만들려면 [결산처리취소]로 이 전표 단계를 지운 뒤 [내역조회]부터 하십시오.")
        if not cs.saved_rows(s, run, kind):
            raise Conflict("저장된 내역이 없습니다. [내역조회] 뒤에 저장하십시오.")
        c = ctx.cond or {}
        res = cs.post(s, run, kind, ctx.user.user_seq, approve=False, dept_seq=c.get("dept_seq") or None, emp_seq=c.get("emp_seq") or None,
                      remark=c.get("remark") or None)
        ce.record_external(s, run, kind.step, f"전표번호 : {res.slip_no} (승인 전 — 전표입력(자동전표)에서 승인처리)", ctx.user.user_seq)
        return {"message": f"전표 {res.slip_no}를 만들었습니다. 전표입력(자동전표)에서 [승인처리]하십시오.",
                "open": {"program_id": "FrmWACSlipAuto", "key": {"origin_kind": cs.ORIGIN, "origin_seq": cs.origin_seq(run, kind)}}}
