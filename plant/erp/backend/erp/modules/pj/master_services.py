"""프로젝트 기준정보 화면(S01~S03·S08·S10~S14)이 같이 쓰는 처리 (ERP 02 3.1·3.2·3.7·3.8·5.1절).

화면 파일은 정의와 입력·출력 변환만 하고, 규칙은 여기에 둔다. 이렇게 하면 seed(`seed/s700_pj_link_master.py`)가 한 방식과 화면 저장이
같은 결과를 내는지 테스트로 맞대어 볼 수 있다(탭 구성·거래명세서매출시점·이니셜).

| 처리 | 쓰는 화면 |
|---|---|
| `save_type`·`delete_type`, `tab_state`, `inv_sales_point_name`, `bill_basis_choices` | S01 프로젝트유형등록 |
| `generate_report_periods`, `week_period_name` | S08 WBS진척보고주기생성 |
| `budget_acct_in_use` | S10 프로젝트예산과목등록 |
| `grant_project_auth`·`revoke_project_auth` | S12 프로젝트권한등록 (S18 확정 때 책임자·PM 자동 부여도 같은 처리를 쓸 수 있다) |
| `set_project_close`, `register_mh_close_hook` | S14 프로젝트마감 |

설계서가 비워 둔 세부로 정한 것은 각 함수 설명에 `[자체]`로 적었다.
"""

from __future__ import annotations

import calendar
from collections.abc import Callable
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, FieldError, Invalid, NotFound
from plant_common.screen import apply, check_updated_at

from ..da.models import DaBizUnit, DaItemAsset
from .models import (
    PjAuth, PjBom, PjBudgetRow, PjBudgetStruct, PjClose, PjCostItem, PjItemDefault, PjMhUnit, PjOrg, PjProject,
    PjProgressReport, PjReportPeriod, PjResource, PjType, PjTypeTab,
)

PROJECT_ASSET = "프로젝트제품"  # 01 문서 3.4절. 프로젝트 품목·유형 품목·호기 품목의 자산분류

# ================================================================ S01 프로젝트유형

TAB_ORDER = ["CONTRACT", "DELIVERY", "BILLING", "UNIT", "ATTACH", "NOTE", "MGMT", "PROGRESS"]
TAB_DESC = {
    "CONTRACT": "프로젝트 계약품목 정보", "DELIVERY": "프로젝트 납품품목정보(매출)", "BILLING": "프로젝트 청구조건 정보",
    "UNIT": "프로젝트 호기 품목", "ATTACH": "첨부파일 관리", "NOTE": "비고", "MGMT": "프로젝트유형별 관리항목 관리(선행작업필요)",
    "PROGRESS": "프로젝트 진행 구분",
}
DELIVERY_SALES = ("납품기준", "예산투입진행률+납품기준")  # 납품품목 탭이 필수인 매출인식기준(3.1절 표)
COST_CC_CLASSES = ("프로젝트직접", "프로젝트간접", "프로젝트공통")  # S01 코스트센터분류의 선택지
LOCKED_WHEN_USED = [("sales_basis_cd", "매출인식기준"), ("bill_basis_cd", "청구기준"), ("cc_class_cd", "코스트센터분류"),
                    ("unit_mgmt_yn", "호기관리 여부")]  # S01 규칙 (호기관리는 [자체])


def bill_basis_choices(sales_name: str | None) -> list[str]:
    """매출인식기준에 따라 고를 수 있는 청구기준(3.1절 표). 자동 지정이면 하나뿐이다."""
    if sales_name == "매출인식대상제외":
        return ["청구대상아님"]
    if sales_name == "예산투입진행률":
        return ["계약기준"]
    return ["매출과연계", "계약기준", "청구대상아님"]


def inv_sales_point_name(sales_name: str | None, bill_name: str | None) -> str | None:
    """거래명세서매출시점(3.1절): 납품기준+계약기준이면 출고매출, 납품기준+매출과연계면 세금계산서매출, 그 밖은 없음.

    [자체] 납품품목 매출이 있는 `예산투입진행률+납품기준`도 같은 표를 쓴다(설계서 문장은 납품기준만 적었다). 진행률 매출만 있는 유형은 거래명세서가 없다.
    """
    if sales_name not in DELIVERY_SALES:
        return None
    return {"계약기준": "출고매출", "매출과연계": "세금계산서매출"}.get(bill_name or "")


def tab_state(sales_name: str | None, bill_name: str | None, unit_mgmt: bool, tab_cd: str) -> tuple[bool, bool, bool]:
    """탭 구성(S01 시트 "탭 구성")의 `(사용, 잠금, 사용자가 고를 수 있음)`.

    매출인식기준·청구기준이 정한 탭은 자동 체크·잠금이고, 그 밖은 사용자 선택이다. 호기 탭은 호기관리 여부를 따라간다.
    `seed/s700_pj_link_master.py`의 `_tab_use`와 같은 결과를 내야 한다(테스트가 맞대어 본다).
    """
    if tab_cd == "CONTRACT":
        on = sales_name != "매출인식대상제외"
        return on, on, not on
    if tab_cd == "DELIVERY":
        on = sales_name in DELIVERY_SALES
        return on, on, not on
    if tab_cd == "BILLING":
        return bill_name == "계약기준", True, False
    if tab_cd == "UNIT":
        return bool(unit_mgmt), False, False
    if tab_cd == "MGMT":
        return False, True, False  # 2차. 1차에서는 해제·잠금
    return True, False, True  # 첨부파일관리·비고·진행구분: 사용자 선택(기본 사용)


def type_in_use(s: Session, type_seq: int) -> bool:
    return s.scalars(select(PjProject.pjt_seq).where(PjProject.type_seq == type_seq).limit(1)).first() is not None


def type_item_number(type_seq: int) -> str:
    """유형 품목의 품번. [자체] 설계서 3.2절은 "유형 코드"라 적었으나 유형에 코드 칸이 없어 유형 키로 `TYPE-0001` 꼴로 만든다."""
    return f"TYPE-{type_seq:04d}"


def _pick_item_default(s: Session, class_s_seq: int, biz_unit_seq: int | None) -> PjItemDefault | None:
    """자산분류 `프로젝트제품` + 그 소분류의 품목생성기본값. 사업단위가 같은 것을 먼저, 없으면 사업단위 순서가 앞선 것. 미사용은 뺀다."""
    asset = s.scalars(select(DaItemAsset).where(DaItemAsset.asset_name == PROJECT_ASSET)).first()
    if asset is None:
        return None
    q = select(PjItemDefault).where(PjItemDefault.asset_seq == asset.asset_seq, PjItemDefault.class_s_seq == class_s_seq,
                                    PjItemDefault.is_unused == False)  # noqa: E712
    rows = list(s.scalars(q.order_by(PjItemDefault.biz_unit_seq)))
    for r in rows:
        if biz_unit_seq and r.biz_unit_seq == biz_unit_seq:
            return r
    return rows[0] if rows else None


def create_type_item(s: Session, t: PjType, biz_unit_seq: int | None = None) -> int:
    """유형 품목을 만든다(3.2절): 01 `create_item`을 부른다. 품명 = 유형명, 조달구분 `사내제작`, 프로젝트품목구분 `유형품목`, 프로젝트 없음."""
    from erp.modules.da.services import create_item

    d = _pick_item_default(s, t.class_s_seq, biz_unit_seq)
    if d is None:
        raise Invalid("품목소분류의 품목생성기본값이 없습니다. 품목생성기본값등록에서 자산분류 프로젝트제품으로 먼저 등록하십시오.",
                      [FieldError("head", None, "class_s_seq", "품목생성기본값(프로젝트제품)에 없는 품목소분류입니다.")])
    return create_item(
        s, biz_unit_seq=d.biz_unit_seq, asset_seq=d.asset_seq, class_s_seq=d.class_s_seq, item_name=t.type_name,
        item_no=type_item_number(t.type_seq), proc_type="사내제작", base_unit_seq=d.stock_unit_seq, item_status=d.item_status_cd,
        dom_imp=d.in_out_cd, vat_kind=d.vat_kind_cd, vat_type=d.vat_type_cd, is_lot=bool(d.lot_yn), pjt_seq=None,
        pjt_item_kind="유형품목", sale_vat_incl=bool(d.sale_vat_incl_yn), buy_vat_incl=bool(d.pur_vat_incl_yn))


def _type_errors(s: Session, t: PjType | None, h: dict, errs: Errors) -> None:
    name = (h.get("type_name") or "").strip()
    if name:
        q = select(PjType.type_seq).where(PjType.type_name == name)
        if t is not None and t.type_seq:
            q = q.where(PjType.type_seq != t.type_seq)
        if s.scalars(q.limit(1)).first() is not None:
            errs.add("head", None, "type_name", f"프로젝트유형 '{name}'이 이미 있습니다. 유형 이름은 중복될 수 없습니다.")
    sales = code_name(h.get("sales_basis_cd"))
    bill = code_name(h.get("bill_basis_cd"))
    choices = bill_basis_choices(sales)
    if len(choices) == 1:
        pass  # 자동 지정: 아래에서 덮어쓴다
    elif not bill:
        errs.add("head", None, "bill_basis_cd", "청구기준을 고르십시오.")
    elif bill not in choices:
        errs.add("head", None, "bill_basis_cd", f"청구기준 '{bill}'은(는) 매출인식기준 '{sales}'에서 고를 수 없습니다.")
    if code_name(h.get("cc_class_cd")) not in COST_CC_CLASSES:
        errs.add("head", None, "cc_class_cd", "코스트센터분류는 프로젝트직접·프로젝트간접·프로젝트공통 중에서 고릅니다.")
    gen = code_name(h.get("item_gen_cd"))
    if gen in ("프로젝트유형별생성", "프로젝트별생성"):
        if not h.get("class_s_seq"):
            errs.add("head", None, "class_s_seq", "품목을 자동 생성하는 유형은 품목소분류가 필수입니다.")
        elif _pick_item_default(s, h["class_s_seq"], None) is None:
            errs.add("head", None, "class_s_seq", "품목생성기본값에 자산분류 프로젝트제품으로 있는 품목소분류만 고를 수 있습니다.")
    if h.get("mh_unit_seq"):
        mu = s.get(PjMhUnit, h["mh_unit_seq"])
        if mu is None or (mu.is_unused and (t is None or t.mh_unit_seq != mu.mh_unit_seq)):
            errs.add("head", None, "mh_unit_seq", "없거나 사용하지 않는 공수단위입니다.")
    if h.get("auto_no_yn") and not (h.get("no_initial") or "").strip():
        errs.add("head", None, "no_initial", "프로젝트번호를 자동으로 부여하려면 이니셜이 필요합니다.")


def save_type(s: Session, head: dict, tab_rows: list[dict], *, biz_unit_seq: int | None, head_fields: list) -> PjType:
    """프로젝트유형 저장(S01). 머리 한 건과 탭 구성 행들.

    규칙(5.1절 S01, 3.1·3.2절):
    - 유형 이름 중복 불가, 청구기준은 매출인식기준이 정한 값(자동 지정이면 덮어씀), 거래명세서매출시점은 계산해 저장한다.
    - 프로젝트가 하나라도 이 유형을 쓰면 매출인식기준·청구기준·코스트센터분류·호기관리 여부를 바꿀 수 없다(409).
    - 품목생성여부가 `프로젝트유형별생성`이고 유형 품목이 아직 없으면 01 `create_item`으로 유형 품목을 하나 만든다.
    - 이니셜은 01의 코드별이니셜(`sy.services.set_code_initial`)에 함께 저장한다(비우면 지운다).
    - 탭 구성: `tab_state`가 정한 값. 사용자가 고를 수 있는 탭만 요청의 `use_yn`을 쓴다.
    """
    from erp.modules.sy.services import set_code_initial

    h = dict(head)
    is_new = not h.get("type_seq")
    t = PjType() if is_new else s.get(PjType, int(h["type_seq"]))
    if t is None:
        raise NotFound("프로젝트유형이 없습니다. 다시 조회하십시오.")
    if not is_new:
        check_updated_at(t, h.get("updated_at"))
    h["type_name"] = (h.get("type_name") or "").strip()
    if "no_initial" in h:
        h["no_initial"] = (h.get("no_initial") or "").strip() or None
    errs = Errors()
    _type_errors(s, None if is_new else t, h, errs)
    errs.raise_if_any()

    sales = code_name(h["sales_basis_cd"])
    bill_choices = bill_basis_choices(sales)
    if len(bill_choices) == 1:
        h["bill_basis_cd"] = code("7002", bill_choices[0], session=s)
    bill = code_name(h["bill_basis_cd"])
    point = inv_sales_point_name(sales, bill)
    h["inv_sales_point_cd"] = code("7006", point, session=s) if point else None

    if not is_new and type_in_use(s, t.type_seq):
        changed = []
        for f, label in LOCKED_WHEN_USED:
            new = h.get(f)
            if f == "unit_mgmt_yn":
                new = bool(new)
            if getattr(t, f) != new and (getattr(t, f) not in (None, False) or new not in (None, False)):
                changed.append(label)
        if changed:
            raise Conflict("이 유형을 쓰는 프로젝트가 있어 " + "·".join(changed) + "은(는) 바꿀 수 없습니다.")

    apply(t, h, head_fields, is_new=is_new, also=("inv_sales_point_cd",))
    t.inv_sales_point_cd = h["inv_sales_point_cd"]
    t.bill_basis_cd = h["bill_basis_cd"]
    if code_name(t.item_gen_cd) in (None, "품목생성안함"):
        t.class_s_seq = None
    if is_new:
        s.add(t)
    s.flush()

    try:
        set_code_initial(s, "프로젝트유형", t.type_seq, t.no_initial)
    except Invalid as e:
        raise Invalid(e.message, [FieldError("head", None, "no_initial", e.message)]) from None

    if code_name(t.item_gen_cd) == "프로젝트유형별생성" and not t.type_item_seq:
        t.type_item_seq = create_type_item(s, t, biz_unit_seq)
        s.flush()
    save_type_tabs(s, t, tab_rows)
    return t


def save_type_tabs(s: Session, t: PjType, rows: list[dict]) -> None:
    """탭 구성 8행을 `tab_state`대로 맞춘다. 사용자가 고를 수 있는 탭만 요청의 `use_yn`을 따른다(없으면 이전 값, 처음이면 기본)."""
    sales, bill = code_name(t.sales_basis_cd), code_name(t.bill_basis_cd)
    sent = {r.get("tab_cd"): r for r in rows if r.get("tab_cd")}
    have = {x.tab_cd: x for x in s.scalars(select(PjTypeTab).where(PjTypeTab.type_seq == t.type_seq))}
    for tab in TAB_ORDER:
        use, locked, selectable = tab_state(sales, bill, t.unit_mgmt_yn, tab)
        row = have.get(tab)
        if selectable:
            if tab in sent and "use_yn" in sent[tab]:
                use = bool(sent[tab]["use_yn"])
            elif row is not None and not row.is_locked:
                use = bool(row.use_yn)
        if row is None:
            s.add(PjTypeTab(type_seq=t.type_seq, tab_cd=tab, tab_desc=TAB_DESC[tab], use_yn=use, is_locked=locked))
        else:
            row.use_yn, row.is_locked, row.tab_desc = use, locked, TAB_DESC[tab]
    s.flush()


def delete_type(s: Session, type_seq: int) -> None:
    """유형 삭제. 프로젝트나 비용항목이 쓰면 막는다. 유형 품목은 지우지 않고 품목상태를 `중지`로 바꾼다(3.2절)."""
    from erp.modules.da.services import set_item_status
    from erp.modules.sy.services import set_code_initial

    t = s.get(PjType, type_seq)
    if t is None:
        raise NotFound("프로젝트유형이 없습니다. 다시 조회하십시오.")
    if type_in_use(s, type_seq):
        raise Conflict(f"프로젝트유형 '{t.type_name}'을(를) 쓰는 프로젝트가 있어 지울 수 없습니다. 미사용으로 바꾸십시오.")
    if s.scalars(select(PjCostItem.cost_item_seq).where(PjCostItem.type_seq == type_seq).limit(1)).first() is not None:
        raise Conflict(f"프로젝트유형 '{t.type_name}'을(를) 쓰는 비용항목이 있어 지울 수 없습니다.")
    for x in s.scalars(select(PjTypeTab).where(PjTypeTab.type_seq == type_seq)):
        s.delete(x)
    set_code_initial(s, "프로젝트유형", type_seq, None)
    item_seq = t.type_item_seq
    s.delete(t)
    s.flush()
    if item_seq:
        set_item_status(s, item_seq, "중지")


# ================================================================ S08 진척보고 주기

def week_period_name(start: date) -> str:
    """주차 차수명 `YYYY-nW`(3.7절). 연도는 그 주 목요일(시작일 + 3일)이 속한 해, n은 그 날의 연중 일수로 센 주 번호다.

    시작일이 월요일이면 ISO 주차와 같다(2026-12-28 → `2026-53W`, 2027-01-04 → `2027-01W`). 월요일이 아니어도 같은 식을 쓴다 [자체].
    """
    pivot = start + timedelta(days=3)
    return f"{pivot.year}-{(pivot.timetuple().tm_yday - 1) // 7 + 1:02d}W"


def _periods_month(y0: int, y1: int):
    for y in range(y0, y1 + 1):
        for m in range(1, 13):
            yield f"{y}-{m:02d}M", date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def _periods_week(y0: int, y1: int, start: date):
    d = start
    while (d + timedelta(days=3)).year <= y1:
        if (d + timedelta(days=3)).year >= y0:
            yield week_period_name(d), d, d + timedelta(days=6)
        d += timedelta(days=7)


def _periods_seq(y0: int, y1: int, start: date, days: int):
    d, n, cur = start, 0, None
    while d.year <= y1:
        if d.year != cur:
            cur, n = d.year, 0
        n += 1
        if d.year >= y0:
            yield f"{d.year}-{n:02d}P", d, d + timedelta(days=days - 1)
        d += timedelta(days=days)


def generate_report_periods(s: Session, biz_unit_seq: int, year_from: int, year_to: int, *, start: date | None = None,
                            week_basis: str = "년 단위", seq_days: int | None = None) -> dict:
    """진척보고 차수 생성(S08, 3.7절). 월차·주차를 만들고 순차기간(일)이 있으면 순차도 만든다.

    - 같은 사업단위·구분에 같은 차수명이 있으면 덮어쓰지 않고 건너뛴다(반환 `skipped`).
    - 주차는 보고주기시작일(없으면 `year_from`의 ISO 첫 주 월요일)부터 7일씩, 순차는 시작일(없으면 `year_from`-01-01)부터 `seq_days`일씩 끊는다.
    - `week_basis`가 `월 단위`면 거절한다 [자체]: 설계서가 이름 형식(`YYYY-nW`만 PMS가 받는다)을 정하지 않았다.
    반환: `{"month": n, "week": n, "seq": n, "skipped": n}` (만든 수).
    """
    if s.get(DaBizUnit, biz_unit_seq) is None:
        raise Invalid("없는 사업단위입니다.", [FieldError("params", None, "biz_unit_seq", "없는 사업단위입니다.")])
    errs = Errors()
    if year_from > year_to:
        errs.add("params", None, "year_to", "생성기간의 끝 연도는 시작 연도보다 빠를 수 없습니다.")
    if year_to - year_from > 5:
        errs.add("params", None, "year_to", "한 번에 만들 수 있는 기간은 6년까지입니다.")
    if week_basis not in ("년 단위", "월 단위"):
        errs.add("params", None, "week_basis", "주차생성기준은 년 단위 또는 월 단위입니다.")
    elif week_basis == "월 단위":
        errs.add("params", None, "week_basis", "월 단위 주차는 만들지 않습니다. 보고차수는 PMS 통지(IF-PMS-05)와 같은 `YYYY-nW`(년 단위)입니다.")
    if seq_days is not None and seq_days < 1:
        errs.add("params", None, "seq_days", "순차기간(일)은 1 이상입니다.")
    errs.raise_if_any()

    week_start = start or date.fromisocalendar(year_from, 1, 1)
    plan = [("월차", _periods_month(year_from, year_to)), ("주차", _periods_week(year_from, year_to, week_start))]
    if seq_days:
        plan.append(("순차", _periods_seq(year_from, year_to, start or date(year_from, 1, 1), seq_days)))
    out = {"month": 0, "week": 0, "seq": 0, "skipped": 0}
    key = {"월차": "month", "주차": "week", "순차": "seq"}
    for kind, gen in plan:
        kind_cd = code("7013", kind, session=s)
        have = {n for (n,) in s.execute(select(PjReportPeriod.period_name).where(
            PjReportPeriod.biz_unit_seq == biz_unit_seq, PjReportPeriod.period_kind_cd == kind_cd))}
        for name, f, t in gen:
            if name in have:
                out["skipped"] += 1
                continue
            s.add(PjReportPeriod(biz_unit_seq=biz_unit_seq, period_kind_cd=kind_cd, period_name=name, from_date=f, to_date=t))
            have.add(name)
            out[key[kind]] += 1
    s.flush()
    return out


def period_in_use(s: Session, period_seq: int) -> bool:
    """진척보고(PMS가 받은 값)가 걸린 차수인가. 지울 수 없다(S08 규칙)."""
    return s.scalars(select(PjProgressReport.report_seq).where(PjProgressReport.period_seq == period_seq).limit(1)).first() is not None


# ================================================================ S10 예산과목

def budget_acct_in_use(s: Session, budget_acct_seq: int) -> str | None:
    """예산관리항목을 쓰는 곳(실행예산·재료자원·수행조직·예산구조)이 있으면 그 이름을, 없으면 None. 쓰인 과목은 지울 수 없고 미사용만 할 수 있다(S10 규칙)."""
    for col, label in ((PjBudgetRow.budget_acct_seq, "실행예산"), (PjBom.budget_acct_seq, "재료자원"), (PjOrg.budget_acct_seq, "수행조직"),
                       (PjBudgetStruct.budget_acct_seq, "예산구조")):
        if s.scalars(select(col).where(col == budget_acct_seq).limit(1)).first() is not None:
            return label
    return None


# ================================================================ S12·S13 프로젝트권한

def resource_emp(s: Session, emp_seq: int) -> PjResource | None:
    """사원에 연결된 인적자원(`pj_resource`). 프로젝트권한은 이 사원만 받을 수 있다(3.8절)."""
    return s.scalars(select(PjResource).where(PjResource.emp_seq == emp_seq).limit(1)).first()


def _user_for_emp(s: Session, emp_seq: int) -> int | None:
    from erp.modules.sy.models import SyUser

    return s.scalars(select(SyUser.user_seq).where(SyUser.emp_seq == emp_seq, SyUser.is_deleted == False)  # noqa: E712
                     .limit(1)).first()


def _auth_log(s: Session, kind: str, pjt: PjProject | None, pjt_seq: int, emp_seq: int, grant_kind: str | None) -> None:
    """01의 권한변경내역조회에 남긴다(S12 규칙). 설정유형은 `코드권한`(코드권한 종류 `프로젝트`와 같은 데이터 권한)이다."""
    from erp.modules.hr.models import HrEmp
    from erp.modules.sy.services import auth_log

    emp = s.get(HrEmp, emp_seq)
    auth_log(s, kind, "코드권한", target_user_seq=_user_for_emp(s, emp_seq),
             detail={"코드권한종류": "프로젝트", "프로젝트": pjt.pjt_no if pjt else pjt_seq, "사원": emp.emp_no if emp else emp_seq,
                     "구분": grant_kind})


def grant_project_auth(s: Session, pjt_seq: int, emp_seq: int, grant_kind: str = "수동") -> PjAuth | None:
    """프로젝트권한을 준다. 이미 있으면 None. 인적자원에 연결된 사원만 받을 수 있다(3.8절). 같은 트랜잭션에서 권한 변경 기록을 남긴다."""
    p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt_seq, PjProject.is_current == True)).first()  # noqa: E712
    if p is None:
        raise NotFound("프로젝트가 없습니다.")
    if resource_emp(s, emp_seq) is None:
        raise Invalid("인적자원에 연결된 사원만 프로젝트권한을 받을 수 있습니다.",
                       [FieldError("auth", None, "emp_seq", "인적자원에 연결되지 않은 사원입니다.")])
    if s.scalars(select(PjAuth.auth_seq).where(PjAuth.pjt_seq == pjt_seq, PjAuth.emp_seq == emp_seq)).first() is not None:
        return None
    ctx = ctxmod.current()
    a = PjAuth(pjt_seq=pjt_seq, emp_seq=emp_seq, grant_kind=grant_kind, granted_by=ctx.user_seq, granted_at=clock.now())
    s.add(a)
    s.flush()
    _auth_log(s, "추가", p, pjt_seq, emp_seq, grant_kind)
    return a


def revoke_project_auth(s: Session, auth: PjAuth) -> None:
    p = s.scalars(select(PjProject).where(PjProject.pjt_seq == auth.pjt_seq, PjProject.is_current == True)).first()  # noqa: E712
    _auth_log(s, "삭제", p, auth.pjt_seq, auth.emp_seq, auth.grant_kind)
    s.delete(auth)
    s.flush()


# ================================================================ S14 프로젝트마감

MH_CLOSE_HOOKS: list[Callable[[Session, int, str, bool], None]] = []


def register_mh_close_hook(fn: Callable[[Session, int, str, bool], None]) -> None:
    """공수마감을 켜거나 끌 때 부를 처리를 등록한다. `fn(s, biz_unit_seq, yyyymm, is_mh_closed)`.

    설계서 9절 IF-PMS-10(실적공수)은 "프로젝트마감(공수마감) 때 그 달 확정"을 보낸다. 그 송신(`interfaces/`)은 다른 묶음이 만들므로
    이 화면은 부르는 자리만 둔다. 같은 함수는 한 번만 건다.
    """
    if fn not in MH_CLOSE_HOOKS:
        MH_CLOSE_HOOKS.append(fn)


def cost_closed(s: Session, biz_unit_seq: int, yyyymm: str) -> bool:
    """06의 프로젝트 제조원가마감이 끝난 달인가(06 `is_cost_closed`). 사업단위에 회계단위가 없으면 원가마감이 있을 수 없어 거짓이다."""
    from erp.modules.co import services as co

    try:
        return bool(co.is_cost_closed(s, yyyymm=yyyymm, biz_unit_seq=biz_unit_seq))
    except Invalid:
        return False


def set_project_close(s: Session, biz_unit_seq: int, yyyymm: str, *, is_closed: bool, is_mh_closed: bool) -> PjClose | None:
    """사업단위 × 연월의 마감·공수마감을 맞춘다(S14). 바뀐 것이 없으면 None.

    - 마감을 풀 때 06의 제조원가마감이 끝난 달이면 막는다(409). 공수마감은 원가마감과 상관없다 [자체].
    - 마감자·마감일시는 마지막 변경이다. `pj_close`는 변경 이력을 남긴다.
    - 공수마감이 바뀌면 등록된 처리(`register_mh_close_hook`)를 부른다.
    """
    row = s.scalars(select(PjClose).where(PjClose.biz_unit_seq == biz_unit_seq, PjClose.close_ym == yyyymm)).first()
    cur_closed, cur_mh = (bool(row.is_closed), bool(row.is_mh_closed)) if row else (False, False)
    if cur_closed == is_closed and cur_mh == is_mh_closed:
        return None
    if cur_closed and not is_closed and cost_closed(s, biz_unit_seq, yyyymm):
        raise Conflict(f"{yyyymm[:4]}-{yyyymm[4:]}은 제조원가마감이 끝난 달이라 프로젝트마감을 풀 수 없습니다. 원가마감을 먼저 취소하십시오.")
    ctx = ctxmod.current()
    if row is None:
        row = PjClose(biz_unit_seq=biz_unit_seq, close_ym=yyyymm)
        s.add(row)
    row.is_closed, row.is_mh_closed = is_closed, is_mh_closed
    row.closed_by, row.closed_at = ctx.user_seq, clock.now()
    s.flush()
    if (cur_closed and not is_closed) or (cur_mh and not is_mh_closed):  # 06 7.11절: 결산 중이면 다시 돌리라고 표시
        from erp.modules.co import services as co
        co.mark_stale(s, yyyymm=yyyymm, biz_unit_seq=biz_unit_seq, reason="프로젝트마감 취소")
    if cur_mh != is_mh_closed:
        for fn in list(MH_CLOSE_HOOKS):
            fn(s, biz_unit_seq, yyyymm, is_mh_closed)
    return row

