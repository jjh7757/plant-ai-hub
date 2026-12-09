"""기준정보 모듈이 다른 모듈에 주는 처리 (ERP 01 9.6절 중 거래처·창고).

| 처리 | 뜻 |
|---|---|
| `register_in_use_check(table, fn)` | 다른 모듈이 "이 행을 내 문서가 쓰는가" 검사를 등록한다. 쓰면 그 행은 지울 수 없다. 예: 04가 `register_in_use_check("da_wh", lambda s, wh_seq: 수불이 있으면 "수불이 있는 창고")` |
| `in_use_reason(s, table, seq)` | 등록된 검사를 돌려 막는 이유(없으면 None) |
| `is_mes_target_cust(s, cust)`, `mes_cust_row`, `mes_wh_row` | IF-MES-01 대상과 본문(9.4절) |

품목 처리(9.6절, 7.6·7.7·7.12절)는 아래 "품목" 구역에 있다.

| 처리 | 뜻 |
|---|---|
| `create_item(s, ...)` | 품목을 만든다. 필수·중복 검사, 평가대상 계산, 변경 기록(모델 훅), IF-MES-01 대기열을 같은 트랜잭션에서 한다 |
| `update_item(s, item_seq, values, ...)` | 품목등록·자재등록 화면의 수정. `create_item`과 같은 검사를 지난다 |
| `set_item_status(s, item_seq, item_status)` | 품목상태만 바꾼다. 현재고가 남은 품목의 `중지`는 거부한다 |
| `convert_to_base(s, item_seq, unit_seq, qty)` | 입력 단위 수량 → 기준단위 수량(7.7절) |
| `register_item_ledger_check(fn)` | 04가 "수불이 생긴 품목"을 알리는 자리. 기준단위·품목자산분류·조달구분 변경을 막는다(5.48절) |
| `register_item_stock_check(fn)` | 04가 `lg_stock`의 현재고를 알리는 자리. 남아 있으면 `중지`를 거부한다(9.6절) |
| `register_item_unit_use_check(fn)` | 문서가 쓴 단위의 환산값을 바꾸지 못하게 하는 자리(5.47절) |
| `register_pjt_no_resolver(fn)` | 02가 프로젝트번호를 알리는 자리(IF-MES-01 품목의 프로젝트번호) |
"""

from __future__ import annotations

import re
from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common.codes import code, code_name, is_code_of
from plant_common.errors import Conflict, Errors, Invalid, NotFound
from plant_common.settings import env_value

from ..hr.models import HrEmp
from ..ifm.interfaces.master import enqueue_master
from .models import DaBizUnit, DaCust, DaCustKind, DaItem, DaItemAsset, DaItemClass, DaItemUnit, DaUnit, DaWh

IN_USE: dict[str, list[Callable[[Session, int], str | None]]] = {}


def register_in_use_check(table: str, fn: Callable[[Session, int], str | None]) -> None:
    IN_USE.setdefault(table, []).append(fn)


def in_use_reason(s: Session, table: str, seq: int) -> str | None:
    for fn in IN_USE.get(table, []):
        r = fn(s, seq)
        if r:
            return r
    return None


def _cust_kinds(s: Session, cust_seq: int) -> set[str]:
    return set(s.scalars(select(DaCustKind.cust_kind).where(DaCustKind.cust_seq == cust_seq)))


def has_cust_kind(s: Session, cust_seq: int, kind_name: str) -> bool:
    return code("1101", kind_name) in _cust_kinds(s, cust_seq)


def is_mes_target_cust(s: Session, c: DaCust) -> bool:
    """9.4절: 외주처 종류, 거래처분류가 사내협력사·검사용역, 외부직원의 소속업체로 쓰인 거래처."""
    if has_cust_kind(s, c.cust_seq, "외주처"):
        return True
    if code_name(c.cust_class) in ("사내협력사", "검사용역"):
        return True
    return s.scalars(select(HrEmp.emp_seq).where(HrEmp.cust_seq == c.cust_seq).limit(1)).first() is not None


def _cv(cd: str | None) -> dict | None:
    return {"code": cd, "name": code_name(cd)} if cd else None


def mes_cust_row(s: Session, c: DaCust) -> dict:
    return {"cust_cd": c.cust_cd, "cust_name": c.cust_name, "biz_reg_no": c.biz_reg_no,
            "trade_status": _cv(c.trade_status), "cust_class": _cv(c.cust_class),
            "cust_kinds": [_cv(k) for k in sorted(_cust_kinds(s, c.cust_seq))],
            "changed_at": c.updated_at.isoformat() if c.updated_at else None}


def is_mes_target_wh(s: Session, w: DaWh) -> bool:
    bu = s.get(DaBizUnit, w.biz_unit_seq) if w.biz_unit_seq else None
    return bool(bu and bu.is_factory)


def mes_wh_row(s: Session, w: DaWh) -> dict:
    bu = s.get(DaBizUnit, w.biz_unit_seq) if w.biz_unit_seq else None
    cust = s.get(DaCust, w.cust_seq) if w.cust_seq else None
    return {"wh_cd": w.wh_cd, "wh_name": w.wh_name, "biz_unit_cd": bu.biz_unit_cd if bu else None,
            "wh_type": _cv(w.wh_type), "cust_cd": cust.cust_cd if cust else None, "use_yn": bool(w.use_yn),
            "changed_at": w.updated_at.isoformat() if w.updated_at else None}


# ============================================================================ 품목 (ERP 01 5.47~5.49, 7.6, 7.7, 7.12, 9.4, 9.6절)

# 자료 속성(ERP 개요 4.6절, 주 세션이 정한 값): 등급은 클수록 높다. 첨부 파일과 화면 틀도 같은 값을 쓴다.
SEC_GRADES = {1: "공개", 2: "사내", 3: "대외비", 4: "통제기술"}
DATA_ORIGINS = {1: "자사", 2: "발주처 제공", 3: "라이선서 제공"}
DEFAULT_SEC_GRADE, DEFAULT_DATA_ORIGIN = 2, 1

PROJECT_ASSET_NAME = "프로젝트제품"  # 3.4절: 호기 재공 품목의 자산분류(시스템 행)
PJT_ITEM_FIELDS_EDITABLE = {"spec", "material", "drawing_no", "drawing_url", "remark"}  # 5.48절: 프로젝트 품목의 수정 범위

ITEM_LEDGER_CHECKS: list[Callable[[Session, int], str | None]] = []
ITEM_STOCK_CHECKS: list[Callable[[Session, int], str | None]] = []
ITEM_UNIT_USE_CHECKS: list[Callable[[Session, int, int], str | None]] = []
PJT_NO_RESOLVERS: list[Callable[[Session, int], str | None]] = []


def register_item_ledger_check(fn: Callable[[Session, int], str | None]) -> None:
    """04: `lambda s, item_seq: "수불이 있는 품목" if 수불이 있으면 else None`."""
    ITEM_LEDGER_CHECKS.append(fn)


def register_item_stock_check(fn: Callable[[Session, int], str | None]) -> None:
    """04: `lambda s, item_seq: "현재고가 남은 품목" if lg_stock 합계가 0이 아니면 else None`."""
    ITEM_STOCK_CHECKS.append(fn)


def register_item_unit_use_check(fn: Callable[[Session, int, int], str | None]) -> None:
    """03·04·05: `lambda s, item_seq, unit_seq: "발주가 쓴 단위" or None`."""
    ITEM_UNIT_USE_CHECKS.append(fn)


def register_pjt_no_resolver(fn: Callable[[Session, int], str | None]) -> None:
    """02: `lambda s, pjt_seq: 프로젝트번호`."""
    PJT_NO_RESOLVERS.append(fn)


def _first_reason(fns, *args) -> str | None:
    for fn in fns:
        r = fn(*args)
        if r:
            return r
    return None


def item_ledger_reason(s: Session, item_seq: int) -> str | None:
    return _first_reason(ITEM_LEDGER_CHECKS, s, item_seq)


def item_stock_reason(s: Session, item_seq: int) -> str | None:
    return _first_reason(ITEM_STOCK_CHECKS, s, item_seq)


def item_unit_use_reason(s: Session, item_seq: int, unit_seq: int) -> str | None:
    return _first_reason(ITEM_UNIT_USE_CHECKS, s, item_seq, unit_seq)


def _norm(x: str | None) -> str:
    return re.sub(r"\s+", "", x or "").lower()


def asset_by_name(s: Session, name: str) -> DaItemAsset | None:
    return s.scalars(select(DaItemAsset).where(DaItemAsset.asset_name == name)).first()


def is_valued_for(s: Session, asset_seq: int | None, proc_type: str | None) -> bool:
    """7.12절: 조달구분이 `사내제작`이거나 품목자산분류가 `프로젝트제품`이면 평가대상이 아니다."""
    if proc_type and proc_type == code("1107", "사내제작"):
        return False
    a = s.get(DaItemAsset, asset_seq) if asset_seq else None
    return not (a is not None and a.asset_name == PROJECT_ASSET_NAME)


def _as_code(major: str, v: Any) -> str | None:
    """코드값 또는 소분류 이름을 코드값으로."""
    if v in (None, ""):
        return None
    v = str(v).strip()
    if len(v) == 7 and v.isdigit():
        return v
    try:
        return code(major, v)
    except LookupError:
        return v  # 없는 이름이면 그대로 두어 코드값 검사에서 422가 된다


def check_item_dup(s: Session, item_no: str, item_name: str | None, spec: str | None, exclude_seq: int | None,
                   errs: Errors, block: str = "head") -> None:
    """7.6절: 품번은 항상 유일. 환경설정 `DA_ITEM_DUP_CHECK`이 `품번+품명+규격`이면 공백을 지우고 대소문자를 무시한
    세 칸의 조합도 유일."""
    q = select(DaItem).where(DaItem.item_no == item_no)
    if exclude_seq:
        q = q.where(DaItem.item_seq != exclude_seq)
    dup = s.scalars(q.limit(1)).first()
    if dup is not None:
        errs.add(block, None, "item_no", f"품번 {item_no}가 이미 있습니다({dup.item_name}).")
        return
    if env_value("DA_ITEM_DUP_CHECK", "품번만", session=s) == "품번+품명+규격":
        key = (_norm(item_no), _norm(item_name), _norm(spec))
        q = select(DaItem).where(func.lower(func.replace(DaItem.item_no, " ", "")) == key[0])
        if exclude_seq:
            q = q.where(DaItem.item_seq != exclude_seq)
        for o in s.scalars(q):
            if (_norm(o.item_name), _norm(o.spec)) == key[1:]:
                errs.add(block, None, "item_no", f"품번·품명·규격이 같은 품목이 있습니다({o.item_no}).")
                return


def _class_chain(s: Session, class_s_seq: int, errs: Errors, block: str) -> tuple[int, int] | None:
    cs = s.get(DaItemClass, class_s_seq) if class_s_seq else None
    if cs is None or cs.class_level != 3:
        errs.add(block, None, "class_s_seq", "품목소분류는 소분류를 골라야 합니다.")
        return None
    cm = s.get(DaItemClass, cs.up_class_seq) if cs.up_class_seq else None
    cl = s.get(DaItemClass, cm.up_class_seq) if cm is not None and cm.up_class_seq else None
    if cm is None or cl is None:
        errs.add(block, None, "class_s_seq", "소분류의 상위 중·대분류가 없습니다.")
        return None
    return cl.class_seq, cm.class_seq


# 값 이름 → (코드 대분류) 코드값 칸
_CODE_FIELDS = {"item_status": "1105", "dom_imp": "1106", "proc_type": "1107", "vat_kind": "1108", "vat_type": "1109",
                "pjt_item_kind": "1114"}
_ITEM_REQUIRED = [("item_name", "품명"), ("item_no", "품번"), ("asset_seq", "품목자산분류"),
                  ("class_s_seq", "품목소분류"), ("base_unit_seq", "기준단위"), ("item_status", "품목상태"),
                  ("dom_imp", "내외자구분"), ("vat_kind", "부가세종류"), ("vat_type", "부가세구분"),
                  ("sec_grade", "등급"), ("data_origin", "출처")]
_ITEM_COLS = ["item_no", "item_name", "spec", "asset_seq", "class_l_seq", "class_m_seq", "class_s_seq", "base_unit_seq",
              "purchase_unit_seq", "sales_unit_seq", "item_status", "dom_imp", "proc_type", "is_stock", "is_lot",
              "in_insp_yn", "is_valued", "vat_kind", "vat_type", "sale_vat_incl", "buy_vat_incl", "material",
              "drawing_no", "drawing_url", "pjt_seq", "pjt_item_kind", "unit_order", "sec_grade", "data_origin", "remark"]


def _validate_and_fill(s: Session, item: DaItem | None, v: dict, errs: Errors) -> None:
    """최종 값 `v`(수정이면 기존 값 위에 요청 값을 얹은 것)를 검사하고 파생 값(분류 사슬·평가대상)을 채운다."""
    B = "head"
    for name, label in _ITEM_REQUIRED:
        if v.get(name) in (None, "") or (isinstance(v.get(name), str) and not v[name].strip()):
            errs.add(B, None, name, f"{label}은(는) 필수 항목입니다.")
    if errs:
        return
    for f, major in _CODE_FIELDS.items():
        if v.get(f) and not is_code_of(v[f], major):
            errs.add(B, None, f, f"{f}의 코드값이 맞지 않습니다.")
    if v.get("sec_grade") not in SEC_GRADES:
        errs.add(B, None, "sec_grade", "등급은 1(공개)~4(통제기술)입니다.")
    if v.get("data_origin") not in DATA_ORIGINS:
        errs.add(B, None, "data_origin", "출처는 1(자사)~3(라이선서 제공)입니다.")
    if s.get(DaItemAsset, v["asset_seq"]) is None:
        errs.add(B, None, "asset_seq", "없는 품목자산분류입니다.")
    for f in ("base_unit_seq", "purchase_unit_seq", "sales_unit_seq"):
        if v.get(f) and s.get(DaUnit, v[f]) is None:
            errs.add(B, None, f, "없는 단위입니다.")
    if errs:
        return
    chain = _class_chain(s, v["class_s_seq"], errs, B)
    if chain:
        v["class_l_seq"], v["class_m_seq"] = chain
    # 프로젝트 종속 품목 규칙(02가 만든다, 6.7절)
    kind = v.get("pjt_item_kind")
    if kind:
        if kind == code("1114", "유형품목"):
            if v.get("pjt_seq"):
                errs.add(B, None, "pjt_seq", "유형품목은 프로젝트를 비웁니다.")
        elif not v.get("pjt_seq"):
            errs.add(B, None, "pjt_seq", "프로젝트 종속 품목은 프로젝트가 필수입니다.")
        if kind == code("1114", "호기품목"):
            if not v.get("unit_order"):
                errs.add(B, None, "unit_order", "호기품목은 호기순번이 필수입니다.")
            else:
                q = select(DaItem).where(DaItem.pjt_seq == v["pjt_seq"], DaItem.pjt_item_kind == kind,
                                         DaItem.unit_order == v["unit_order"])
                if item is not None:
                    q = q.where(DaItem.item_seq != item.item_seq)
                if s.scalars(q.limit(1)).first() is not None:
                    errs.add(B, None, "unit_order", "같은 프로젝트에 같은 호기순번의 호기품목이 있습니다.")
        elif v.get("unit_order"):
            errs.add(B, None, "unit_order", "호기순번은 호기품목만 가집니다.")
    elif v.get("pjt_seq") or v.get("unit_order"):
        errs.add(B, None, "pjt_item_kind", "프로젝트·호기순번이 있으면 프로젝트품목구분이 필수입니다.")
    check_item_dup(s, v["item_no"].strip(), v["item_name"], v.get("spec"), item.item_seq if item else None, errs)
    # 구매·판매 단위는 기준단위이거나 단위관리의 품목별단위에 환산이 있어야 한다(7.7절)
    if item is not None:
        for f in ("purchase_unit_seq", "sales_unit_seq"):
            u = v.get(f)
            if u and u != v["base_unit_seq"] and s.get(DaItemUnit, (item.item_seq, u)) is None:
                errs.add(B, None, f, "기준단위가 아닌 단위는 단위관리의 품목별단위에 환산을 먼저 등록해야 합니다.")
    elif any(v.get(f) and v[f] != v["base_unit_seq"] for f in ("purchase_unit_seq", "sales_unit_seq")):
        errs.add(B, None, "purchase_unit_seq", "새 품목의 구매·판매 단위는 기준단위만 쓸 수 있습니다. 저장한 뒤 품목별단위를 등록하십시오.")
    v["is_valued"] = is_valued_for(s, v["asset_seq"], v.get("proc_type"))  # 7.12절: 저장 때 계산한다


def _defaults(s: Session, v: dict) -> None:
    a = s.get(DaItemAsset, v["asset_seq"]) if v.get("asset_seq") else None
    if v.get("is_stock") is None and a is not None:
        v["is_stock"] = bool(a.is_stock)  # 자산분류의 재고관리여부가 품목의 기본값(6.7절)
    if v.get("in_insp_yn") is None:
        # 5.48절: 수입검사여부 기본값은 자산분류가 자재면 켜짐, 제상품이면 꺼짐
        v["in_insp_yn"] = bool(a is not None and a.item_group == code("1115", "자재"))
    for f in ("is_lot", "sale_vat_incl", "buy_vat_incl"):
        if v.get(f) is None:
            v[f] = False
    v.setdefault("sec_grade", None)
    if v.get("sec_grade") is None:
        v["sec_grade"] = DEFAULT_SEC_GRADE
    if v.get("data_origin") is None:
        v["data_origin"] = DEFAULT_DATA_ORIGIN


def _sync_base_unit_row(s: Session, item: DaItem, old_base: int | None) -> None:
    """5.47절: 기준단위 행은 품목 저장 때 1:1로 자동 생긴다."""
    if old_base is not None and old_base != item.base_unit_seq:
        old = s.get(DaItemUnit, (item.item_seq, old_base))
        if old is not None:
            s.delete(old)
            s.flush()
    row = s.get(DaItemUnit, (item.item_seq, item.base_unit_seq))
    if row is None:
        s.add(DaItemUnit(item_seq=item.item_seq, unit_seq=item.base_unit_seq, conv_num=Decimal(1), conv_den=Decimal(1),
                         use_purchase=False, use_sales=False))
    else:
        row.conv_num, row.conv_den = Decimal(1), Decimal(1)
    s.flush()


def _cv(cd: str | None) -> dict | None:
    return {"code": cd, "name": code_name(cd)} if cd else None


def mes_item_row(s: Session, it: DaItem) -> dict:
    """9.4절 품목 묶음의 항목."""
    asset = s.get(DaItemAsset, it.asset_seq) if it.asset_seq else None
    cs = s.get(DaItemClass, it.class_s_seq) if it.class_s_seq else None
    unit = s.get(DaUnit, it.base_unit_seq) if it.base_unit_seq else None
    pjt_no = None
    if it.pjt_seq:
        for fn in PJT_NO_RESOLVERS:
            pjt_no = fn(s, it.pjt_seq)
            if pjt_no:
                break
    return {"item_no": it.item_no, "item_name": it.item_name, "spec": it.spec,
            "asset_name": asset.asset_name if asset else None,
            "class_s": {"cd": cs.class_cd, "name": cs.class_name} if cs else None,
            "base_unit_cd": unit.unit_cd if unit else None,
            "base_unit_name": unit.unit_name if unit else None, "proc_type": _cv(it.proc_type),
            "is_lot": bool(it.is_lot), "material": it.material, "drawing_no": it.drawing_no,
            "drawing_url": it.drawing_url, "item_status": _cv(it.item_status),
            "pjt_no": pjt_no, "pjt_item_kind": _cv(it.pjt_item_kind), "unit_order": it.unit_order,
            "sec_grade": it.sec_grade, "data_origin": it.data_origin,
            "changed_at": it.updated_at.isoformat() if it.updated_at else None}


def enqueue_item(s: Session, it: DaItem) -> None:
    """품목은 상태·등급과 무관하게 모두 보낸다(9.4절). 등급을 함께 싣는다."""
    s.flush()
    enqueue_master("IF-MES-01", "items", it.item_no, mes_item_row(s, it), src=("da_item", it.item_seq),
                   sec_grade=it.sec_grade)


def _status_change_check(s: Session, item: DaItem, new_status: str) -> None:
    """5.48절·9.6절: 화면에서 바꿀 때와 `set_item_status`가 같은 검사를 한다. 현재고가 남은 품목은 `중지`할 수 없다."""
    if new_status == code("1105", "중지") and item.item_status != new_status:
        r = item_stock_reason(s, item.item_seq)
        if r:
            raise Conflict(f"품목 {item.item_no}는 중지할 수 없습니다: {r}. 남은 재고를 먼저 처리하십시오.")


def create_item(s: Session, *, biz_unit_seq: int | None = None, asset_seq: int, class_s_seq: int, item_name: str,
                item_no: str, spec: str | None = None, proc_type: str, base_unit_seq: int, item_status: str,
                dom_imp: str, vat_kind: str, vat_type: str, is_lot: bool = False, pjt_seq: int | None = None,
                pjt_item_kind: str | None = None, unit_order: int | None = None, purchase_unit_seq: int | None = None,
                sales_unit_seq: int | None = None, is_stock: bool | None = None, in_insp_yn: bool | None = None,
                sale_vat_incl: bool = False, buy_vat_incl: bool = False, material: str | None = None,
                drawing_no: str | None = None, drawing_url: str | None = None, sec_grade: int | None = None,
                data_origin: int | None = None, remark: str | None = None, notify_mes: bool = True) -> int:
    """품목 생성 처리(9.6절). `item_seq`를 돌려준다.

    기본값 키(사업단위, 자산분류, 소분류) 가운데 사업단위는 02의 품목생성기본값을 찾는 키일 뿐 품목 테이블에
    칸이 없다(6.7절). 있으면 존재만 확인한다. `proc_type`은 필수다(평가대상이 이 값으로 정해진다, 7.12절).
    코드값 칸은 코드값이나 소분류 이름을 모두 받는다. 검사에 걸리면 `Invalid`(422)다.
    """
    errs = Errors()
    if biz_unit_seq is not None and s.get(DaBizUnit, biz_unit_seq) is None:
        errs.add("head", None, "biz_unit_seq", "없는 사업단위입니다.")
    v: dict[str, Any] = dict(
        asset_seq=asset_seq, class_s_seq=class_s_seq, item_name=item_name, item_no=(item_no or "").strip(), spec=spec,
        proc_type=_as_code("1107", proc_type), base_unit_seq=base_unit_seq, item_status=_as_code("1105", item_status),
        dom_imp=_as_code("1106", dom_imp), vat_kind=_as_code("1108", vat_kind), vat_type=_as_code("1109", vat_type),
        is_lot=is_lot, pjt_seq=pjt_seq, pjt_item_kind=_as_code("1114", pjt_item_kind), unit_order=unit_order,
        purchase_unit_seq=purchase_unit_seq, sales_unit_seq=sales_unit_seq, is_stock=is_stock, in_insp_yn=in_insp_yn,
        sale_vat_incl=sale_vat_incl, buy_vat_incl=buy_vat_incl, material=material, drawing_no=drawing_no,
        drawing_url=drawing_url, sec_grade=sec_grade, data_origin=data_origin, remark=remark)
    if not v["proc_type"]:
        errs.add("head", None, "proc_type", "조달구분은 필수입니다(평가대상이 이 값으로 정해집니다).")
    _defaults(s, v)
    errs.raise_if_any()
    _validate_and_fill(s, None, v, errs)
    errs.raise_if_any()
    item = DaItem(**{k: v.get(k) for k in _ITEM_COLS})
    s.add(item)
    s.flush()  # 변경 기록(`추가`)은 모델 훅이 같은 트랜잭션에서 남긴다(7.8절)
    _sync_base_unit_row(s, item, None)
    if notify_mes:
        enqueue_item(s, item)
    return item.item_seq


def update_item(s: Session, item_seq: int, values: dict, *, screen_edit: bool = False, notify_mes: bool = True) -> DaItem:
    """품목 수정. 화면(`screen_edit=True`)과 같은 검사를 한다.

    - 프로젝트 종속 품목(프로젝트품목구분이 있는 품목)은 화면에서 규격·설계정보·비고만 고친다(5.48절).
    - 기준단위·품목자산분류·조달구분은 수불이 생긴 뒤 바꿀 수 없다(5.48절).
    - 품목상태를 바꾸면 `set_item_status`와 같은 검사(현재고)를 한다.
    """
    item = s.get(DaItem, item_seq)
    if item is None:
        raise NotFound("품목이 없습니다. 다시 조회하십시오.")
    errs = Errors()
    incoming = {k: val for k, val in values.items() if k in _ITEM_COLS}
    for f, major in _CODE_FIELDS.items():
        if f in incoming:
            incoming[f] = _as_code(major, incoming[f])
    if screen_edit and item.pjt_item_kind:
        for k, val in incoming.items():
            if k not in PJT_ITEM_FIELDS_EDITABLE and getattr(item, k) != val:
                errs.add("head", None, k, "프로젝트와 함께 만들어진 품목은 규격·설계정보만 고칠 수 있습니다.")
        errs.raise_if_any()
    v = {k: getattr(item, k) for k in _ITEM_COLS}
    v.update(incoming)
    v["item_no"] = (v["item_no"] or "").strip()
    if item.item_no != v["item_no"]:
        errs.add("head", None, "item_no", "품번은 만든 뒤 바꿀 수 없습니다(연동 키).")
    _defaults(s, v)
    errs.raise_if_any()
    old_base = item.base_unit_seq
    _validate_and_fill(s, item, v, errs)
    errs.raise_if_any()
    # 수불이 생긴 뒤에는 기준단위·품목자산분류·조달구분을 바꿀 수 없다
    locked = [f for f in ("base_unit_seq", "asset_seq", "proc_type") if getattr(item, f) != v[f]]
    if locked:
        reason = item_ledger_reason(s, item.item_seq)
        if reason:
            raise Conflict(f"품목 {item.item_no}는 {reason}이므로 기준단위·품목자산분류·조달구분을 바꿀 수 없습니다.")
    if v["base_unit_seq"] != old_base:
        others = s.scalars(select(DaItemUnit).where(DaItemUnit.item_seq == item.item_seq,
                                                    DaItemUnit.unit_seq != old_base)).first()
        if others is not None:
            raise Conflict("품목별단위에 환산이 있으면 기준단위를 바꿀 수 없습니다. 단위관리에서 먼저 지우십시오.")
    if v["item_status"] != item.item_status:
        _status_change_check(s, item, v["item_status"])
    for k in _ITEM_COLS:
        setattr(item, k, v[k])
    s.flush()
    _sync_base_unit_row(s, item, old_base)
    if notify_mes:
        enqueue_item(s, item)
    return item


def set_item_status(s: Session, item_seq: int, item_status: str) -> None:
    """품목 상태 변경 처리(9.6절). `item_status`는 품목상태(1105) `사용`/`중지`(이름이나 코드값).

    품목상태만 바꾸고 변경 기록(모델 훅)과 IF-MES-01 대기열을 같은 트랜잭션에서 한다. `중지`는 새 입력의
    코드도움에서 그 품목을 뺄 뿐 원장·진행 중 문서는 그대로 둔다. 수불이 있는 품목도 중지할 수 있으나 현재고가
    남아 있으면 거부한다(`register_item_stock_check`로 04가 알린다).
    """
    item = s.get(DaItem, item_seq)
    if item is None:
        raise NotFound("품목이 없습니다.")
    new = _as_code("1105", item_status)
    if not new or not is_code_of(new, "1105"):
        raise Invalid("품목상태는 사용 또는 중지입니다.")
    if item.item_status == new:
        return
    _status_change_check(s, item, new)
    item.item_status = new
    s.flush()
    enqueue_item(s, item)


# ---------------------------------------------------------------------------- 단위 환산 (7.7절)


def convert_to_base(s: Session, item_seq: int, unit_seq: int, qty: Decimal | int | str) -> Decimal:
    """기준단위 수량 = 입력 수량 × conv_num / conv_den. 기준단위의 소수자리로 반올림한다."""
    item = s.get(DaItem, item_seq)
    if item is None:
        raise NotFound("품목이 없습니다.")
    row = s.get(DaItemUnit, (item_seq, unit_seq))
    if row is None:
        raise Invalid("이 품목에 등록되지 않은 단위입니다.")
    base = s.get(DaUnit, item.base_unit_seq)
    places = int(base.dec_places or 0) if base else 0
    out = Decimal(str(qty)) * Decimal(row.conv_num) / Decimal(row.conv_den)
    return out.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
