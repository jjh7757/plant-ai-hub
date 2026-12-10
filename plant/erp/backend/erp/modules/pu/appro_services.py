"""구매품의 처리 도우미 (ERP 03 5.5·5.6절, 7.1·7.3·7.5·7.8·7.9·7.13절).

프로젝트구매품의입력·프로젝트구매품의품목조회·프로젝트구매요청(품목조회)의 Jump와 결재 연동 처리(`approvals/appro.py`)가 같이 쓴다.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, NotFound
from plant_common.settings import env_bool
from plant_common.web.principal import Principal

from ...lookups import fill_help
from ..pj import services as pj
from ..pj.models import PjBudgetAcct, PjProject
from . import doc_common as dc
from .models import PuAppro, PuApproRow, PuPo, PuPoRow, PuReq, PuReqRow
from .req_services import DOC_PJT, fill_item_rows
from .services import lookup_purchase_price

APPR_DOC = "ApprovalReqPMS"  # 프로젝트구매품의의 결재 문서 종류(1차). 일반 구매품의 `ApprovalReq`는 2차
CONFIRM_TARGET = "구매품의"  # 확정권한 대상업무(대분류 1020, `seed/s635_…`)


# ---------------------------------------------------------------- 단가 기본값 (3.1·7.5절)


def price_defaults(s: Session, item_seq: int, base_date: date, cust_seq: int | None, unit_code: int | None) -> dict:
    """구매단가 조회 처리로 구매거래처·통화·단가·부가세포함여부를 채울 값을 만든다(7.5절).

    거래처를 주면 그 거래처의 단가, 아니면 기본거래처의 단가. 맞는 단가가 없으면 거래처만(있으면) 돌려주고 비워 둔다.
    단가의 구매단위가 행의 단위와 다르면 단위 환산을 하지 않으므로 거래처·통화만 채우고 단가는 사람이 넣는다.
    """
    p = lookup_purchase_price(s, item_seq, base_date, cust_seq)
    out: dict = {}
    if cust_seq:
        out["cust_seq"] = cust_seq
    if p is None:
        return out
    out.update({"cust_seq": p.cust_seq, "cur_code": p.cur_code, "is_vat_incl": p.is_vat_incl})
    if unit_code is None or p.pu_unit == unit_code:
        out.update({"price": p.price, "pu_unit": p.pu_unit})
    return out


# ---------------------------------------------------------------- 요청 → 품의 Jump (5.4절)


def request_open_qty(r: PuReqRow) -> Decimal:
    """미품의수량 = 요청수량 − 품의진행수량."""
    return max(Decimal(r.req_qty or 0) - Decimal(r.appro_qty or 0), Decimal(0))


def check_request_row(s: Session, req: PuReq, r: PuReqRow, *, strict: bool = True) -> None:
    """품의로 넘길 수 있는 요청 행인가(5.4절 "확정된 요청의 작성 행"). 아니면 `Conflict`."""
    label = f"{req.req_no}-{r.serl}"
    if req.doc_kind != DOC_PJT:
        raise Conflict(f"{label}: 일반 구매요청은 프로젝트구매품의로 넘길 수 없습니다.")
    if not req.is_confirmed:
        raise Conflict(f"{label}: 확정된 구매요청의 행만 품의로 넘길 수 있습니다.")
    if r.is_stopped:
        raise Conflict(f"{label}: 중단된 행은 품의로 넘길 수 없습니다.")
    if strict and request_open_qty(r) <= 0:
        raise Conflict(f"{label}: 품의할 잔량이 없습니다(이미 품의가 끝난 행입니다).")


def init_from_requests(s: Session, user: Principal, keys: list[tuple[int, int]]) -> dict:
    """구매요청 행들을 품의 입력 화면의 `init`으로 바꾼다(5.4절 Jump, 5.5절 규칙 1·2·3).

    품의수량 = 미품의수량, 프로젝트·호기·WBS·예산과목은 요청 행에서 승계, 거래처·통화·단가는 구매단가에서 기본값(7.5절),
    예산과목이 비면 `PU_BUDGET_ACCT_PU`. 한 품의에는 같은 사업단위의 요청만 담는다. 진행 중 건의 다음 단계라 완료·중단 프로젝트도 허용한다(1.6절).
    """
    if not keys:
        raise Conflict("품의로 넘길 요청 행을 고르십시오.")
    today = clock.today()
    rows: list[dict] = []
    biz: set[int | None] = set()
    default_acct = dc.default_budget_acct(s)
    mode = dc.krw_mode(s)
    for req_seq, serl in dict.fromkeys(keys):  # 같은 행 키를 두 번 보내도 한 행으로 센다
        r = s.get(PuReqRow, (req_seq, serl))
        req = s.get(PuReq, req_seq)
        if r is None or req is None:
            raise NotFound("구매요청 행이 없습니다. 다시 조회하십시오.")
        check_request_row(s, req, r)
        if r.pjt_seq:
            pj.validate_project_ref(s, r.pjt_seq, unit_seq=r.unit_seq, user=user, new_input=False)
        biz.add(req.biz_unit_seq)
        row = {"_state": "A", "pjt_seq": r.pjt_seq, "unit_seq": r.unit_seq, "wbs_key": r.wbs_key, "item_seq": r.item_seq,
               "pu_unit": r.unit_code, "in_out_kind": r.in_out_kind, "cust_seq": r.cust_seq, "maker": r.maker,
               "due_req_date": r.due_req_date, "appro_qty": request_open_qty(r), "cur_code": "KRW", "ex_rate": Decimal(1),
               "price": Decimal(0), "is_vat_incl": False, "vat_rate": Decimal(10), "wh_seq": r.wh_seq,
               "budget_acct_seq": r.budget_acct_seq or default_acct, "from_kind": "PUREQ", "from_seq": req_seq,
               "from_serl": serl, "req_no": req.req_no}
        row.update(price_defaults(s, r.item_seq, today, r.cust_seq, r.unit_code))
        row.update(dc.calc_row(qty=row["appro_qty"], price=row["price"], ex_rate=row["ex_rate"], vat_rate=row["vat_rate"],
                               is_vat_incl=bool(row["is_vat_incl"]), mode=mode))
        rows.append(row)
    if len(biz) > 1:
        raise Conflict("사업단위가 다른 구매요청은 한 품의에 담을 수 없습니다.")
    head = {"biz_unit_seq": biz.pop() or user.biz_unit_seq, "appro_date": today, "dept_seq": user.dept_seq,
            "emp_seq": user.emp_seq, **dc.head_sums(rows)}
    fill_help(s, [head], "dept_seq", "dept")
    fill_help(s, [head], "emp_seq", "emp")
    return {"head": head, "sheets": {"items": fill_item_rows(s, rows, unit_field="pu_unit")}}


# ---------------------------------------------------------------- 예산 통제 (7.8절, 옵션)


def budget_control_on(s: Session) -> bool:
    return env_bool("PU_BUDGET_CTRL", False, session=s)


def used_budget_amount(s: Session, pjt_seq: int, acct_seq: int, *, exclude_appro: int | None) -> int:
    """같은 프로젝트·예산과목의 사용액(7.8절 4): (다른 품의 행의 원화금액 − 중단된 행의 미발주 잔량 금액) + 다른 외주계약
    현재 차수 조달자원의 원화금액. 반려되지 않은 모든 품의를 넣는다(상신전 포함)."""
    from ..os.models import OsContract, OsContractItem

    rejected = code("1008", "반려", session=s)
    q = (select(PuApproRow, PuAppro).join(PuAppro, PuAppro.appro_seq == PuApproRow.appro_seq)
         .where(PuApproRow.pjt_seq == pjt_seq, PuApproRow.budget_acct_seq == acct_seq))
    if exclude_appro is not None:
        q = q.where(PuAppro.appro_seq != exclude_appro)
    used = Decimal(0)
    for row, head in s.execute(q):
        if head.appr_status == rejected:
            continue
        amt = Decimal(row.krw_amt or 0)
        if row.is_stopped and (row.appro_qty or 0) > 0:
            left = max(Decimal(row.appro_qty) - Decimal(row.po_qty or 0), Decimal(0))
            amt -= amt * left / Decimal(row.appro_qty)
        used += amt
    os_q = (select(OsContractItem).join(OsContract, OsContract.ctr_seq == OsContractItem.ctr_seq)
            .where(OsContract.is_current == True, OsContractItem.pjt_seq == pjt_seq,  # noqa: E712
                   OsContractItem.budget_acct_seq == acct_seq))
    used += sum((Decimal(i.krw_amt or 0) for i in s.scalars(os_q)), Decimal(0))
    return int(used)


def check_budget(s: Session, appro_seq: int) -> None:
    """품의 저장과 확정 때의 예산 통제(7.8절 1~5). `PU_BUDGET_CTRL`이 꺼져 있으면 아무것도 하지 않는다.

    이 품의의 프로젝트 행을 프로젝트 × 예산과목으로 묶어, 사용액 + 이번 금액이 02의 확정 실행예산 한도를 넘으면 `Conflict`
    ("예산과목 ○○ 잔액 □□원 초과"). 실행예산이 확정되지 않은 프로젝트의 행이 있으면 저장하지 않는다.
    """
    if not budget_control_on(s):
        return
    s.flush()
    sums: dict[tuple[int, int | None], int] = defaultdict(int)
    for r in s.scalars(select(PuApproRow).where(PuApproRow.appro_seq == appro_seq).order_by(PuApproRow.serl)):
        if r.pjt_seq:
            sums[(r.pjt_seq, r.budget_acct_seq)] += int(r.krw_amt or 0)
    for (pjt_seq, acct_seq), amount in sums.items():
        p = pj.current_project(s, pjt_seq)
        pno = p.pjt_no if p else str(pjt_seq)
        budget = pj.confirmed_budget_amounts(s, pjt_seq)
        if budget is None:
            raise Conflict(f"프로젝트 {pno}의 실행예산이 확정되지 않아 품의할 수 없습니다.")
        if acct_seq is None:
            raise Conflict(f"프로젝트 {pno}의 품의 행에 예산과목이 없습니다. 예산과목을 넣으십시오.")
        a = s.get(PjBudgetAcct, acct_seq)
        name = a.acct_name if a else str(acct_seq)
        limit = int(budget["rows"].get(acct_seq, 0))
        used = used_budget_amount(s, pjt_seq, acct_seq, exclude_appro=appro_seq)
        if used + amount > limit:
            raise Conflict(f"예산과목 {name} 잔액 {limit - used:,}원 초과(프로젝트 {pno}, 이번 금액 {amount:,}원)")


# ---------------------------------------------------------------- 확정취소 (7.9절)


def po_rows_of_appro(s: Session, appro_seq: int) -> list[PuPoRow]:
    """이 품의의 행을 원천(`from_kind = 'PUAPPRO'`)으로 가진 발주 행."""
    return list(s.scalars(select(PuPoRow).where(PuPoRow.from_kind == "PUAPPRO", PuPoRow.from_seq == appro_seq)))


def cancel_appro_confirm(s: Session, appro_seq: int, user_seq: int | None) -> None:
    """구매품의 확정취소(7.9절 끝). 확정권한(확정취소) 검사는 부른 쪽이 한다.

    발주로 넘어간 행이 있으면 `Conflict`. 확정취소하면 `is_confirmed`와 확정일·확정자를 비우고(행이 발주 대상에서 빠진다)
    결재상태를 `상신전`으로 돌린다. 결재 연동 건의 상신 회차·IF-GW-04 회신은 01의 결재 연동 처리(`appr.cancel_confirmed`)가 한다.
    """
    from plant_common.audit import log_change

    a = s.get(PuAppro, appro_seq)
    if a is None:
        raise NotFound("구매품의가 없습니다.")
    if not a.is_confirmed:
        raise Conflict("확정되지 않은 구매품의입니다.")
    po = po_rows_of_appro(s, appro_seq)
    if po:
        nos = sorted({p.po_no for p in (s.get(PuPo, r.po_seq) for r in po) if p})
        raise Conflict(f"발주로 넘어간 행이 있어 확정취소할 수 없습니다(발주 {', '.join(nos[:3])}). 발주를 먼저 지우십시오.")
    a.is_confirmed = False
    a.confirmed_at = None
    a.confirmed_by = None
    a.confirm_fail_msg = None
    a.appr_status = code("1008", "상신전", session=s)
    log_change("pu_appro", appro_seq, "확정취소", {"is_confirmed": [True, False]}, session=s)


# ---------------------------------------------------------------- 자료 속성 (7.13절)


def doc_attributes(s: Session, rows: list[PuApproRow]) -> tuple[int | None, int | None]:
    """문서의 등급·출처 = 행 중 가장 높은 값, 행의 값 = 행의 프로젝트와 품목 중 높은 쪽(7.13절). 저장하지 않고 그때그때 계산한다."""
    from ..da.models import DaItem

    grade: int | None = None
    origin: int | None = None
    for r in rows:
        vals = []
        if r.pjt_seq and (p := pj.current_project(s, r.pjt_seq)):
            vals.append((p.sec_grade, p.data_origin))
        it = s.get(DaItem, r.item_seq)
        if it:
            vals.append((it.sec_grade, it.data_origin))
        for g, o in vals:
            grade = g if grade is None or (g is not None and g > grade) else grade
            origin = o if origin is None or (o is not None and o > origin) else origin
    return grade, origin


def project_of(s: Session, pjt_seq: int | None) -> PjProject | None:
    return pj.current_project(s, pjt_seq) if pjt_seq else None




# ---------------------------------------------------------------- 현재고 (5.5절 [현재고조회])


def stock_qty(s: Session, biz_unit_seq: int | None, item_seq: int, wh_seq: int | None, pjt_seq: int | None) -> Decimal:
    """품의 행의 현재고. 04 `lg_stock`(현재고)을 읽는다: 그 사업단위·품목의 재고 가운데 행의 창고(있으면)와 프로젝트(없으면 공용)의 수량 합.
    프로젝트 행은 그 프로젝트의 재고만 센다(프로젝트 재고와 공용 재고는 따로다, 04)."""
    from sqlalchemy import func

    from ..lg.models import LgStock

    q = select(func.coalesce(func.sum(LgStock.qty), 0)).where(LgStock.item_seq == item_seq, LgStock.pjt_seq == (pjt_seq or 0))
    if biz_unit_seq:
        q = q.where(LgStock.biz_unit_seq == biz_unit_seq)
    if wh_seq:
        q = q.where(LgStock.wh_seq == wh_seq)
    return Decimal(s.scalar(q) or 0)
