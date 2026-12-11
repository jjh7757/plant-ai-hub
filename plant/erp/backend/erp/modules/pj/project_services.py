"""프로젝트입력(S15)·차수조회(S16)·조회(S17)·확정처리(S18)·완료/중단처리(S19)가 같이 쓰는 처리 (ERP 02 3.2·4.2·4.3·7.1~7.3·9절).

| 처리 | 설계서 | 함수 |
|---|---|---|
| 프로젝트 품목·호기 품목 만들기 | 3.2절, S15 규칙 1·2 | `create_project_item`, `make_units` |
| 차수 올리기 | 4.3절 | `copy_rev` |
| 금액 계산 | 7.2절 | `money`, `recalc_contract`·`recalc_bill`·`recalc_deliv`, `recompute_totals` |
| 확정 점검·확정·확정취소 | 7.3절, 4.2절 | `confirm_check`, `confirm_project`, `unconfirm_project` |
| 완료·중단과 취소 | S19, 4.2절, 9절 | `process_done` |
| 삭제 | S15 규칙 7 | `delete_project` |
| PMS 송신 | 9절, 연동 계약 4.2·5.2절 | `build_create_payload`·`build_event_payload`, `pms_create`·`pms_event` |

원천 문서 검사는 다른 모듈의 테이블을 **읽기만** 한다(`Base.metadata`에서 이름으로 찾아 건수만 센다).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from sqlalchemy import and_, func, inspect, or_, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.audit import change_history
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, FieldError, Invalid, NotFound
from plant_common.integration import accounts
from plant_common.integration.client import IfClient, failure_note
from plant_common.integration.iflog import body_for_log, result_value, write_if_log_later
from plant_common.integration.outbox import enqueue
from plant_common.settings import env_value
from plant_common.system import cfg
from plant_common.web.principal import Principal

from ...db import Base
from ..da.models import DaBizUnit, DaCust, DaDept, DaItem, DaUnit
from ..da.services import asset_by_name, create_item, set_item_status
from ..hr.models import HrEmp
from ..ifm.models import IfOutbox
from . import services as pj
from .models import (
    PjAuth, PjBillCond, PjContractItem, PjDelivItem, PjItemDefault, PjMatOutReq, PjMatOutReqRow, PjProject, PjType,
    PjTypeTab, PjUnit,
)

PROJECT_ASSET = "프로젝트제품"  # 프로젝트 품목·호기 품목의 품목자산분류(3.2절)
VAT_PCT = Decimal(10)  # 과세 품목의 부가세율. 설계서가 율을 적지 않아 05의 기본 부가세율(10%)을 따른다
DELIV_BASES = ("납품기준", "예산투입진행률+납품기준")  # 납품품목 탭이 필수인 매출인식기준(3.1절)
PMS_CREATE, PMS_EVENT = "IF-PMS-02", "IF-PMS-03"

# 프로젝트를 원천으로 한 문서가 쓰는 테이블(확정취소 불가, 4.2절). 이름 → 문서 이름. 다른 모듈 테이블은 읽기만 한다.
# 원가 결과(`co_*`), 재고 현황(`lg_stock`), 권한(`pj_auth`), 코스트센터는 문서가 아니라 뺐다.
SOURCE_TABLES = {
    "pj_bom": "재료자원", "pj_budget": "실행예산", "pj_cost_row": "프로젝트비용", "pj_org": "수행조직",
    "pj_res_assign": "인적자원 배정", "pj_res_actual": "인적자원 실적", "pj_wbs": "WBS(PMS에서 받음)",
    "pj_progress_report": "진척보고", "pj_mat_out_req_row": "자재출고요청", "pj_mat_out_row": "자재출고",
    "sl_pjt_invoice_row": "거래명세서", "sl_pjt_tax_bill_row": "세금계산서", "sl_pjt_progress_sales": "진행률 매출",
    "sl_pjt_receipt_alloc": "입금",
    "pu_req_row": "구매요청", "pu_appro_row": "구매품의", "pu_po_row": "발주", "pu_delv_row": "납품", "pu_in_row": "구매입고",
    "pu_settle_row": "구매정산", "os_contract_req_row": "외주계약요청", "os_contract_item": "외주계약", "os_settle_row": "외주정산",
    "os_pay_plan": "외주 지급예정",
    "pd_plan": "생산계획", "pd_workorder": "작업지시", "pd_req_row": "생산의뢰", "pd_prod_in_row": "생산입고",
    "pd_work_result": "작업실적", "pd_work_labor": "작업공수", "lg_stock_ledger": "수불", "lg_etc_inout_row": "기타입출고",
    "lg_move_row": "재고이동", "lg_count_row": "재고실사", "qc_insp_req": "검사의뢰", "qc_proc_insp": "공정검사",
    "qc_final_insp": "최종검사", "qc_ncr": "부적합", "sl_service": "서비스접수", "ac_slip_row": "전표",
}


# ------------------------------------------------------------------ 상태와 권한

def status_of(p: PjProject) -> str | None:
    return code_name(p.status_cd)


def can_see(s: Session, p: PjProject, user: Principal) -> bool:
    """8.3절 프로젝트 데이터 권한. 작성 상태에는 권한 사원 목록이 아직 없어(확정 때 책임자·PM을 넣는다) 작성자·책임자·PM도 본다.
    이 예외는 작성 상태뿐이다. 확정 뒤에는 권한 사원(확정 때 책임자·PM이 자동으로 들어간다)과 슈퍼 권한자만 본다."""
    ok = pj.accessible_pjt_seqs(s, user)
    if ok is None or p.pjt_seq in ok:
        return True
    if status_of(p) != "작성":
        return False
    if user.emp_seq and user.emp_seq in (p.resp_emp_seq, p.pm_emp_seq):
        return True
    return bool(user.user_seq and p.created_by == user.user_seq)


def visible_filter(s: Session, user: Principal):
    """조회 화면의 where 조건. 모두 볼 수 있으면 `None`."""
    ok = pj.accessible_pjt_seqs(s, user)
    if ok is None:
        return None
    conds = [PjProject.pjt_seq.in_(ok or [-1])]
    own = []  # 작성 상태 프로젝트에만 쓰는 예외
    if user.emp_seq:
        own += [PjProject.resp_emp_seq == user.emp_seq, PjProject.pm_emp_seq == user.emp_seq]
    if user.user_seq:
        own.append(PjProject.created_by == user.user_seq)
    if own:
        conds.append(and_(PjProject.status_cd == code("7003", "작성", session=s), or_(*own)))
    return or_(*conds)


def get_current(s: Session, pjt_seq: int, user: Principal | None = None) -> PjProject:
    p = pj.current_project(s, pjt_seq)
    if p is None:
        raise NotFound("프로젝트가 없습니다. 다시 조회하십시오.")
    if user is not None and not can_see(s, p, user):
        from plant_common.errors import Forbidden

        raise Forbidden(f"프로젝트 {p.pjt_no}에 대한 권한이 없습니다.")
    return p


def type_of(s: Session, p: PjProject) -> PjType:
    t = s.get(PjType, p.type_seq)
    if t is None:
        raise NotFound("프로젝트유형이 없습니다.")
    return t


def type_tab_used(s: Session, type_seq: int, tab_cd: str) -> bool:
    """유형의 탭사용여부(S01). 탭 구성 행이 하나도 없는 유형은 모든 탭을 쓴다."""
    rows = {r.tab_cd: r for r in s.scalars(select(PjTypeTab).where(PjTypeTab.type_seq == type_seq))}
    if not rows:
        return True
    r = rows.get(tab_cd)
    return bool(r and r.use_yn)


def sales_basis_of(p: PjProject) -> str | None:
    return code_name(p.sales_basis_cd)


# ------------------------------------------------------------------ 금액 (7.2절)

def base_currency(s: Session) -> str:
    return env_value("SY_BASE_CURRENCY", "KRW", session=s) or "KRW"


def is_base_currency(s: Session, curr: str | None) -> bool:
    return not curr or curr.strip() == base_currency(s)


def vat_pct_of_item(s: Session, item_seq: int | None) -> Decimal:
    it = s.get(DaItem, item_seq) if item_seq else None
    if it is None:
        return VAT_PCT
    return VAT_PCT if code_name(it.vat_type) == "과세" else Decimal(0)


@dataclass
class Money:
    amt: Decimal
    vat: Decimal
    total: Decimal
    krw_price: Decimal
    krw_amt: int
    krw_vat: int
    krw_total: int


def money(qty, price, pct: Decimal, rate, is_base: bool) -> Money:
    """금액 = 수량 × 단가, 부가세 = 금액 × 부가세율(원 미만 절사), 합계, 원화 = 외화 × 환율(원 미만 반올림)."""
    qty, price, rate = Decimal(qty or 0), Decimal(price or 0), Decimal(rate or 1)
    amt = (qty * price).quantize(Decimal(1) if is_base else Decimal("0.0001"), ROUND_HALF_UP)
    vat = (amt * pct / 100).quantize(Decimal(1) if is_base else Decimal("0.01"), ROUND_DOWN)
    if is_base:
        rate = Decimal(1)
    krw_amt = int((amt * rate).quantize(Decimal(1), ROUND_HALF_UP))
    krw_vat = int((vat * rate).quantize(Decimal(1), ROUND_HALF_UP))
    return Money(amt, vat, amt + vat, (price * rate).quantize(Decimal("0.0001"), ROUND_HALF_UP), krw_amt, krw_vat,
                 krw_amt + krw_vat)


def _ctx_money(s: Session, p: PjProject) -> tuple[Decimal, bool]:
    return Decimal(p.exch_rate or 1), is_base_currency(s, p.curr_cd)


def recalc_contract(s: Session, p: PjProject, r: PjContractItem) -> None:
    rate, base = _ctx_money(s, p)
    pct = vat_pct_of_item(s, r.item_seq) if r.line_kind == "품목" else VAT_PCT
    m = money(r.qty, r.price, pct, rate, base)
    r.amt, r.vat_amt, r.total_amt = m.amt, m.vat, m.total
    r.krw_price, r.krw_amt, r.krw_vat_amt, r.krw_total_amt = m.krw_price, m.krw_amt, m.krw_vat, m.krw_total
    it = s.get(DaItem, r.item_seq) if r.item_seq and r.line_kind == "품목" else None
    r.stock_mgmt_yn = bool(it.is_stock) if it else False


def recalc_deliv(s: Session, p: PjProject, r: PjDelivItem) -> None:
    rate, base = _ctx_money(s, p)
    m = money(r.qty, r.price, vat_pct_of_item(s, r.item_seq), rate, base)
    r.amt, r.vat_amt, r.total_amt = m.amt, m.vat, m.total
    r.krw_price, r.krw_amt = m.krw_price, m.krw_amt


def recalc_bill(s: Session, p: PjProject, b: PjBillCond) -> None:
    """청구금액 = 청구조건 행이 가리키는 계약품목의 계약금액 × 청구비율(청구비율이 있을 때). 부가세는 그 품목의 부가세율."""
    rate, base = _ctx_money(s, p)
    c = s.get(PjContractItem, (p.pjt_seq, p.rev, b.contract_serl)) if b.contract_serl else None
    pct = vat_pct_of_item(s, c.item_seq) if c is not None and c.line_kind == "품목" else VAT_PCT
    if b.bill_rate is not None and c is not None:
        b.bill_amt = (Decimal(c.amt or 0) * Decimal(b.bill_rate) / 100).quantize(
            Decimal(1) if base else Decimal("0.0001"), ROUND_HALF_UP)
    amt = Decimal(b.bill_amt or 0)
    vat = (amt * pct / 100).quantize(Decimal(1) if base else Decimal("0.01"), ROUND_DOWN)
    b.bill_amt, b.bill_vat, b.bill_total = amt, vat, amt + vat
    r = Decimal(1) if base else rate
    b.krw_bill_amt = int((amt * r).quantize(Decimal(1), ROUND_HALF_UP))
    b.krw_bill_vat = int((vat * r).quantize(Decimal(1), ROUND_HALF_UP))
    b.krw_bill_total = b.krw_bill_amt + b.krw_bill_vat


def recompute_totals(s: Session, p: PjProject) -> None:
    """프로젝트금액 = 계약품목 계약금액 합, 재고관리금액 = 재고관리 품목의 합, 비재고관리금액 = 나머지(7.2절)."""
    rows = list(s.scalars(select(PjContractItem).where(PjContractItem.pjt_seq == p.pjt_seq, PjContractItem.rev == p.rev)))
    total = sum((Decimal(r.amt or 0) for r in rows), Decimal(0))
    stock = sum((Decimal(r.amt or 0) for r in rows if r.stock_mgmt_yn), Decimal(0))
    p.pjt_amt, p.stock_amt, p.nonstock_amt = total, stock, total - stock


def next_serl_all(s: Session, model: type, pjt_seq: int) -> int:
    """명세 행 번호는 차수를 넘어 이어진다(6.3절)."""
    return int(s.scalar(select(func.max(model.serl)).where(model.pjt_seq == pjt_seq)) or 0) + 1


# ------------------------------------------------------------------ 복사

_AUDIT = {"created_by", "created_at", "updated_by", "updated_at"}


def clone(obj, **over):
    cls = type(obj)
    vals = {c.key: getattr(obj, c.key) for c in inspect(cls).column_attrs if c.key not in _AUDIT}
    vals.update(over)
    return cls(**vals)


def rev_rows(s: Session, model: type, p: PjProject) -> list:
    return list(s.scalars(select(model).where(model.pjt_seq == p.pjt_seq, model.rev == p.rev).order_by(model.serl)))


def copy_rev(s: Session, old: PjProject, reason: str) -> PjProject:
    """차수 올리기(4.3절): 현재 차수의 머리와 세 탭을 새 차수로 복사하고 앞 차수를 이력으로 남긴다."""
    if not reason or not reason.strip():
        raise Invalid("차수생성사유를 적으십시오.", [FieldError("params", None, "rev_reason", "차수생성사유는 필수입니다.")])
    top = max(s.scalars(select(PjProject.rev).where(PjProject.pjt_seq == old.pjt_seq)))
    n = int(top) + 1
    if n > 99:
        raise Conflict("차수는 99까지 올릴 수 있습니다.")
    old.is_current = False
    s.flush()
    new = clone(old, rev=f"{n:02d}", is_current=True, rev_reason=reason.strip()[:200])
    s.add(new)
    s.flush()
    for model in (PjContractItem, PjBillCond, PjDelivItem):
        for r in rev_rows(s, model, old):
            s.add(clone(r, rev=new.rev))
    s.flush()
    return new


# ------------------------------------------------------------------ 품목 만들기 (3.2절)

def item_default_for(s: Session, p: PjProject, t: PjType) -> PjItemDefault:
    asset = asset_by_name(s, PROJECT_ASSET)
    d = None
    if asset is not None and t.class_s_seq:
        d = s.scalars(select(PjItemDefault).where(
            PjItemDefault.biz_unit_seq == p.biz_unit_seq, PjItemDefault.asset_seq == asset.asset_seq,
            PjItemDefault.class_s_seq == t.class_s_seq, PjItemDefault.is_unused == False)).first()  # noqa: E712
    if d is None:
        raise Invalid("프로젝트 품목을 만들 품목생성기본값이 없습니다. 품목생성기본값등록에서 이 사업단위의 "
                      "프로젝트제품·품목소분류를 먼저 등록하십시오.",
                      [FieldError("head", None, "biz_unit_seq", "이 사업단위에는 유형의 품목소분류에 맞는 품목생성기본값이 없습니다.")])
    return d


def _make_item(s: Session, p: PjProject, d: PjItemDefault, *, no: str, name: str, kind: str, unit_order: int | None = None) -> int:
    try:
        return create_item(
            s, biz_unit_seq=p.biz_unit_seq, asset_seq=d.asset_seq, class_s_seq=d.class_s_seq, item_name=name, item_no=no,
            proc_type="사내제작", base_unit_seq=d.stock_unit_seq, item_status=d.item_status_cd or "사용",
            dom_imp=d.in_out_cd or "내자", vat_kind=d.vat_kind_cd or "일반과세율", vat_type=d.vat_type_cd or "과세",
            is_lot=bool(d.lot_yn), pjt_seq=p.pjt_seq, pjt_item_kind=kind, unit_order=unit_order,
            sale_vat_incl=bool(d.sale_vat_incl_yn), buy_vat_incl=bool(d.pur_vat_incl_yn), sec_grade=p.sec_grade,
            data_origin=p.data_origin)
    except Invalid as e:
        raise Invalid(f"품목을 만들지 못했습니다: {e.message}",
                      [FieldError("head", None, "pjt_no", f"품목을 만들지 못했습니다: {e.message}")]) from e


def create_project_item(s: Session, p: PjProject, t: PjType) -> int | None:
    """처음 저장 때 프로젝트 품목(프로젝트품목구분 `프로젝트품목`, 조달구분 `사내제작`)을 만든다(3.2절). 유형별생성이면 유형 품목을 쓴다."""
    gen = code_name(t.item_gen_cd)
    if gen == "프로젝트유형별생성":
        return t.type_item_seq
    if gen != "프로젝트별생성":
        return None
    return _make_item(s, p, item_default_for(s, p, t), no=p.pjt_no, name=p.pjt_name, kind="프로젝트품목")


def make_units(s: Session, p: PjProject, count: int) -> list[PjUnit]:
    """[호기생성] (S15 규칙 2): 모자란 만큼만 호기 품목과 호기를 더하고 계약·납품품목의 프로젝트 품목 행을 호기 행으로 바꾼다."""
    t = type_of(s, p)
    if not t.unit_mgmt_yn:
        raise Conflict("호기관리 유형의 프로젝트만 호기를 만들 수 있습니다.")
    if count < 1 or count > 99:
        raise Invalid("호기수는 1~99입니다.", [FieldError("params", None, "unit_count", "호기수는 1~99입니다.")])
    have = list(s.scalars(select(PjUnit).where(PjUnit.pjt_seq == p.pjt_seq).order_by(PjUnit.unit_order)))
    if count <= len(have):
        raise Conflict(f"이미 호기가 {len(have)}개 있습니다. 호기를 더하려면 호기수를 그보다 크게 정하십시오.")
    d = item_default_for(s, p, t)
    created: list[PjUnit] = []
    for k in range(len(have) + 1, count + 1):
        item_seq = _make_item(s, p, d, no=f"{p.pjt_no}-{k:02d}", name=f"{p.pjt_name} {k}호기", kind="호기품목", unit_order=k)
        u = PjUnit(pjt_seq=p.pjt_seq, unit_order=k, item_seq=item_seq, unit_no=f"{p.pjt_no}-{k:02d}",
                   unit_name=f"{p.pjt_name} {k}호기", is_delivered=False, created_rev=p.rev)
        s.add(u)
        created.append(u)
    s.flush()
    _spread_rows(s, p, PjContractItem, created, have)
    _spread_rows(s, p, PjDelivItem, created, have)
    p.unit_count = count
    s.flush()
    recompute_totals(s, p)
    return created


def _spread_rows(s: Session, p: PjProject, model: type, created: list[PjUnit], have: list[PjUnit]) -> None:
    """프로젝트 품목 행(호기 없음)을 새 호기 행으로 바꾼다. 단가는 호기 수로 나누고 끝자리 차이는 마지막 호기에 붙인다(7.2절).
    프로젝트 품목 행이 없으면 마지막 호기의 행을 본떠 새 호기 행을 더한다."""
    is_contract = model is PjContractItem
    rows = rev_rows(s, model, p)
    base = [r for r in rows if r.unit_seq is None and r.item_seq == p.item_seq and (not is_contract or r.line_kind == "품목")]
    unit_rows = [r for r in rows if r.unit_seq is not None]
    n = len(created)
    plan_of: dict[int, date | None] = {}
    if base:
        for b in base:
            if is_contract and s.scalars(select(PjBillCond).where(
                    PjBillCond.pjt_seq == p.pjt_seq, PjBillCond.rev == p.rev, PjBillCond.contract_serl == b.serl).limit(1)).first():
                raise Conflict("청구조건이 프로젝트 품목 행을 가리키고 있습니다. 호기를 만들기 전에 그 청구조건을 지우십시오.")
            total = Decimal(b.qty if b.qty is not None else 1) * Decimal(b.price or 0)
            share = (total / n).quantize(Decimal(1) if is_base_currency(s, p.curr_cd) else Decimal("0.0001"), ROUND_DOWN)
            for i, u in enumerate(created):
                price = share if i < n - 1 else total - share * (n - 1)
                r = clone(b, serl=next_serl_all(s, model, p.pjt_seq), unit_seq=u.unit_seq, qty=Decimal(1), price=price)
                if not is_contract:
                    r.deliv_qty, r.progress_cd = Decimal(0), code("1019", "미진행", session=s)
                s.add(r)
                s.flush()
                (recalc_contract if is_contract else recalc_deliv)(s, p, r)
                if not is_contract:
                    plan_of[u.unit_seq] = r.deliv_plan_date
            s.delete(b)
        s.flush()
    elif unit_rows:
        tmpl = unit_rows[-1]
        for u in created:
            r = clone(tmpl, serl=next_serl_all(s, model, p.pjt_seq), unit_seq=u.unit_seq)
            if not is_contract:
                r.deliv_qty, r.progress_cd = Decimal(0), code("1019", "미진행", session=s)
            s.add(r)
            s.flush()
            (recalc_contract if is_contract else recalc_deliv)(s, p, r)
            if not is_contract:
                plan_of[u.unit_seq] = r.deliv_plan_date
    for u in created:
        if plan_of.get(u.unit_seq) and not u.deliv_plan_date:
            u.deliv_plan_date = plan_of[u.unit_seq]
    s.flush()


# ------------------------------------------------------------------ 사용 중 검사

def _count(s: Session, table: str, **cols) -> int:
    t = Base.metadata.tables.get(table)
    if t is None or any(c not in t.c for c in cols):
        return 0
    q = select(func.count()).select_from(t)
    for k, v in cols.items():
        q = q.where(t.c[k] == v)
    return int(s.scalar(q) or 0)


def source_doc_reason(s: Session, pjt_seq: int) -> str | None:
    """프로젝트를 원천으로 한 문서가 하나라도 있으면 그 이름(4.2절 확정취소 조건, S15 삭제 조건)."""
    found = [name for table, name in SOURCE_TABLES.items() if _count(s, table, pjt_seq=pjt_seq)]
    return "·".join(found) if found else None


def unit_use_reason(s: Session, unit_seq: int) -> str | None:
    """호기는 출고·공수·거래명세서 같은 문서에 한 번이라도 쓰이면 지울 수 없다(S15 규칙 3)."""
    found = [name for table, name in SOURCE_TABLES.items() if _count(s, table, unit_seq=unit_seq)]
    for model, name in ((PjContractItem, "계약품목"), (PjDelivItem, "납품품목")):
        if s.scalars(select(model.serl).where(model.unit_seq == unit_seq).limit(1)).first() is not None:
            found.append(name)
    return "·".join(found) if found else None


# ------------------------------------------------------------------ 확정 점검 (7.3절)

def confirm_check(s: Session, p: PjProject) -> list[str]:
    """확정을 막는 사유 목록. 비면 확정할 수 있다."""
    why: list[str] = []
    sales = sales_basis_of(p)
    contract = rev_rows(s, PjContractItem, p)
    if sales != "매출인식대상제외" and not contract:
        why.append("계약품목이 없습니다.")
    if code_name(p.bill_basis_cd) == "계약기준":
        bills = rev_rows(s, PjBillCond, p)
        if not bills:
            why.append("청구조건이 없습니다.")
        else:
            by_row: dict[int, Decimal] = {}
            for b in bills:
                by_row[b.contract_serl] = by_row.get(b.contract_serl, Decimal(0)) + Decimal(b.bill_rate or 0)
            bad = [c for c in contract if by_row.get(c.serl, Decimal(0)) != Decimal(100)]
            if bad:
                why.append(f"청구비율 합이 100이 아닌 계약품목이 {len(bad)}건 있습니다.")
    deliv = rev_rows(s, PjDelivItem, p)
    need_deliv = sales in DELIV_BASES
    if need_deliv:
        if not deliv:
            why.append("납품품목이 없습니다.")
        elif any(d.deliv_plan_date is None for d in deliv):
            why.append("납품예정일이 비어 있는 납품품목이 있습니다.")
    t = s.get(PjType, p.type_seq)
    if t is not None and t.unit_mgmt_yn:
        units = list(s.scalars(select(PjUnit).where(PjUnit.pjt_seq == p.pjt_seq)))
        if not units:
            why.append("호기가 없습니다.")
        elif need_deliv:
            have = {d.unit_seq for d in deliv}
            miss = [u.unit_no for u in units if u.unit_seq not in have]
            if miss:
                why.append(f"납품품목이 없는 호기가 있습니다({', '.join(miss)}).")
    if p.plan_from and p.plan_to and p.plan_to < p.plan_from:
        why.append("계획종료일이 계획시작일보다 앞섭니다.")
    return why


def bill_condition_state(s: Session, p: PjProject) -> str:
    """S18 `계약청구조건 작성여부`: 청구기준이 계약기준이 아니면 `해당없음`."""
    if code_name(p.bill_basis_cd) != "계약기준":
        return "해당없음"
    contract = rev_rows(s, PjContractItem, p)
    sums: dict[int, Decimal] = {}
    for b in rev_rows(s, PjBillCond, p):
        sums[b.contract_serl] = sums.get(b.contract_serl, Decimal(0)) + Decimal(b.bill_rate or 0)
    return "작성" if contract and all(sums.get(c.serl, Decimal(0)) == Decimal(100) for c in contract) else "미작성"


def _grant_auto_auth(s: Session, p: PjProject, user: Principal) -> None:
    """확정 때 책임자와 PM을 권한 사원에 자동으로 넣는다(8.3절)."""
    for emp in {p.resp_emp_seq, p.pm_emp_seq} - {None}:
        if s.scalars(select(PjAuth.auth_seq).where(PjAuth.pjt_seq == p.pjt_seq, PjAuth.emp_seq == emp)).first() is None:
            s.add(PjAuth(pjt_seq=p.pjt_seq, emp_seq=emp, grant_kind="자동", granted_by=user.user_seq, granted_at=clock.now()))
    s.flush()


def confirm_project(s: Session, p: PjProject, user: Principal) -> list[str]:
    """확정(S18). 점검에 걸리면 사유 목록을 돌려주고 아무것도 바꾸지 않는다. 확정되면 IF-PMS-02를 쌓는다."""
    if status_of(p) != "작성":
        raise Conflict(f"작성 상태의 프로젝트만 확정할 수 있습니다(지금 {status_of(p)}).")
    why = confirm_check(s, p)
    if why:
        return why
    p.status_cd, p.is_confirmed = code("7003", "확정", session=s), True
    p.confirmed_at, p.confirmed_by = clock.now(), user.user_seq
    s.flush()
    _grant_auto_auth(s, p, user)
    pms_create(s, p)
    return []


def unconfirm_project(s: Session, p: PjProject) -> str | None:
    """확정취소(S18). 프로젝트를 원천으로 한 문서가 있으면 사유를 돌려주고 바꾸지 않는다."""
    if status_of(p) != "확정":
        raise Conflict(f"확정 상태의 프로젝트만 확정취소할 수 있습니다(지금 {status_of(p)}).")
    reason = source_doc_reason(s, p.pjt_seq)
    if reason:
        return f"이 프로젝트를 원천으로 한 문서가 있습니다({reason})."
    p.status_cd, p.is_confirmed = code("7003", "작성", session=s), False
    p.confirmed_at = p.confirmed_by = None
    for a in s.scalars(select(PjAuth).where(PjAuth.pjt_seq == p.pjt_seq, PjAuth.grant_kind == "자동")):
        s.delete(a)
    s.flush()
    return None


# ------------------------------------------------------------------ 삭제 (S15 규칙 7)

def delete_project(s: Session, p: PjProject) -> str:
    """작성 상태이고 원천으로 쓰인 곳이 없을 때만 지운다. 자동 생성한 품목은 지우지 않고 `중지`로 바꾸고, 활동센터는 06에 삭제를 요청한다."""
    from ..co import services as co

    if status_of(p) != "작성":
        raise Conflict("작성 상태의 프로젝트만 지울 수 있습니다.")
    reason = source_doc_reason(s, p.pjt_seq)
    if reason:
        raise Conflict(f"프로젝트를 원천으로 쓴 문서가 있어 지울 수 없습니다({reason}).")
    units = list(s.scalars(select(PjUnit).where(PjUnit.pjt_seq == p.pjt_seq)))
    items = [u.item_seq for u in units if u.item_seq]
    it = s.get(DaItem, p.item_seq) if p.item_seq else None
    if it is not None and it.pjt_seq == p.pjt_seq:  # 유형 품목은 프로젝트의 것이 아니라 두지 않는다
        items.append(it.item_seq)
    co_result = co.delete_cost_center(s, "프로젝트", p.pjt_seq)
    for item_seq in items:
        set_item_status(s, item_seq, "중지")
    for model in (PjContractItem, PjBillCond, PjDelivItem):
        for r in s.scalars(select(model).where(model.pjt_seq == p.pjt_seq)):
            s.delete(r)
    for a in s.scalars(select(PjAuth).where(PjAuth.pjt_seq == p.pjt_seq)):
        s.delete(a)
    for u in units:
        s.delete(u)
    s.flush()
    no = p.pjt_no
    for r in s.scalars(select(PjProject).where(PjProject.pjt_seq == p.pjt_seq)):
        s.delete(r)
    s.flush()
    tail = "" if co_result is None else f" 활동센터는 {co_result}했습니다."
    return f"프로젝트 {no}를 지웠습니다. 자동으로 만든 품목은 중지로 바꿨습니다.{tail}"


# ------------------------------------------------------------------ 상태 이력 (S15 진행구분 탭)

def status_history(s: Session, pjt_seq: int) -> list[dict]:
    """진행구분 탭: 일시, 처리자, 상태, 설명. 변경 기록(`sy_data_change_log`)에서 상태가 바뀐 줄만 뽑는다. 차수 복사(새 줄)는 뺀다."""
    from ..sy.models import SyUser

    out = []
    for h in change_history(["pj_project"], str(pjt_seq), session=s, limit=500):
        ch = h["changes"]
        if "status_cd" not in ch:
            continue
        if h["work_kind"] == "추가" and not h["row_key"].endswith(",00"):
            continue
        u = s.get(SyUser, h["worker_user_seq"]) if h["worker_user_seq"] else None
        e = s.get(HrEmp, u.emp_seq) if u is not None and u.emp_seq else None
        note = ch.get("done_note", [None, None])[1] if "done_note" in ch else None
        out.append({"changed_at": h["created_at"], "worker": (e.emp_name if e else (u.user_id if u else None)),
                    "status_cd": ch["status_cd"][1], "note": note})
    out.sort(key=lambda r: r["changed_at"])
    return out


# ------------------------------------------------------------------ 완료·중단 (S19)

def open_counts(s: Session, p: PjProject) -> dict[str, int]:
    """미결 내역 [자체]: 미출고 출고요청, 미발행 청구조건, 미납품 납품품목 건수."""
    out_open = int(s.scalar(select(func.count()).select_from(PjMatOutReqRow).join(
        PjMatOutReq, PjMatOutReq.req_seq == PjMatOutReqRow.req_seq).where(
        PjMatOutReqRow.pjt_seq == p.pjt_seq, PjMatOutReq.req_kind == "출고요청", PjMatOutReqRow.is_stopped == False,  # noqa: E712
        or_(PjMatOutReqRow.progress_cd.is_(None), PjMatOutReqRow.progress_cd != code("1019", "완료", session=s)))) or 0)
    bills = [b for b in rev_rows(s, PjBillCond, p) if b.progress_cd != code("1018", "완료", session=s)]
    delivs = [d for d in rev_rows(s, PjDelivItem, p) if d.progress_cd != code("1019", "완료", session=s)]
    return {"out_req": out_open, "bill": len(bills), "deliv": len(delivs)}


def open_text(c: dict[str, int]) -> str:
    return f"미출고요청 {c['out_req']}·미발행청구 {c['bill']}·미납품 {c['deliv']}"


class PmsRejected(Exception):
    """PMS가 거부했거나 연결하지 못해 완료처리를 하지 않았다. 문구는 사용자에게 그대로 보인다."""


def process_done(s: Session, p: PjProject, action: str, *, done_date: date, done_by: int | None, note: str | None,
                 user: Principal, force: bool = False) -> str | None:
    """완료처리·중단처리·완료취소·중단취소 (S19). 성공하면 경고 문구(없으면 None), 못 하면 예외(`Conflict`·`PmsRejected`).

    - 확정인 프로젝트만 완료·중단, 완료·중단인 것만 취소(완료취소는 완료, 중단취소는 중단).
    - 처리일(취소는 앞서 처리한 날)이 속한 달이 프로젝트마감이면 막는다.
    - 완료처리는 IF-PMS-03을 바로 불러 응답을 기다린다. PMS가 거부하면 아무것도 바꾸지 않는다. 나머지는 대기열로 보낸다(연동 계약 4.2·5.2절).
    - 완료처리 때 미결 내역이 있으면 `force`가 아닌 한 경고로 멈춘다(4.2절).
    """
    st = status_of(p)
    want = {"완료처리": ("확정", "완료"), "중단처리": ("확정", "중단"), "완료취소": ("완료", "확정"), "중단취소": ("중단", "확정")}
    if action not in want:
        raise Invalid(f"알 수 없는 처리입니다: {action}")
    need, to = want[action]
    if st != need:
        raise Conflict(f"{need} 상태의 프로젝트만 {action}할 수 있습니다(지금 {st}).")
    ref = done_date if action.endswith("처리") else (p.done_date or done_date)
    if ref and pj.is_period_closed(s, p.biz_unit_seq, ref):
        raise Conflict(f"{ref:%Y-%m}은 프로젝트마감된 달이라 {action}할 수 없습니다.")
    counts = open_counts(s, p)
    if action == "완료처리" and any(counts.values()) and not force:
        raise Conflict(f"미결 내역이 남아 있습니다({open_text(counts)}). 계속하려면 '미결 확인'을 켜고 다시 처리하십시오.")
    state_seq = next_state_seq(s, p.pjt_seq)
    warn = None
    if action == "완료처리":
        pending = pending_pms_events(s, p.pjt_seq)
        if pending:
            raise Conflict(f"PMS로 아직 보내지 않은 변경이 {pending}건 있습니다. 연동대기열조회에서 처리한 뒤 완료하십시오.")
        warn = pms_event_sync(s, p, to, state_seq)
    else:
        pms_event(s, p, to, state_seq, action=EVENT_ACTION[action])
    p.status_cd = code("7003", to, session=s)
    p.is_confirmed = True
    if action.endswith("처리"):
        p.done_date, p.done_by, p.done_note = done_date, done_by, (note or None)
    else:
        p.done_date = p.done_by = p.done_note = None
    s.flush()
    return warn


# ------------------------------------------------------------------ PMS 송신 (IF-PMS-02·03)

def _n(v):
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else format(v.normalize(), "f")
    return v


def _emp_no(s: Session, seq: int | None) -> str | None:
    e = s.get(HrEmp, seq) if seq else None
    return e.emp_no if e else None


def _dept_cd(s: Session, seq: int | None) -> str | None:
    d = s.get(DaDept, seq) if seq else None
    return d.dept_cd if d else None


def _cv(cd: str | None) -> dict | None:
    return {"code": cd, "name": code_name(cd)} if cd else None


def deliv_payload(s: Session, p: PjProject) -> list[dict]:
    """납품품목(매출대상외 포함, 표시)과 ERP 납품품목 행 번호. 금액은 보내지 않는다(연동 계약 4.2절)."""
    out = []
    for d in rev_rows(s, PjDelivItem, p):
        it = s.get(DaItem, d.item_seq) if d.item_seq else None
        u = s.get(PjUnit, d.unit_seq) if d.unit_seq else None
        row = {"serl": d.serl, "deliv_plan_date": d.deliv_plan_date, "item_no": it.item_no if it else None,
               "item_name": it.item_name if it else None, "spec": d.spec, "unit_no": u.unit_no if u else None,
               "qty": _n(d.qty), "non_sales_yn": bool(d.non_sales_yn)}
        if d.deliv_kind_cd:
            row["deliv_kind_name"] = code_name(d.deliv_kind_cd)
        qu = s.get(DaUnit, d.qty_unit_seq) if d.qty_unit_seq else None
        if qu is not None:
            row["qty_unit"] = qu.unit_name
        out.append(row)
    return out


def units_payload(s: Session, p: PjProject) -> list[dict]:
    return [{"unit_order": u.unit_order, "unit_no": u.unit_no, "unit_name": u.unit_name, "deliv_plan_date": u.deliv_plan_date}
            for u in s.scalars(select(PjUnit).where(PjUnit.pjt_seq == p.pjt_seq).order_by(PjUnit.unit_order))]


def build_create_payload(s: Session, p: PjProject) -> dict:
    """IF-PMS-02 본문 (연동 계약 4.2절, ERP 02 9절). 계약 금액은 보내지 않는다."""
    t = s.get(PjType, p.type_seq)
    c = s.get(DaCust, p.cust_seq) if p.cust_seq else None
    bu = s.get(DaBizUnit, p.biz_unit_seq) if p.biz_unit_seq else None
    return {
        "pjt_no": p.pjt_no, "rev": p.rev, "pjt_name": p.pjt_name,
        "biz_unit_cd": bu.biz_unit_cd if bu else None,
        "type": {"type_seq": p.type_seq, "type_name": t.type_name if t else None},
        "sales_basis": _cv(p.sales_basis_cd),
        "cust": {"cust_cd": c.cust_cd, "cust_name": c.cust_name} if c else None,
        "dom_exp": _cv(p.dom_exp_cd),
        "plan_from": p.plan_from, "plan_to": p.plan_to, "contract_from": p.contract_from, "contract_to": p.contract_to,
        "resp_dept_cd": _dept_cd(s, p.resp_dept_seq), "resp_emp_no": _emp_no(s, p.resp_emp_seq),
        "pm_emp_no": _emp_no(s, p.pm_emp_seq),
        "deliv_items": deliv_payload(s, p), "units": units_payload(s, p),
        "sec_grade": p.sec_grade, "data_origin": p.data_origin,
        "changed_at": (p.updated_at or clock.now()).isoformat(),
    }


def pms_create(s: Session, p: PjProject) -> None:
    """확정되면 IF-PMS-02를 대기열에 쌓는다(같은 트랜잭션). 확정은 되돌리지 않고 대기열이 다시 보낸다."""
    enqueue(PMS_CREATE, p.pjt_no, build_create_payload(s, p), src=("pj_project", p.pjt_seq), sec_grade=p.sec_grade, session=s)


def next_state_seq(s: Session, pjt_seq: int) -> int:
    """상태 변경 순번: 이 프로젝트로 쌓거나 보낸 IF-PMS-03 건수 + 1. 연동 키는 프로젝트번호 + 차수 + 순번이다."""
    n = s.scalar(select(func.count()).select_from(IfOutbox).where(
        IfOutbox.if_no == PMS_EVENT, IfOutbox.src_table == "pj_project", IfOutbox.src_seq == pjt_seq))
    return int(n or 0) + 1


def pending_pms_events(s: Session, pjt_seq: int) -> int:
    """아직 PMS에 가지 않은(성공·취소가 아닌) IF-PMS-03 건수."""
    done = [code("1010", "성공", session=s), code("1010", "취소", session=s)]
    return int(s.scalar(select(func.count()).select_from(IfOutbox).where(
        IfOutbox.if_no == PMS_EVENT, IfOutbox.src_table == "pj_project", IfOutbox.src_seq == pjt_seq,
        IfOutbox.state.notin_(done))) or 0)


EVENT_ACTION = {"완료처리": "완료", "중단처리": "중단", "완료취소": "완료취소", "중단취소": "중단취소"}


def build_event_payload(s: Session, p: PjProject, state: str, state_seq: int, *, changed: dict | None = None,
                        action: str = "차수변경") -> dict:
    """IF-PMS-03 본문: 프로젝트번호, 차수, 상태(확정·완료·중단), 상태 변경 순번, 바뀐 항목(기간·납품예정일·PM·호기 추가).

    `action`은 받는 쪽이 같은 `state`(확정)인 건을 구별하는 동작 이름이다: 차수변경·완료·완료취소·중단·중단취소.
    """
    body = {"pjt_no": p.pjt_no, "rev": p.rev, "state": {"code": code("7003", state, session=s), "name": state},
            "action": action,
            "state_seq": state_seq, "rev_reason": p.rev_reason, "changed_items": sorted((changed or {}).keys()),
            "sec_grade": p.sec_grade, "data_origin": p.data_origin, "changed_at": clock.now().isoformat()}
    body.update(changed or {})
    return body


def pms_event(s: Session, p: PjProject, state: str, state_seq: int, *, changed: dict | None = None,
              action: str = "차수변경") -> None:
    payload = build_event_payload(s, p, state, state_seq, changed=changed, action=action)
    enqueue(PMS_EVENT, f"{p.pjt_no}:{p.rev}:{state_seq}", payload, src=("pj_project", p.pjt_seq), sec_grade=p.sec_grade, session=s)


def changed_between(s: Session, old: PjProject, new: PjProject, old_units: int, old_deliv: list[dict]) -> dict:
    """차수등록으로 바뀐 항목(9절): 기간, 납품예정일, PM, 호기 추가."""
    ch: dict = {}
    if (old.plan_from, old.plan_to, old.contract_from, old.contract_to) != (new.plan_from, new.plan_to, new.contract_from, new.contract_to):
        ch.update(plan_from=new.plan_from, plan_to=new.plan_to, contract_from=new.contract_from, contract_to=new.contract_to)
    if old.pm_emp_seq != new.pm_emp_seq:
        ch["pm_emp_no"] = _emp_no(s, new.pm_emp_seq)
    cur = deliv_payload(s, new)
    if [(d["serl"], d["deliv_plan_date"]) for d in old_deliv] != [(d["serl"], d["deliv_plan_date"]) for d in cur]:
        ch["deliv_items"] = cur
    units = units_payload(s, new)
    if len(units) != old_units:
        ch["units"] = units
    return ch


def pms_event_sync(s: Session, p: PjProject, state: str, state_seq: int, *, action: str = "완료") -> str | None:
    """IF-PMS-03을 바로 보내고 응답을 기다린다(완료처리). PMS가 거부하면 `PmsRejected`. 성공하면 PMS가 돌려준 경고 문구를 돌려준다."""
    payload = build_event_payload(s, p, state, state_seq, action=action)
    key = f"{p.pjt_no}:{p.rev}:{state_seq}"
    c = cfg()
    acct = accounts.send_account_for(s, "PMS")
    if acct is None or PMS_EVENT not in accounts.allowed_ifs(acct):
        raise PmsRejected("PMS로 보낼 연동 계정(보냄)이 없거나 IF-PMS-03이 허용되지 않아 완료처리를 하지 않았습니다.")
    ab = c.b("if_account")
    client = IfClient(base_url=ab.get(acct, "base_url") or "", account_id=ab.get(acct, "account_id"),
                      sign_key=accounts.sign_key_for_send(acct))
    started = clock.now_ms()
    resp = client.request("POST", f"/if/v1/pms/projects/{_quote(p.pjt_no)}/events", payload=payload)
    ab.set(acct, "last_used_at", clock.now())
    body_text, summarized = body_for_log(PMS_EVENT, key, payload, p.sec_grade)
    reasons, warns = _split_errors(resp.body)
    detail = (resp.error if resp.status is None else failure_note(resp, f"HTTP {resp.status} " + ("; ".join(reasons) or (resp.text or "")[:300])))
    # 보냈다는 기록은 업무가 되돌려져도(PMS 거부로 `PmsRejected`, 여러 프로젝트 중 일부 실패 등) 남아야 한다. 주 세션으로 쓰면 같이 되돌려지고,
    # 지금 따로 연 세션으로 쓰면 앞 프로젝트 처리가 주 세션에 쓴 것이 DB에 나간 채라 SQLite 파일 DB에서 잠긴다.
    # 그래서 모아 두었다가 주 세션의 트랜잭션이 끝난 뒤 따로 쓴다(연동 계약 6절 "기록").
    write_if_log_later(s, direction=accounts.direction_code("보냄"), if_no=PMS_EVENT,
                       peer_system=code(c.major("peer_system"), "PMS"), if_key=key, request_id=resp.request_id,
                       account_id=ab.get(acct, "account_id"), started_at=started, http_status=resp.status,
                       elapsed_ms=resp.elapsed_ms, agent_result=result_value("성공" if resp.ok else "실패"),
                       agent_detail=None if resp.ok else detail, warn_detail="; ".join(warns) or None, body=body_text,
                       body_is_summary=summarized)
    if not resp.ok:
        if resp.status is None or resp.status >= 500:
            raise PmsRejected(f"PMS에 연결하지 못했거나 PMS 오류로 완료처리를 하지 않았습니다({detail}).")
        raise PmsRejected("PMS가 완료처리를 거부했습니다: " + ("; ".join(reasons) or f"HTTP {resp.status}"))
    enqueue(PMS_EVENT, key, payload, src=("pj_project", p.pjt_seq), sec_grade=p.sec_grade, state="성공", session=s)
    return "; ".join(warns) or None


def _quote(v: str) -> str:
    from urllib.parse import quote

    return quote(v, safe="")


def _split_errors(body) -> tuple[list[str], list[str]]:
    """PMS 응답 `errors[]`를 거부 사유와 경고로 가른다(경고는 `level: warn`)."""
    reasons, warns = [], []
    if isinstance(body, dict):
        for e in body.get("errors") or []:
            if isinstance(e, dict):
                text = e.get("message") or e.get("code") or ""
                (warns if e.get("level") == "warn" else reasons).append(f"{text}" + (f" [{e['code']}]" if e.get("code") and e.get("message") else ""))
            else:
                reasons.append(str(e))
    return reasons, warns


# ------------------------------------------------------------------ 목록 조회 (S17·S18·S19)

def filter_projects(s: Session, user: Principal, cond: dict, *, statuses: tuple[str, ...] | None = None) -> list[PjProject]:
    """현재 차수 프로젝트를 조회조건으로 거른다. 조건 이름은 S17·S18·S19가 같이 쓴다. 권한 있는 프로젝트만(8.3절).

    계획기간(`plan_from`~`plan_to`)은 조회 기간과 겹치는 프로젝트, 작성일은 `write_date_from`~`write_date_to`에 든 프로젝트다.
    프로젝트번호는 `%` 와일드카드를 쓸 수 있다.
    """
    q = select(PjProject).where(PjProject.is_current == True).order_by(PjProject.pjt_no)  # noqa: E712
    vis = visible_filter(s, user)
    if vis is not None:
        q = q.where(vis)
    if statuses:
        q = q.where(PjProject.status_cd.in_([code("7003", n, session=s) for n in statuses]))
    for f in ("biz_unit_seq", "type_seq", "sales_basis_cd", "status_cd", "cust_seq", "resp_dept_seq", "resp_emp_seq", "pm_emp_seq",
              "dom_exp_cd", "related_pjt_seq", "sec_grade"):
        if cond.get(f) not in (None, ""):
            q = q.where(getattr(PjProject, f) == (int(cond[f]) if f == "sec_grade" else cond[f]))
    if cond.get("pjt_name"):
        q = q.where(PjProject.pjt_name.contains(cond["pjt_name"].strip()))
    if cond.get("pjt_no"):
        pat = cond["pjt_no"].strip()
        q = q.where(PjProject.pjt_no.like(pat) if "%" in pat else PjProject.pjt_no.like(pat + "%"))
    if cond.get("plan_from"):
        q = q.where(PjProject.plan_to >= cond["plan_from"])
    if cond.get("plan_to"):
        q = q.where(PjProject.plan_from <= cond["plan_to"])
    if cond.get("write_date_from"):
        q = q.where(PjProject.write_date >= cond["write_date_from"])
    if cond.get("write_date_to"):
        q = q.where(PjProject.write_date <= cond["write_date_to"])
    return list(s.scalars(q))
