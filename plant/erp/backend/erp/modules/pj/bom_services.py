"""프로젝트 재료자원(S33)·재료자원조회(멀티)(S34)가 같이 쓰는 처리 (ERP 02 5.6절, 3.2·4.4·7.7절).

| 처리 | 설계서 | 함수 |
|---|---|---|
| 조달구분(7010) 플래그·01 조달구분 옮기기 | 3.2절 표 | `proc_flags`, `item_proc_type` |
| 총소요량·금액 | 7.7절 | `calc_total`, `calc_amt`, `recalc_below` |
| BOM레벨 | S33 안내문 | `parse_level`, `level_key`, `parent_level` |
| 비표준품 품목 생성 + 사내제작 공정흐름유형 붙이기 | S33 규칙 2 | `create_row_item` |
| 단가 기본값 | S33 규칙 4 | `default_price` |
| 변경 표시(진행수량이 있는 행을 고칠 때) | S33 규칙 5 | `mark_changed` |
| 다른 문서가 쓰는 행인가 | S33 규칙 5 | `is_referenced` |
| 관련프로젝트에서 가져오기 | S33 규칙 8 | `copy_rows` |
| 조회(멀티)의 Jump 두 갈래와 호기 나누기 | S34 규칙 | `jump_pu`, `jump_pd`, `split_by_unit` |

화면은 이 파일을 거쳐서만 `pj_bom`을 고친다. 진행수량은 이 파일이 세지 않는다(`pj.services.refresh_bom_progress`가 03·04가 등록한 원천을 합친다).
"""

from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, FieldError, Invalid, NotFound
from plant_common.web.principal import Principal

from ...db import Base
from ...lookups import fill_help
from ..da.models import DaItem
from ..da.services import create_item
from ..sy.models import SyMinorCode
from . import services as pj
from .models import PjBom, PjItemDefault, PjProject, PjUnit

FROM_BOM = "PJBOM"
LEVEL_RE = re.compile(r"^[1-9]\d*(\.[1-9]\d*)*$")
Q5 = Decimal("0.00001")

# 7010 추가 열(`s600_pj_codes.PROC_ATTRS`) 순서: 구매여부, 외주여부, phantom Item, 생산의뢰여부
_FLAG_ATTR = {"purchase": "attr1", "outsource": "attr2", "phantom": "attr3", "make": "attr4"}
_TRUE = {"1", "true", "True", "Y", "y"}


# ---------------------------------------------------------------- 조달구분

def proc_flags(s: Session, proc_cd: str | None) -> dict[str, bool]:
    """조달구분(7010) 코드의 플래그. 키 `purchase`(구매여부)·`outsource`(외주여부)·`phantom`(phantom Item)·`make`(생산의뢰여부)."""
    m = s.get(SyMinorCode, proc_cd) if proc_cd else None
    return {k: bool(m is not None and (getattr(m, a) or "").strip() in _TRUE) for k, a in _FLAG_ATTR.items()}


def item_proc_type(s: Session, proc_cd: str | None) -> str:
    """7010 플래그를 01 `1107`(구매 / 외주제작 / 사내제작)으로 옮긴다(3.2절 표). phantom·생산의뢰는 `사내제작`이다."""
    f = proc_flags(s, proc_cd)
    return "구매" if f["purchase"] else "외주제작" if f["outsource"] else "사내제작"


# ---------------------------------------------------------------- BOM레벨

def parse_level(level: str | None) -> tuple[int, ...]:
    text = (level or "").strip()
    if not LEVEL_RE.match(text):
        raise ValueError(text)
    return tuple(int(x) for x in text.split("."))


def level_key(level: str | None) -> tuple[int, ...]:
    try:
        return parse_level(level)
    except ValueError:
        return (10**9,)


def parent_level(level: str) -> str | None:
    return level.rsplit(".", 1)[0] if "." in level else None


# ---------------------------------------------------------------- 수량·금액 (7.7절)

def _d(v) -> Decimal:
    return Decimal(str(v)) if v not in (None, "") else Decimal(0)


def calc_total(base, make, spare) -> Decimal:
    """총소요량 = 기본소요량 × 제작대수 + 여유수량."""
    return (_d(base) * _d(make) + _d(spare)).quantize(Q5, rounding=ROUND_HALF_UP)


def calc_amt(total, price) -> int | None:
    """금액 = 총소요량 × 단가(원화 정수). 단가가 없으면 비운다."""
    if price in (None, ""):
        return None
    return int((_d(total) * _d(price)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def bom_rows(s: Session, pjt_seq: int) -> list[PjBom]:
    return sorted(s.scalars(select(PjBom).where(PjBom.pjt_seq == pjt_seq)), key=lambda b: level_key(b.bom_level))


def recalc_below(rows: list[PjBom], start_level: str) -> list[PjBom]:
    """[소요량재계산] (7.7절): `start_level` 행 아래로 차례로 내려가며 하위 행의 제작대수를 바로 위 행의 기본소요량 × 제작대수로
    다시 넣고 총소요량·금액을 다시 계산한다. `start_level` 행 자신은 그대로다. 바뀐 행을 돌려준다."""
    by_level = {b.bom_level: b for b in rows}
    changed: list[PjBom] = []
    for b in sorted(rows, key=lambda x: level_key(x.bom_level)):
        if not b.bom_level.startswith(start_level + "."):
            continue
        up = by_level.get(parent_level(b.bom_level) or "")
        if up is None:
            continue
        make = (_d(up.base_qty) * _d(up.make_cnt)).quantize(Q5, rounding=ROUND_HALF_UP)
        total = calc_total(b.base_qty, make, b.spare_qty)
        amt = calc_amt(total, b.unit_price)
        if (_d(b.make_cnt), _d(b.total_qty), b.amt) != (make, total, amt):
            b.make_cnt, b.total_qty, b.amt = make, total, amt
            changed.append(b)
    return changed


def default_make_cnt(p: PjProject, level: str, by_level: dict[str, PjBom]) -> Decimal:
    """제작대수 기본값: 1레벨은 호기수(S33 규칙 3), 그 아래는 바로 위 행의 기본소요량 × 제작대수(없으면 1)."""
    up = by_level.get(parent_level(level) or "")
    if up is None:
        return Decimal(p.unit_count or 1)
    return (_d(up.base_qty) * _d(up.make_cnt)).quantize(Q5, rounding=ROUND_HALF_UP) or Decimal(1)


# ---------------------------------------------------------------- 단가 기본값 (S33 규칙 4)

def default_price(s: Session, item_seq: int | None, pur_unit_seq: int | None, base_date: date | None = None) -> Decimal | None:
    """03 구매단가등록의 단가. 원화 단가이고 구매단위가 같을 때만 쓴다(통화·단위가 다르면 사람이 넣는다)."""
    if not item_seq:
        return None
    from ..pu.services import lookup_purchase_price

    pr = lookup_purchase_price(s, item_seq, base_date or clock.today())
    if pr is None or (pr.cur_code or "KRW") != "KRW":
        return None
    if pr.pu_unit and pur_unit_seq and pr.pu_unit != pur_unit_seq:
        return None
    return Decimal(pr.price)


# ---------------------------------------------------------------- 비표준품 품목 생성 (S33 규칙 2, 3.2절)

def item_default_of(s: Session, biz_unit_seq: int | None, asset_seq: int | None, class_s_seq: int | None) -> PjItemDefault | None:
    if not (asset_seq and class_s_seq):
        return None
    return s.scalars(select(PjItemDefault).where(
        PjItemDefault.biz_unit_seq == biz_unit_seq, PjItemDefault.asset_seq == asset_seq,
        PjItemDefault.class_s_seq == class_s_seq, PjItemDefault.is_unused == False)).first()  # noqa: E712


def create_row_item(s: Session, p: PjProject, *, proc_cd: str | None, asset_seq: int, class_s_seq: int, item_no: str,
                    item_name: str, spec: str | None, d: PjItemDefault) -> int:
    """비표준품 품목을 01 `create_item`으로 만든다(프로젝트품목구분 `재료자원품목`, 조달구분은 7010 → 1107). 사내제작이고 기본값에
    `routing_seq`가 있으면 같은 트랜잭션에서 04의 공정흐름유형 붙이기를 부른다. 01의 검사에 걸리면 `Invalid`(메시지는 그대로)."""
    proc = item_proc_type(s, proc_cd)
    item_seq = create_item(
        s, biz_unit_seq=p.biz_unit_seq, asset_seq=asset_seq, class_s_seq=class_s_seq, item_name=item_name, item_no=item_no,
        spec=spec, proc_type=proc, base_unit_seq=d.stock_unit_seq, item_status=d.item_status_cd or "사용",
        dom_imp=d.in_out_cd or "내자", vat_kind=d.vat_kind_cd or "일반과세율", vat_type=d.vat_type_cd or "과세",
        is_lot=bool(d.lot_yn), pjt_seq=p.pjt_seq, pjt_item_kind="재료자원품목", sale_vat_incl=bool(d.sale_vat_incl_yn),
        buy_vat_incl=bool(d.pur_vat_incl_yn), sec_grade=p.sec_grade, data_origin=p.data_origin)
    if proc == "사내제작" and d.routing_seq:
        from ..pd.services import attach_item_routing

        attach_item_routing(s, item_seq=item_seq, routing_seq=d.routing_seq)
    return item_seq


# ---------------------------------------------------------------- 변경 표시 (S33 규칙 5)

_DOC_BY_KIND = (("purchase", "구매요청"), ("outsource", "외주계약요청"), ("make", "생산의뢰"))


def mark_changed(s: Session, b: PjBom, old_total: Decimal, old_unit: int | None, old_item: int | None, note_extra: str = "") -> None:
    """진행수량이 있는 행을 고쳤을 때 행을 지우지 않고 수정여부·확인필요를 켜고 등록구분을 `변경`으로 한다.
    변경내역에 "수량 2 → 5, [구매요청 진행 건]"처럼 적는다(이어 쓴다, 300자까지)."""
    f = proc_flags(s, b.proc_cd)
    doc = next((n for k, n in _DOC_BY_KIND if f[k]), "요청")
    parts = []
    if old_total != _d(b.total_qty):
        parts.append(f"수량 {_fmt(old_total)} → {_fmt(b.total_qty)}")
    if old_item != b.item_seq:
        parts.append("품목 변경")
    if old_unit != b.unit_seq:
        parts.append("호기 변경")
    if note_extra:
        parts.append(note_extra)
    text = f"{', '.join(parts) or '내용 수정'}, [{doc} 진행 건]"
    b.mod_yn, b.check_yn = True, True
    b.reg_kind_cd = code("7009", "변경", session=s)
    b.change_note = ((b.change_note + " / ") if b.change_note else "") + text
    b.change_note = b.change_note[-300:]


def _fmt(v) -> str:
    d = _d(v).normalize()
    return format(d, "f") if d == d.to_integral() or d.as_tuple().exponent >= -5 else str(d)


# ---------------------------------------------------------------- 다른 문서가 쓰는 행 (S33 규칙 5)

REF_TABLES = ("pu_req_row", "os_contract_req_row", "pd_req_row", "pj_mat_out_req_row")


def is_referenced(s: Session, pjt_seq: int, serl: int) -> bool:
    """이 재료자원 행을 원천(`PJBOM`)으로 쓴 구매요청·외주계약요청·생산의뢰·출고요청 행이 하나라도 있는가(읽기만)."""
    for name in REF_TABLES:
        t = Base.metadata.tables.get(name)
        if t is None or not all(c in t.c for c in ("from_kind", "from_seq", "from_serl")):
            continue
        hit = s.execute(select(func.count()).select_from(t).where(
            t.c.from_kind == FROM_BOM, t.c.from_seq == pjt_seq, t.c.from_serl == serl)).scalar()
        if hit:
            return True
    return False


# ---------------------------------------------------------------- 관련프로젝트에서 가져오기 (S33 규칙 8)

def copy_rows(s: Session, src_pjt_seq: int, dst: PjProject) -> list[dict]:
    """관련프로젝트의 BOM 구조를 복사한 행(`_state A`). 진행수량·변경 표시는 비운다. 품목은 원본 품목을 그대로 쓴다(표준품처럼).
    원천은 `from_kind = 'PJBOM'`, `from_seq = 원 프로젝트`, `from_serl = 원 행`. 삭제 표시된 행은 가져오지 않는다."""
    rows = []
    for b in bom_rows(s, src_pjt_seq):
        if b.del_yn:
            continue
        rows.append({
            "_state": "A", "pjt_seq": dst.pjt_seq, "bom_level": b.bom_level, "std_item_yn": True, "proc_cd": b.proc_cd,
            "asset_seq": b.asset_seq, "class_s_seq": b.class_s_seq, "item_seq": b.item_seq, "spec": b.spec,
            "pur_unit_seq": b.pur_unit_seq, "base_qty": b.base_qty, "make_cnt": None, "spare_qty": b.spare_qty,
            "unit_price": b.unit_price, "budget_acct_seq": b.budget_acct_seq, "unit_seq": None,
            "in_req_date": b.in_req_date, "out_req_date": b.out_req_date, "dwg_url1": b.dwg_url1, "dwg_url2": b.dwg_url2,
            "note": b.note, "from_kind": FROM_BOM, "from_seq": src_pjt_seq, "from_serl": b.serl})
    return rows


# ---------------------------------------------------------------- 조회(멀티)의 Jump (S34)

def remain_qty(b: PjBom) -> Decimal:
    """잔량 = 총소요량 − 진행수량(저장된 값, 7.7절)."""
    return max(_d(b.total_qty) - _d(b.progress_qty), Decimal(0))


def _only_one_project(rows: list[dict]) -> int:
    pjts = {int(r["pjt_seq"]) for r in rows if r.get("pjt_seq")}
    if not pjts:
        raise Invalid("넘길 재료자원 행을 먼저 고르십시오.")
    if len(pjts) > 1:
        raise Conflict("받는 문서는 한 프로젝트씩 만듭니다. 한 프로젝트의 행만 고르십시오.")
    return pjts.pop()


def picked(s: Session, rows: list[dict], flag: str, label: str) -> tuple[int, list[int], set[int]]:
    """Jump로 넘길 행: 고른 행 가운데 `flag`가 켜진 조달구분 행만(S34 규칙). (프로젝트, 재료자원 행 목록, 호기별로 나눌 행 집합).
    넘길 행이 없으면 `Conflict`. 확인필요·삭제 표시 행과 잔량이 없는 행은 받는 쪽 처리가 사유와 함께 거절한다."""
    pjt = _only_one_project(rows)
    serls: list[int] = []
    split: set[int] = set()
    for r in rows:
        b = s.get(PjBom, (pjt, int(r["serl"]))) if r.get("serl") else None
        if b is None or not proc_flags(s, b.proc_cd)[flag]:
            continue
        serls.append(b.serl)
        if r.get("split_unit") in (True, 1, "1", "true", "Y"):
            split.add(b.serl)
    if not serls:
        raise Conflict(f"고른 행에 {label}으로 넘길 수 있는 조달구분의 행이 없습니다.")
    return pjt, serls, split


def split_by_unit(s: Session, init: dict, sheet_id: str, qty_field: str, split: set[int]) -> dict:
    """"호기별로 나누기"(S34 규칙): 호기번호가 빈 행을 호기마다 한 줄(수량 ÷ 호기수, 끝수는 마지막 호기)로 나눈다."""
    if not split:
        return init
    out: list[dict] = []
    for r in init["sheets"][sheet_id]:
        if r.get("from_serl") not in split or r.get("unit_seq"):
            out.append(r)
            continue
        units = list(s.scalars(select(PjUnit).where(PjUnit.pjt_seq == r["from_seq"]).order_by(PjUnit.unit_order)))
        if len(units) < 2:
            out.append(r)
            continue
        total = _d(r[qty_field])
        share = (total / len(units)).quantize(Q5, rounding=ROUND_HALF_UP)
        used = Decimal(0)
        for i, u in enumerate(units):
            q = total - used if i == len(units) - 1 else share
            used += q
            out.append({**r, "unit_seq": u.unit_seq, qty_field: q})
    fill_help(s, out, "unit_seq", "pj_unit")
    return {**init, "sheets": {**init["sheets"], sheet_id: out}}


def jump_pu(s: Session, user: Principal, rows: list[dict]) -> dict:
    """구매품 → 03 프로젝트구매요청입력. 받는 쪽 `pu.req_services.init_from_bom`이 `init`을 만든다."""
    from ..pu.req_services import init_from_bom

    pjt, serls, split = picked(s, rows, "purchase", "구매요청")
    init = init_from_bom(s, user, pjt, serls)
    return split_by_unit(s, init, "items", "req_qty", split)


def jump_pd(s: Session, user: Principal, rows: list[dict]) -> dict:
    """사내제작 → 04 생산의뢰입력. 04 `pd.req_services.init_from_bom`(조달구분 사내제작, 의뢰수량 = 잔량)을 부른다.
    그 함수가 없으면(04 쪽이 아직 없으면) 재료자원 행 키와 잔량을 담은 `init`을 직접 만든다(`_fallback_pd_init`)."""
    pjt, serls, split = picked(s, rows, "make", "생산의뢰")
    try:
        from ..pd.req_services import init_from_bom as pd_init
    except ImportError:
        init = _fallback_pd_init(s, user, pjt, serls)
    else:
        init = pd_init(s, user, pjt, serls)
    return split_by_unit(s, init, "items", "req_qty", split)


def _fallback_pd_init(s: Session, user: Principal, pjt_seq: int, serls: list[int]) -> dict:
    p = pj.validate_project_ref(s, pjt_seq, user=user, new_input=True)
    rows = []
    for serl in serls:
        b = s.get(PjBom, (pjt_seq, serl))
        if b is None:
            raise NotFound(f"재료자원 행 {serl}이(가) 없습니다.")
        if b.check_yn or b.del_yn:
            raise Conflict(f"재료자원 행 {b.bom_level}은(는) 확인필요이거나 삭제 표시되어 생산의뢰로 넘길 수 없습니다.")
        q = remain_qty(b)
        if q <= 0:
            raise Conflict(f"재료자원 행 {b.bom_level}은(는) 의뢰할 잔량이 없습니다.")
        rows.append({"_state": "A", "pjt_seq": pjt_seq, "unit_seq": b.unit_seq, "item_seq": b.item_seq, "unit_cd": b.pur_unit_seq,
                     "req_qty": q, "due_date": b.in_req_date, "bom_level": b.bom_level, "from_kind": FROM_BOM,
                     "from_seq": pjt_seq, "from_serl": serl})
    head = {"biz_unit_seq": p.biz_unit_seq or user.biz_unit_seq, "req_date": clock.today(), "req_dept_seq": user.dept_seq,
            "req_emp_seq": user.emp_seq}
    return {"head": head, "sheets": {"items": rows}}


def err(block: str, row: int | None, field: str, msg: str) -> Invalid:
    return Invalid(msg, [FieldError(block, row, field, msg)])


_ = code_name
