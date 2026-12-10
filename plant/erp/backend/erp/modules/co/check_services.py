"""결산 데이터 체크 (ERP 06 7.10절, 5.17절 결산데이터체크조회, 5.10절 단계 1-1)·4-1)).

- 체크 항목은 `register_check(시점, 코드, 이름, 수준, fn, jump_program)`으로 등록한다. 시점은 `결산 전`·`결산 후`.
  이 파일은 결산 전 항목을 등록한다. 결산 후 항목은 둘째 묶음이 같은 방법으로 더한다(화면과 단계 4-1)이 그대로 읽는다).
- `fn(s, acc_unit_seq, yyyymm) -> CheckOutcome`: 건수(0이면 정상), 금액 차이, 내용, Jump 조건. 읽기만 한다.
- 수준 `오류`는 그 시점의 단계(결산 전 데이터 체크)를 오류로 끝내 뒤 단계를 막는다. `경고`는 막지 않는다.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from .close_data import CostAcctMap, active_biz_units, biz_units_of, labor_hours
from .master_services import cost_scope_accounts, month_end

PRE, POST = "결산 전", "결산 후"
LEVELS = ("오류", "경고")


@dataclass
class CheckOutcome:
    count: int = 0
    diff_amt: int | None = None
    detail: str | None = None
    jump_cond: dict | None = None


@dataclass
class CheckDef:
    timing: str
    code: str
    name: str
    level: str
    fn: Callable[[Session, int, str], CheckOutcome]
    jump_program: str | None = None


CHECKS: dict[str, CheckDef] = {}


def register_check(timing: str, code_: str, name: str, level: str, fn: Callable[[Session, int, str], CheckOutcome],
                   jump_program: str | None = None) -> None:
    if timing not in (PRE, POST) or level not in LEVELS:
        raise ValueError(f"체크 시점·수준이 틀렸습니다: {timing}, {level}")
    CHECKS[code_] = CheckDef(timing, code_, name, level, fn, jump_program)


def run_checks(s: Session, acc_unit_seq: int, yyyymm: str, timing: str) -> list[dict]:
    """체크 결과 행: `{check_code, check_name, level, result(정상·경고·오류), count, diff_amt, detail, jump_program, jump_cond}`."""
    out = []
    for d in CHECKS.values():
        if d.timing != timing:
            continue
        o = d.fn(s, acc_unit_seq, yyyymm)
        out.append({"check_code": d.code, "check_name": d.name, "level": d.level, "result": d.level if o.count else "정상",
                    "count": o.count, "diff_amt": o.diff_amt, "detail": o.detail, "jump_program": d.jump_program if o.count else None,
                    "jump_cond": o.jump_cond if o.count else None})
    return out


def _first(ym: str) -> date:
    return date(int(ym[:4]), int(ym[4:]), 1)


def _list(items, n: int = 5) -> str | None:
    items = [str(x) for x in items]
    if not items:
        return None
    return ", ".join(items[:n]) + (f" 외 {len(items) - n}건" if len(items) > n else "")


def _month_cond(acc: int, ym: str) -> dict:
    return {"acc_unit_seq": acc, "yyyymm": ym}


def _slip_cond(acc: int, ym: str, **kw) -> dict:
    return {"acc_unit_seq": acc, "acct_date_from": _first(ym).isoformat(), "acct_date_to": month_end(ym).isoformat(), **kw}


# ------------------------------------------------------------------ 결산 전 (7.10절 표의 앞 아홉 행)

def _biz_close(s: Session, acc: int, ym: str) -> CheckOutcome:
    """업무마감 5종(05 5.19절: 구매/외주·영업매출·생산실적·물류(수불)·회계비용전표)이 모두 되었는가."""
    from ..ac.close_services import biz_closed
    from ..ac.constants import BIZ_LABELS, BIZ_ORDER

    open_ = [BIZ_LABELS[k] for k in BIZ_ORDER if not biz_closed(s, acc, ym, k)]
    return CheckOutcome(len(open_), detail=_list(open_), jump_cond={"acc_unit_seq": acc, "yyyymm": ym})


def biz_units_with_data(s: Session, acc: int, ym: str) -> set[int]:
    """그 달 자료(수불·작업실적·인적자원 공수·프로젝트출고·전표)가 있는 사업단위(사용중지 포함)."""
    from ..ac.models import AcSlip
    from ..lg.models import LgStockLedger
    from ..pd.models import PdWorkResult
    from ..pj.models import PjMatOut, PjResActual

    biz = biz_units_of(s, acc) or [-1]
    first, last = _first(ym), month_end(ym)
    out: set[int] = set()
    for q in (select(LgStockLedger.biz_unit_seq).where(LgStockLedger.biz_unit_seq.in_(biz), LgStockLedger.ym == ym),
              select(PdWorkResult.biz_unit_seq).where(PdWorkResult.biz_unit_seq.in_(biz), PdWorkResult.work_date >= first, PdWorkResult.work_date <= last),
              select(PjResActual.biz_unit_seq).where(PjResActual.biz_unit_seq.in_(biz), PjResActual.work_ym == ym),
              select(PjMatOut.biz_unit_seq).where(PjMatOut.biz_unit_seq.in_(biz), PjMatOut.out_date >= first, PjMatOut.out_date <= last),
              select(AcSlip.biz_unit_seq).where(AcSlip.biz_unit_seq.in_(biz), AcSlip.acct_date >= first, AcSlip.acct_date <= last)):
        out |= {b for b in s.scalars(q.distinct()) if b is not None}
    return out


def _pjt_close(s: Session, acc: int, ym: str) -> CheckOutcome:
    """회계단위의 사용 중인 모든 사업단위, 그리고 그 달 자료가 있는 사업단위(사용중지라도)에 02 프로젝트마감(`pj_close`)의 마감과
    공수마감이 켜져 있는가."""
    from ..da.models import DaBizUnit
    from ..pj.models import PjClose

    bad = []
    for b in sorted(set(active_biz_units(s, acc)) | biz_units_with_data(s, acc, ym)):
        r = s.scalars(select(PjClose).where(PjClose.biz_unit_seq == b, PjClose.close_ym == ym)).first()
        miss = [n for n, v in (("마감", r and r.is_closed), ("공수마감", r and r.is_mh_closed)) if not v]
        if miss:
            bu = s.get(DaBizUnit, b)
            bad.append(f"{bu.biz_unit_cd if bu else b}({'·'.join(miss)})")
    first = active_biz_units(s, acc)
    return CheckOutcome(len(bad), detail=_list(bad), jump_cond={"biz_unit_seq": first[0], "year": int(ym[:4])} if first else None)


def _mes_labor(s: Session, acc: int, ym: str) -> CheckOutcome:
    """MES에서 받았는데 반영 오류로 대기 중인 노무실적(IF-MES-04)."""
    from ..ac.close_services import mes_receive_errors

    errs = mes_receive_errors(s, ym, ("IF-MES-04",))
    return CheckOutcome(len(errs), detail=_list(f"{a}:{b}" for a, b in sorted(errs, key=str)),
                        jump_cond={"log_from": _first(ym).isoformat(), "log_to": month_end(ym).isoformat()})


def _unapproved(s: Session, acc: int, ym: str) -> CheckOutcome:
    """원가연월에 미승인 비용 전표(비용구분이 있는 계정의 행이 있는 전표)."""
    from ..ac.close_services import has_cost_row_query
    from ..ac.models import AcSlip

    nos = list(s.scalars(select(AcSlip.slip_no).where(AcSlip.acc_unit_seq == acc, AcSlip.acct_date >= _first(ym), AcSlip.acct_date <= month_end(ym),
                                                       AcSlip.is_approved.is_(False), has_cost_row_query()).order_by(AcSlip.slip_no)))
    return CheckOutcome(len(nos), detail=_list(nos), jump_cond=_slip_cond(acc, ym, approved="N"))


def cost_rows(s: Session, acc: int, ym: str):
    """회계실적 집계(7.3절)의 원천: 그 달 승인된 전표의 원가계정범위 계정 행. 결산이 만든 전표(`close_run_seq`)는 뺀다."""
    from ..ac.models import AcAccount, AcSlip, AcSlipRow

    scope = cost_scope_accounts(s)
    q = (select(AcSlipRow, AcSlip, AcAccount).join(AcSlip, AcSlip.slip_seq == AcSlipRow.slip_seq).join(AcAccount, AcAccount.acct_seq == AcSlipRow.acct_seq)
         .where(AcSlip.acc_unit_seq == acc, AcSlip.is_approved.is_(True), AcSlip.acct_date >= _first(ym), AcSlip.acct_date <= month_end(ym),
                AcSlip.close_run_seq.is_(None), AcSlipRow.acct_seq.in_(list(scope) or [-1]))
         .order_by(AcSlip.slip_no, AcSlipRow.serl))
    return list(s.execute(q))


def _no_cost_acct(s: Session, acc: int, ym: str) -> CheckOutcome:
    """원가계정이 없는 원가 범위 계정이 전표에 쓰였는가."""
    m = CostAcctMap(s)
    bad = sorted({f"{a.acct_code} {a.acct_name}" for r, sl, a in cost_rows(s, acc, ym) if m.find(r.acct_seq, r.cost_type or a.cost_type) is None})
    return CheckOutcome(len(bad), detail=_list(bad))


def _no_cc(s: Session, acc: int, ym: str) -> CheckOutcome:
    """비용 행에 코스트센터가 없는가(원가항목이 프로젝트·호기인 행은 프로젝트로 가므로 코스트센터가 없어도 된다)."""
    bad = [f"{sl.slip_no}-{r.serl}" for r, sl, a in cost_rows(s, acc, ym) if r.cc_seq is None and r.pjt_seq is None and r.unit_seq is None]
    return CheckOutcome(len(bad), detail=_list(bad), jump_cond=_slip_cond(acc, ym))


def _unregistered(s: Session, acc: int, ym: str) -> CheckOutcome:
    """비용이 있는데 배부방법이 없는 프로젝트공통·간접 코스트센터(환경설정 9번 기준으로 배부된다)."""
    from .alloc_services import unregistered_centers

    with_cost = {r.cc_seq for r, sl, a in cost_rows(s, acc, ym) if r.cc_seq is not None and r.pjt_seq is None and r.unit_seq is None
                 and int(r.dr_amt or 0) - int(r.cr_amt or 0) != 0}
    names = []
    for step in (1, 2):
        names += [c.cc_name for c in unregistered_centers(s, acc, ym, step) if c.cc_seq in with_cost]
    return CheckOutcome(len(names), detail=_list(names), jump_cond=_month_cond(acc, ym))


PJT_CLASSES = ("프로젝트공통", "프로젝트간접", "프로젝트직접")


def _cc_class(s: Session, acc: int, ym: str) -> CheckOutcome:
    """제조 범위(원가계정범위) 계정 비용이 분류가 프로젝트공통·간접·직접이 아닌 코스트센터에 걸렸는가. 그 금액은 어느 배부 단계에도 들지 않아
    프로젝트 원가에도 재공에도 들지 않고 사라진다(05 회계에서 코스트센터를 바로잡거나 06에서 분류를 바로잡는다). 원가항목이 프로젝트·호기인 행과
    프로젝트 활동센터의 행은 프로젝트로 바로 가므로 보지 않는다 [자체]."""
    from .close_data import cost_centers

    ccs = cost_centers(s, acc)
    bad = sorted({ccs[r.cc_seq].cc_name if r.cc_seq in ccs else str(r.cc_seq)
                  for r, sl, a in cost_rows(s, acc, ym)
                  if r.cc_seq is not None and r.pjt_seq is None and r.unit_seq is None and int(r.dr_amt or 0) - int(r.cr_amt or 0) != 0
                  and not (r.cc_seq in ccs and ccs[r.cc_seq].pjt_seq) and (r.cc_seq not in ccs or ccs[r.cc_seq].cls not in PJT_CLASSES)})
    return CheckOutcome(len(bad), detail=_list(bad), jump_cond=_slip_cond(acc, ym))


def _out_unit(s: Session, acc: int, ym: str) -> CheckOutcome:
    """프로젝트출고 행의 호기가 그 프로젝트의 호기가 아닌가."""
    from ..pj.models import PjMatOut, PjMatOutRow, PjUnit

    q = (select(PjMatOutRow, PjMatOut, PjUnit).join(PjMatOut, PjMatOut.out_seq == PjMatOutRow.out_seq)
         .outerjoin(PjUnit, PjUnit.unit_seq == PjMatOutRow.unit_seq)
         .where(PjMatOut.biz_unit_seq.in_(biz_units_of(s, acc) or [-1]), PjMatOut.out_date >= _first(ym), PjMatOut.out_date <= month_end(ym),
                PjMatOutRow.unit_seq.is_not(None)))
    bad = [f"{o.out_no}-{r.serl}" for r, o, u in s.execute(q) if u is None or u.pjt_seq != r.pjt_seq]
    return CheckOutcome(len(bad), detail=_list(bad))


def _labor_cc(s: Session, acc: int, ym: str) -> CheckOutcome:
    """공수의 코스트센터를 찾지 못한 공수 실적(워크센터·근무부서의 코스트센터가 없다). 배부기준에서 빠진다."""
    rows = [r for r in labor_hours(s, acc, ym, _first(ym), month_end(ym)) if r.from_cc is None]
    return CheckOutcome(len(rows), detail=_list(r.label for r in rows))


register_check(PRE, "PRE_BIZ_CLOSE", "업무마감 5종이 모두 되었는가", "오류", _biz_close, "FrmWACBizClose")
register_check(PRE, "PRE_PJT_CLOSE", "모든 사업단위의 프로젝트마감·공수마감", "오류", _pjt_close, "FrmWPJClose")
register_check(PRE, "PRE_MES_LABOR", "MES 노무실적 반영 오류 대기", "경고", _mes_labor, "FrmWIFLogList")
register_check(PRE, "PRE_UNAPPROVED", "미승인 비용 전표", "오류", _unapproved, "FrmWACSlipList")
register_check(PRE, "PRE_NO_COST_ACCT", "원가계정이 없는 원가 범위 계정", "오류", _no_cost_acct, "FrmWCOCostAcct")
register_check(PRE, "PRE_NO_CC", "코스트센터가 없는 비용 행", "오류", _no_cc, "FrmWACSlipList")
register_check(PRE, "PRE_UNREG_CC", "배부방법이 없는 프로젝트공통·간접 코스트센터", "경고", _unregistered, "FrmWCOPjtAllocMethod")
register_check(PRE, "PRE_CC_CLASS", "제조 범위 비용이 걸린 프로젝트 분류 밖 코스트센터", "오류", _cc_class, "FrmWACSlipList")
register_check(PRE, "PRE_OUT_UNIT", "프로젝트출고 행의 호기 불일치", "오류", _out_unit, "FrmWPJMatOutList")
register_check(PRE, "PRE_LABOR_CC", "코스트센터를 찾지 못한 공수 실적", "경고", _labor_cc, "FrmWPDWorkLaborList")
