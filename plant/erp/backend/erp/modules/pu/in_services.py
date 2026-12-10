"""구매입고 도우미 (ERP 03 5.11·5.13절, 7.1·7.3·7.4·7.6절).

프로젝트구매납품입력(무검사 자동입고)·프로젝트구매입고입력·구매입고 생성 처리(`services.create_purchase_in`, 04 수입검사입력이 부른다)가
**같은 코드**로 입고 행을 만든다. 입고 행의 값 승계·금액 계산·수불 기록·진행 합산이 여기 한 곳에 있다.

규칙(다음 묶음과 다른 화면이 지킨다):
- 입고 행에는 늘 `delv_seq`·`delv_serl`(납품 행 키)이 있다. `from_kind`는 `PUDELV`(납품에서) 또는 `QCINSP`(검사자동).
- 입고 행을 만들거나 고치거나 지우면 같은 트랜잭션에서 04 수불(`PUIN`)을 쓰고(`post_ledger`·`cancel_ledger_row`) 납품 행·발주 행의
  입고수량과 진행상태를 다시 합산한다(`sync_delv_in`, 7.1절).
- 입고 행이 정산됐거나 정산 전표 처리 중(`settle_seq`가 있음)이면 고치거나 지울 수 없다(7.4절).
- 입고 원화단가 = 원화 입고금액 ÷ 입고수량(소수 4자리). 수불 금액이 정산 금액(`krw_amt`)과 같아지도록 금액에서 거꾸로 낸다([자체]).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common.codes import code
from plant_common.errors import Conflict, Invalid
from plant_common.numbering import next_no
from plant_common.web.principal import Principal

from ..pj import services as pj
from . import doc_common as dc
from . import po_services as pos
from .models import PuDelv, PuDelvRow, PuIn, PuInRow

DOC_PJT = "PJT"
FROM_DELV = "PUDELV"
FROM_INSP = "QCINSP"
FROM_PO = "PUPO"
SRC_IN = "PUIN"  # 04 수불의 원천 종류(구매입고)
AUTO_KINDS = ("납품자동", "검사자동")


# ---------------------------------------------------------------- 정산·잠금 (7.4절)


def lock_reason(s: Session, r: PuInRow) -> str | None:
    """입고 행을 고치거나 지울 수 없는 사유. 정산됐거나 정산 전표 처리 중이면 막는다(7.4절)."""
    if r.settle_status == code("5008", "정산", session=s):
        return "정산된 입고 행은 고치거나 지울 수 없습니다. 전표를 지우고 [정산취소]를 한 뒤에 고치십시오."
    if r.settle_seq is not None:
        return "입고정산 전표 처리 중인 입고 행은 고치거나 지울 수 없습니다. 입고정산처리에서 [정산취소]를 하십시오."
    return None


def in_kind_name(s: Session, head: PuIn) -> str:
    from plant_common.codes import code_name

    return code_name(head.in_kind, session=s) or ""


# ---------------------------------------------------------------- 입고 가능 수량 (5.12절 규칙)


def used_qty(s: Session, delv_seq: int, serl: int, exclude: tuple[int, int] | None = None) -> Decimal:
    """납품 행에서 이미 입고한 수량(`exclude` = (in_seq, serl)의 행은 뺀다)."""
    q = select(func.coalesce(func.sum(PuInRow.in_qty), 0)).where(PuInRow.delv_seq == delv_seq, PuInRow.delv_serl == serl)
    if exclude is not None:
        q = q.where((PuInRow.in_seq != exclude[0]) | (PuInRow.serl != exclude[1]))
    return Decimal(s.scalar(q) or 0)


def capacity(s: Session, d: PuDelvRow, exclude: tuple[int, int] | None = None) -> Decimal:
    """입고로 넘길 수 있는 수량(5.12절 규칙): 무검사는 납품수량, 미검사는 수입검사가 끝난 합격수량. 이미 입고한 수량은 뺀다."""
    base = Decimal(d.pass_qty or 0) if d.insp_kind == code("6030", "미검사", session=s) else Decimal(d.delv_qty or 0)
    return max(base - used_qty(s, d.delv_seq, d.serl, exclude), Decimal(0))


def sync_delv_in(s: Session, keys: Iterable[tuple[int, int]]) -> None:
    """납품 행의 입고수량·입고진행상태와 그 발주 행의 납품·입고수량·진행상태를 입고 행에서 다시 합산한다(7.1절).

    입고수량 + 불합격수량 ≥ 납품수량이면 `입고완료`. 입고 저장·삭제와 같은 트랜잭션에서 부른다."""
    s.flush()
    po_keys: set[tuple[int, int]] = set()
    done, todo = code("5007", "입고완료", session=s), code("5007", "미입고", session=s)
    for delv_seq, serl in set(keys):
        d = s.get(PuDelvRow, (delv_seq, serl))
        if d is None:
            continue
        d.in_qty = used_qty(s, delv_seq, serl)
        d.in_progress = done if Decimal(d.in_qty) + Decimal(d.fail_qty or 0) >= Decimal(d.delv_qty) else todo
        if d.from_kind == FROM_PO and d.from_seq and d.from_serl:
            po_keys.add((d.from_seq, d.from_serl))
    pos.sync_po_progress(s, po_keys)


# ---------------------------------------------------------------- 값 승계와 금액 (7.2·7.3절)


def inherit_from_delv(row: PuInRow, d: PuDelvRow, *, s: Session) -> None:
    """납품 행에서 프로젝트·호기·WBS·품목·단위·창고·Lot·단가를 승계한다(7.2절 "원천 행에서 승계")."""
    row.pjt_seq, row.unit_seq, row.wbs_key = d.pjt_seq, d.unit_seq, d.wbs_key
    row.item_seq, row.unit_code = d.item_seq, d.unit_code
    row.wh_seq = d.wh_seq
    row.lot_seq = d.lot_seq
    row.delv_seq, row.delv_serl = d.delv_seq, d.serl
    row.settle_status = code("5008", "미정산", session=s)
    row.settle_seq = row.settle_serl = None


def calc_in(s: Session, head: PuIn, row: PuInRow, d: PuDelvRow | None, *, mode: str | None = None) -> None:
    """입고금액·부가세·금액계·원화 금액을 다시 계산한다(7.3절). 부가세율·부가세포함여부는 납품 행의 것을 쓴다(입고 행에는 칸이 없다)."""
    cur = (head.cur_code or "KRW").upper()
    ex = Decimal(1) if cur == "KRW" or not head.ex_rate else Decimal(head.ex_rate)
    c = dc.calc_row(qty=row.in_qty, price=row.in_price or 0, ex_rate=ex, vat_rate=(d.vat_rate if d else 0) or 0,
                    is_vat_incl=bool(d.is_vat_incl) if d else False, mode=mode or dc.krw_mode(s))
    row.in_amt, row.vat_amt, row.tot_amt = c["amt"], c["vat_amt"], c["tot_amt"]
    row.krw_amt, row.krw_vat = c["krw_amt"], c["krw_vat"]


# ---------------------------------------------------------------- 마감·프로젝트 검사 (5.13절, 7.4절)


def check_period(s: Session, biz_unit_seq: int, on_date: date, rows: Iterable[PuInRow]) -> None:
    """입고일이 든 달이 05 업무마감(구매/외주)이거나 수불마감(04)이거나, 프로젝트 행이 있고 그 달이 프로젝트마감(02)이면 저장·수정·삭제를 막는다(7.4절).
    자동입고(`delv_services.auto_in`)·수입검사 자동입고(`create_in_doc`)도 이 검사를 지난다."""
    from ..ac import services as ac
    from ..lg import services as lg

    rows = list(rows)
    ac.assert_open(s, on_date, "PURCHASE", biz_unit_seq=biz_unit_seq)  # 05 7.5절: 마감연월 날짜의 구매입고 신규·수정·삭제
    ym = on_date.strftime("%Y%m")
    for kind in sorted({lg.item_close_kind(s, r.item_seq) for r in rows}):
        if lg.is_ledger_closed(s, biz_unit_seq=biz_unit_seq, ym=ym, close_kind=kind):
            raise Conflict(f"{ym[:4]}년 {int(ym[4:])}월은 수불마감({kind})이 끝나 입고를 저장·수정·삭제할 수 없습니다.")
    if any(r.pjt_seq for r in rows) and pj.is_period_closed(s, biz_unit_seq, on_date):
        raise Conflict(f"{ym[:4]}년 {int(ym[4:])}월은 프로젝트마감이 끝나 프로젝트 입고를 저장·수정·삭제할 수 없습니다.")


def check_project(s: Session, row: PuInRow, on_date: date, user: Principal | None) -> None:
    """프로젝트 행의 프로젝트·호기·권한·마감 검사(1.6절). 진행 중 건의 다음 단계라 `new_input=False`."""
    if row.pjt_seq:
        pj.validate_project_ref(s, row.pjt_seq, unit_seq=row.unit_seq, user=user, ref_date=on_date, new_input=False, check_close=True)


# ---------------------------------------------------------------- 수불 (04)


def post_ledger(s: Session, head: PuIn, row: PuInRow) -> None:
    """04 수불 기록 처리를 부른다(`PUIN`, 입출고종류 구매입고, 평가대상은 품목이 정한다). 같은 원천 키로 다시 부르면 고쳐 쓴다."""
    from ..lg import services as lg

    qty = Decimal(row.in_qty)
    price = (Decimal(row.krw_amt or 0) / qty).quantize(Decimal("0.0001")) if qty > 0 else Decimal(0)
    lg.record_ledger(s, src_kind=SRC_IN, src_seq=row.in_seq, src_serl=row.serl, io_kind="구매입고", io_date=head.in_date,
                     wh_seq=row.wh_seq, item_seq=row.item_seq, qty=qty, biz_unit_seq=head.biz_unit_seq, lot_seq=row.lot_seq,
                     pjt_seq=row.pjt_seq, unit_seq=row.unit_seq, wbs_key=row.wbs_key, unit_price=price, cust_seq=head.cust_seq,
                     dept_seq=head.dept_seq, amt=int(row.krw_amt or 0))  # 수불 금액 = 입고 원화금액 = 정산 금액(7.6절)


def cancel_ledger_row(s: Session, row: PuInRow) -> None:
    from ..lg import services as lg

    lg.cancel_ledger(s, src_kind=SRC_IN, src_seq=row.in_seq, src_serl=row.serl)


# ---------------------------------------------------------------- 입고 문서 만들기 (자동입고·구매입고 생성 처리가 쓴다)


def create_in_doc(s: Session, *, delv: PuDelv, items: list[tuple[PuDelvRow, Decimal, int | None]], in_date: date,
                  in_kind: str, user: Principal | None = None, insp_key: tuple[int, int] | None = None) -> tuple[PuIn, list[PuInRow]]:
    """납품 행에서 입고 문서 하나를 만든다(5.11절 자동입고, 7.6절 검사자동). `items` = (납품 행, 입고수량, Lot).

    입고부서·담당자·거래처·내외자구분·통화·환율은 납품 머리의 것이다. `insp_key`를 주면 행의 원천이 `QCINSP`(수입검사 키)다.
    마감·프로젝트 검사, 금액 계산, 수불 기록, 납품·발주 진행 합산까지 한다. 오류는 `Conflict`·`Invalid`."""
    no = next_no("PU_IN", in_date, session=s)
    if no is None:
        raise Conflict("채번 규칙 PU_IN의 자동생성이 꺼져 있어 구매입고 번호를 만들 수 없습니다.")
    head = PuIn(in_no=no, doc_kind=DOC_PJT, in_date=in_date, dept_seq=delv.dept_seq, emp_seq=delv.emp_seq, cust_seq=delv.cust_seq,
                in_out_kind=delv.in_out_kind, cur_code=delv.cur_code, ex_rate=delv.ex_rate, in_kind=code("5012", in_kind, session=s),
                biz_unit_seq=delv.biz_unit_seq)
    mode = dc.krw_mode(s)
    rows: list[PuInRow] = []
    for n, (d, qty, lot_seq) in enumerate(items, start=1):
        r = PuInRow(serl=n, in_qty=Decimal(qty), in_price=d.price or 0)
        inherit_from_delv(r, d, s=s)
        if lot_seq:
            r.lot_seq = lot_seq
        r.from_kind, r.from_seq, r.from_serl = (FROM_INSP, insp_key[0], insp_key[1]) if insp_key else (FROM_DELV, d.delv_seq, d.serl)
        calc_in(s, head, r, d, mode=mode)
        rows.append(r)
    check_period(s, head.biz_unit_seq, in_date, rows)
    for r in rows:
        check_project(s, r, in_date, user)
    s.add(head)
    s.flush()
    for r in rows:
        r.in_seq = head.in_seq
        s.add(r)
    s.flush()
    for r in rows:
        post_ledger(s, head, r)
    sync_delv_in(s, {(d.delv_seq, d.serl) for d, _, _ in items})
    return head, rows


# ---------------------------------------------------------------- 구매입고 생성 처리의 본문 (services.create_purchase_in이 부른다)


def create_purchase_in_impl(s: Session, *, delv_seq: int, delv_serl: int, insp_seq: int, insp_serl: int, pass_qty: Decimal,
                            fail_qty: Decimal, lot_seq: int | None, in_date: date | None):
    from plant_common import clock
    from plant_common.errors import NotFound
    from plant_common.settings import env_bool

    from .services import InRowKey

    d = s.get(PuDelvRow, (delv_seq, delv_serl))
    if d is None:
        raise NotFound(f"납품 행 {delv_seq}-{delv_serl}이(가) 없습니다.")
    delv = s.get(PuDelv, delv_seq)
    pass_qty, fail_qty = Decimal(pass_qty), Decimal(fail_qty)
    if pass_qty < 0 or fail_qty < 0:
        raise Invalid("합격수량·불합격수량은 0 이상이어야 합니다.")
    dup = s.scalars(select(PuInRow).where(PuInRow.from_kind == FROM_INSP, PuInRow.from_seq == insp_seq,
                                          PuInRow.from_serl == insp_serl)).first()
    if dup is not None:
        raise Conflict(f"수입검사 {insp_seq}-{insp_serl}로 만든 입고({dup.in_seq}-{dup.serl})가 이미 있습니다.")
    if Decimal(d.pass_qty or 0) + Decimal(d.fail_qty or 0) + pass_qty + fail_qty > Decimal(d.delv_qty):
        raise Conflict(f"검사수량(합격 {dc.fmt_dec(pass_qty)} + 불합격 {dc.fmt_dec(fail_qty)})이 납품수량 {dc.fmt_dec(d.delv_qty)}을(를) 넘습니다"
                       f"(이미 검사한 수량 {dc.fmt_dec(Decimal(d.pass_qty or 0) + Decimal(d.fail_qty or 0))}).")
    # 1. 납품 행의 검사결과(여러 번 나눠 검사하면 쌓는다)
    d.pass_qty = Decimal(d.pass_qty or 0) + pass_qty
    d.fail_qty = Decimal(d.fail_qty or 0) + fail_qty
    if lot_seq and not d.lot_seq:
        d.lot_seq = lot_seq
    s.flush()
    if not env_bool("PU_AUTO_IN_PASS", True, session=s) or pass_qty <= 0:
        sync_delv_in(s, {(delv_seq, delv_serl)})  # 불합격만으로도 입고완료가 될 수 있다
        return None
    # 2~4. 입고 문서·수불·진행 합산(입고 저장과 같은 코드)
    head, rows = create_in_doc(s, delv=delv, items=[(d, pass_qty, lot_seq or d.lot_seq)], in_date=in_date or clock.today(),
                               in_kind="검사자동", insp_key=(insp_seq, insp_serl))
    return InRowKey(head.in_seq, rows[0].serl)


# ---------------------------------------------------------------- 납품 행 → 입고입력 init (5.11절 Jump, 5.12절 Jump)


def init_in_from_delv(s: Session, user: Principal, keys: list[tuple[int, int]]) -> dict:
    """납품 행을 프로젝트구매입고입력의 새 문서 `init`으로 바꾼다(5.12절 규칙). 입고로 넘길 수 있는 행(무검사의 미입고 행, 수입검사가 끝난 합격수량이
    남은 미검사 행)만, 같은 구매거래처 행끼리만 넘긴다(7.2절). 입고수량 = 입고 가능 수량, 단가·창고·Lot은 납품 행 그대로다. 저장은 입고입력이 한다."""
    from plant_common import clock

    from ...lookups import fill_help
    from .req_services import fill_item_rows

    if not keys:
        raise Conflict("입고로 넘길 납품 행을 고르십시오.")
    pairs: list[tuple[PuDelv, PuDelvRow, Decimal]] = []
    uninspected = code("6030", "미검사", session=s)
    for delv_seq, serl in dict.fromkeys(keys):  # 같은 행 키를 두 번 보내도 한 행으로 센다
        d = s.get(PuDelvRow, (delv_seq, serl))
        dv = s.get(PuDelv, delv_seq)
        if d is None or dv is None:
            from plant_common.errors import NotFound

            raise NotFound("납품 행이 없습니다. 다시 조회하십시오.")
        label = f"{dv.delv_no}-{d.serl}"
        cap = capacity(s, d)
        if cap <= 0:
            if d.insp_kind == uninspected and Decimal(d.pass_qty or 0) <= 0:
                raise Conflict(f"{label}: 수입검사가 끝나지 않아 입고로 넘길 수 없습니다(합격수량이 없습니다).")
            raise Conflict(f"{label}: 입고할 수량이 남아 있지 않습니다.")
        if d.pjt_seq:
            pj.validate_project_ref(s, d.pjt_seq, unit_seq=d.unit_seq, user=user, new_input=False)
        pairs.append((dv, d, cap))
    if len({dv.cust_seq for dv, _, _ in pairs}) > 1:
        raise Conflict("같은 구매거래처의 납품 행끼리만 한 입고로 넘길 수 있습니다.")
    if len({(dv.biz_unit_seq, dv.in_out_kind, dv.cur_code, dv.ex_rate) for dv, _, _ in pairs}) > 1:
        raise Conflict("사업단위·내외자구분·통화·환율이 같은 납품 행끼리만 한 입고로 넘길 수 있습니다.")
    first = pairs[0][0]
    mode = dc.krw_mode(s)
    ex = Decimal(1) if (first.cur_code or "KRW").upper() == "KRW" or not first.ex_rate else Decimal(first.ex_rate)
    rows = []
    for dv, d, cap in pairs:
        c = dc.calc_row(qty=cap, price=d.price, ex_rate=ex, vat_rate=d.vat_rate, is_vat_incl=bool(d.is_vat_incl), mode=mode)
        rows.append({"_state": "A", "pjt_seq": d.pjt_seq, "unit_seq": d.unit_seq, "wbs_key": d.wbs_key, "item_seq": d.item_seq,
                     "unit_code": d.unit_code, "in_qty": cap, "in_price": d.price, "wh_seq": d.wh_seq, "lot_seq": d.lot_seq,
                     "from_kind": FROM_DELV, "from_seq": d.delv_seq, "from_serl": d.serl, "delv_seq": d.delv_seq,
                     "delv_serl": d.serl, "delv_no": dv.delv_no, "settle_status": code("5008", "미정산", session=s),
                     "in_amt": c["amt"], "vat_amt": c["vat_amt"], "tot_amt": c["tot_amt"], "krw_amt": c["krw_amt"], "krw_vat": c["krw_vat"]})
    head = {"biz_unit_seq": first.biz_unit_seq, "in_date": clock.today(), "dept_seq": user.dept_seq or first.dept_seq,
            "emp_seq": user.emp_seq or first.emp_seq, "cust_seq": first.cust_seq, "in_out_kind": first.in_out_kind,
            "cur_code": first.cur_code, "ex_rate": first.ex_rate, "in_kind": code("5012", "일반", session=s)}
    for f, k in (("dept_seq", "dept"), ("emp_seq", "emp"), ("cust_seq", "cust")):
        fill_help(s, [head], f, k)
    fill_item_rows(s, rows)
    fill_help(s, rows, "wh_seq", "wh")
    fill_lot(s, rows)
    return {"head": head, "sheets": {"items": rows}}


def fill_lot(s: Session, rows: list[dict]) -> list[dict]:
    """행의 `lot_seq`로 04 `lg_lot`의 LotNo·용해번호·자재성적서번호를 채운다(화면 표시용)."""
    from ..lg.models import LgLot

    ids = {r.get("lot_seq") for r in rows} - {None}
    lots = {x.lot_seq: x for x in s.scalars(select(LgLot).where(LgLot.lot_seq.in_(ids)))} if ids else {}
    for r in rows:
        lt = lots.get(r.get("lot_seq"))
        r["lot_no"], r["heat_no"], r["mill_cert_no"] = (lt.lot_no, lt.heat_no, lt.mill_cert_no) if lt else (None, None, None)
    return rows
