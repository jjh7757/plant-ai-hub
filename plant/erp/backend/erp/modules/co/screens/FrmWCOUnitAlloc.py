"""프로젝트장비호기별원가배부 (ERP 06 5.13절, 7.6·7.7절) — 프로세스 메뉴 `COS-002`, 처리 화면. 결산 단계 2-3)의 처리화면이다.

- 조회조건(설계서의 머리): 회계단위*, 원가연월*, 프로젝트유형, 프로젝트. [배부처리]는 결산 단계 2-3)을 결산 실행 틀로 돌리고,
  [배부취소]는 그 단계부터 마지막 단계까지의 결과를 지운다(5.10절 취소 규칙).
- 위 시트(프로젝트): 프로젝트번호, 프로젝트명, 매출원가계상시점, 공통 당월원가, 배부한금액, 차액, 배부대상 호기 수, 당월 납품 호기 수.
  행을 고르면 아래 시트(호기): 호기품명, 호기품번, 배부기준, 배부기준값, 비율, 재료비·노무비·경비 배부액, 배부액 합계, 납품일, 매출원가계상률.
- 원가요소마다 배부기준이 다를 수 있어(5.12절 ②) 아래 시트의 배부기준·기준값·비율은 원가요소의 것을 `/`로 이어 보인다.
- 차액 = 공통 당월원가 − 배부한금액. 배부 대상 호기가 없거나 호기관리를 하지 않는 프로젝트는 공통이 호기 0에 남아 차액으로 보인다(7.6절).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.errors import Errors
from plant_common.screen import Action, F, Screen, ScreenContext, Sheet, screen
from plant_common.screen.save import required_errors

from ...pj import services as pj
from ...pj.models import PjProject, PjType, PjUnit
from .. import close_engine as ce
from ..master_services import month_end
from ..models import CoPjtCost, CoUnitCost

STEP = "T2_2_3_UNIT_ALLOC"
ELEMS = ("재료비", "노무비", "경비")

PJT_COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("pjt_no", "프로젝트번호", readonly=True, width=140),
    F("pjt_name", "프로젝트명", readonly=True, width=200),
    F("cogs_point_nm", "매출원가계상시점", readonly=True, width=120),
    F("common_amt", "공통 당월원가", "amount", amount=True, readonly=True),
    F("alloc_amt", "배부한금액", "amount", amount=True, readonly=True),
    F("diff_amt", "차액", "amount", amount=True, readonly=True),
    F("target_cnt", "배부대상 호기 수", "int", readonly=True, width=100),
    F("deliv_cnt", "당월 납품 호기 수", "int", readonly=True, width=100),
]
UNIT_COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("unit_seq", "호기", "int", hidden=True),
    F("unit_name", "호기품명", readonly=True, width=180),
    F("unit_no", "호기품번", readonly=True, width=140),
    F("basis_nm", "배부기준", readonly=True, width=150),
    F("basis_value", "배부기준값", readonly=True, width=160),
    F("rate", "비율", readonly=True, width=120),
    F("mat_amt", "재료비 배부액", "amount", amount=True, readonly=True),
    F("labor_amt", "노무비 배부액", "amount", amount=True, readonly=True),
    F("exp_amt", "경비 배부액", "amount", amount=True, readonly=True),
    F("alloc_sum", "배부액 합계", "amount", amount=True, readonly=True),
    F("deliv_date", "납품일", "date", readonly=True),
    F("cogs_rate", "매출원가계상률", "rate", readonly=True, width=100),
]
_ELEM_COL = {"재료비": "mat_amt", "노무비": "labor_amt", "경비": "exp_amt"}


def _num(v) -> str:
    return format(v.normalize(), "f") if v is not None else ""


def project_rows(s, user, acc: int, ym: str, type_seq: int | None, pjt_seq: int | None) -> list[dict]:
    run = ce.get_run(s, acc, ym)
    if run is None:
        return []
    hogi = code("8013", "호기배부", session=s)
    per: dict[int, dict] = defaultdict(lambda: {"common_amt": 0, "alloc_amt": 0})
    for r in s.scalars(select(CoPjtCost).where(CoPjtCost.run_seq == run.run_seq, CoPjtCost.is_provisional.is_(False))):
        d = per[r.pjt_seq]
        if r.src_kind == hogi:
            if r.unit_seq is not None:
                d["alloc_amt"] += int(r.amt)
        elif r.unit_seq is None:
            d["common_amt"] += int(r.amt)
    alloc_units: dict[int, set] = defaultdict(set)
    for u in s.scalars(select(CoUnitCost).where(CoUnitCost.run_seq == run.run_seq)):
        per.setdefault(u.pjt_seq, {"common_amt": 0, "alloc_amt": 0})  # 전월 재공만 있는 프로젝트도 보인다
        if int(u.alloc_amt or 0):
            alloc_units[u.pjt_seq].add(u.unit_seq)
    ok = pj.accessible_pjt_seqs(s, user)
    first, last = date(int(ym[:4]), int(ym[4:]), 1), month_end(ym)
    out = []
    for p in s.scalars(select(PjProject).where(PjProject.pjt_seq.in_(list(per) or [-1]), PjProject.is_current.is_(True))):
        if (ok is not None and p.pjt_seq not in ok) or (type_seq and p.type_seq != type_seq) or (pjt_seq and p.pjt_seq != pjt_seq):
            continue
        t = s.get(PjType, p.type_seq)
        d = per[p.pjt_seq]
        units = list(s.scalars(select(PjUnit).where(PjUnit.pjt_seq == p.pjt_seq)))
        out.append({"pjt_seq": p.pjt_seq, "pjt_no": p.pjt_no, "pjt_name": p.pjt_name,
                    "cogs_point_nm": (code_name(t.cogs_point_cd, session=s) if t and t.cogs_point_cd else None) or "매출액 발생시",
                    "common_amt": d["common_amt"], "alloc_amt": d["alloc_amt"], "diff_amt": d["common_amt"] - d["alloc_amt"],
                    "target_cnt": len(alloc_units[p.pjt_seq]),
                    "deliv_cnt": sum(1 for u in units if u.is_delivered and u.deliv_date and first <= u.deliv_date <= last)})
    out.sort(key=lambda r: r["pjt_no"])
    return out


def unit_rows(s, user, acc: int, ym: str, pjt_seq: int) -> list[dict]:
    run = ce.get_run(s, acc, ym)
    if run is None or not pj.has_project_access(s, pjt_seq, user):
        return []
    recs: dict[int, list[CoUnitCost]] = defaultdict(list)
    for u in s.scalars(select(CoUnitCost).where(CoUnitCost.run_seq == run.run_seq, CoUnitCost.pjt_seq == pjt_seq)):
        recs[u.unit_seq].append(u)
    out = []
    for unit in s.scalars(select(PjUnit).where(PjUnit.pjt_seq == pjt_seq).order_by(PjUnit.unit_order)):
        rs = sorted(recs.get(unit.unit_seq, []), key=lambda r: ELEMS.index(code_name(r.cost_elem, session=s)) if code_name(r.cost_elem, session=s) in ELEMS else 9)
        row = {"pjt_seq": pjt_seq, "unit_seq": unit.unit_seq, "unit_name": unit.unit_name, "unit_no": unit.unit_no,
               "mat_amt": 0, "labor_amt": 0, "exp_amt": 0, "deliv_date": unit.deliv_date if unit.is_delivered else None, "cogs_rate": None}
        kinds, vals, rates = [], [], []
        for r in rs:
            n = code_name(r.cost_elem, session=s)
            if n in _ELEM_COL:
                row[_ELEM_COL[n]] += int(r.alloc_amt or 0)
            if r.alloc_basis_kind:
                kinds.append(f"{n}:{code_name(r.alloc_basis_kind, session=s)}")
                vals.append(_num(r.alloc_basis_value))
                rates.append(_num(r.alloc_rate))
            row["cogs_rate"] = r.cogs_rate if r.cogs_rate is not None else row["cogs_rate"]
        row["basis_nm"], row["basis_value"], row["rate"] = " / ".join(kinds) or None, " / ".join(vals) or None, " / ".join(rates) or None
        row["alloc_sum"] = row["mat_amt"] + row["labor_amt"] + row["exp_amt"]
        out.append(row)
    return out


@screen("FrmWCOUnitAlloc")
class UnitAllocScreen(Screen):
    name = "프로젝트장비호기별원가배부"
    kind = "처리"
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("yyyymm", "원가연월", "yyyymm", required=True, default="this_month"),
        F("type_seq", "프로젝트유형", "help", help="pj_type"),
        F("pjt_seq", "프로젝트", "help", help="pjt", help_params={"allow_done": True}),
    ]
    actions = [
        Action(id="alloc", label="배부처리", need="rw", scope="none", send=["cond"], action_cd="CO.CLOSE.RUN", ask="호기별 원가배부를 하시겠습니까?"),
        Action(id="cancel", label="배부취소", need="rw", scope="none", send=["cond"], action_cd="CO.CLOSE.CANCEL",
               ask="호기 배부와 그 뒤 결산 단계의 결과를 지웁니다. 계속하시겠습니까?"),
    ]
    sheets = [
        Sheet(id="pjt", label="프로젝트", key=["pjt_seq"], columns=PJT_COLS, editable=False, row_add=False, row_delete=False, total_row=True,
              select_query=True),
        Sheet(id="units", label="호기", key=["pjt_seq", "unit_seq"], columns=UNIT_COLS, editable=False, row_add=False, row_delete=False, total_row=True),
    ]

    @staticmethod
    def _cond(cond: dict | None) -> tuple[int, str]:
        c = cond or {}
        errs = Errors()
        required_errors(UnitAllocScreen.cond, c, "cond", None, errs)
        errs.raise_if_any()
        return int(c["acc_unit_seq"]), ce.check_month(c["yyyymm"])

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        acc, ym = self._cond(cond)
        s = ctx.session
        if key and key.get("pjt_seq"):
            rows = unit_rows(s, ctx.user, acc, ym, int(key["pjt_seq"]))
            return {"head": None, "sheets": {"units": {"rows": rows}}}
        rows = project_rows(s, ctx.user, acc, ym, cond.get("type_seq"), cond.get("pjt_seq"))
        total = {c: sum(r[c] for r in rows) for c in ("common_amt", "alloc_amt", "diff_amt")} if rows else None
        return {"head": None, "sheets": {"pjt": {"rows": rows, "total": total}, "units": {"rows": []}}}

    def action_alloc(self, ctx: ScreenContext, key, rows, params) -> dict:
        acc, ym = self._cond(ctx.cond)
        r = ce.execute(ctx.session, acc_unit_seq=acc, yyyymm=ym, codes=[STEP], user_seq=ctx.user.user_seq, company_seq=ctx.user.company_seq)
        return {"message": r["message"], "result": {"done": r["done"], "error": r["error"]}}

    def action_cancel(self, ctx: ScreenContext, key, rows, params) -> dict:
        acc, ym = self._cond(ctx.cond)
        r = ce.cancel(ctx.session, acc_unit_seq=acc, yyyymm=ym, from_code=STEP, user_seq=ctx.user.user_seq, company_seq=ctx.user.company_seq)
        return {"message": r["message"], "result": {"cleared": r["cleared"], "error": r["error"]}}
