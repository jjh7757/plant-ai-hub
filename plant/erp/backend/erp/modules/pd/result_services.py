"""작업실적·공수·자재투입 처리 (ERP 04 5.4.1~5.4.7절, 7.5·7.8·7.12절, 4.2절).

MES 수신(`interfaces/mes_*.py`)과 작업실적입력 화면(`screens/FrmWPDWorkResult.py`)이 같이 쓴다. 모든 처리는 부르는 쪽의 트랜잭션 안에서 하고 커밋하지 않는다.

| 처리 | 하는 일 |
|---|---|
| `refresh_workorder(s, wo)` | 양품 누계(`good_qty_sum`)·공정 완료 표시(`is_proc_done`) 다시 세기 → `plan_services.refresh_completion`(7.8절) → IF-PMS-06(7.12절). **다음 묶음(생산입고)도 입고를 저장·삭제한 뒤 이것을 부른다** |
| `apply_result_effects(s, res, wo, warnings)` | 실적 하나를 저장·수신한 뒤: 공수 합 → 입고상태 → 최종검사 의뢰(6.5절) → 자동입고(7.5절) → `refresh_workorder` |
| `revert_result(s, res, warnings, strict_insp=)` | 실적 취소·삭제: 최종검사 의뢰(04 `cancel_insp_req`)·공수·투입(수불 포함)·자동입고를 되돌린다(7.5절 "수신 키"). 검사가 시작된 의뢰는 `strict_insp`면 Conflict, 아니면 경고 |
| `standard_requirements`·`post_input`·`cancel_input` | 표준품 작업지시의 소요자재조회·투입처리(원장 `생산투입`, 원천 `PDMAT`)·투입취소(4.2절, 6.6절) |
| `out_rows_for_workorder`·`find_out_row` | 프로젝트 작업지시의 출고자재가져오기, IF-MES-06 수신 때 출고 행 잇기(7.5절) |
| `fill_result_rows`·`fill_mat_rows`·`fill_labor_rows` | 화면 표시 칸(코드도움 코드·이름, 제품·공정·프로젝트 칸) |
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from plant_common.codes import code
from plant_common.errors import Conflict, Invalid, NotFound
from plant_common.numbering import next_no
from plant_common.settings import env_bool

from ...lookups import fill_help
from ..da.models import DaItem, DaUnit
from ..pj.models import PjMatOut, PjMatOutRow
from . import plan_services as ps
from . import req_services
from . import services as pd_services
from .interfaces import pms_actual
from .models import (
    PdItemProcMat, PdItemProcWc, PdMatInput, PdProdIn, PdProdInRow, PdSiteItem, PdWorkcenter, PdWorkLabor, PdWorkorder, PdWorkResult,
)

SRC_RESULT = "PDRES"
SRC_MAT = "PDMAT"
Q5 = Decimal("0.00001")


def d5(v) -> Decimal:
    return Decimal(str(v if v is not None else 0)).quantize(Q5, rounding=ROUND_HALF_UP)


def qstr(v) -> str:
    return format(Decimal(str(v or 0)).normalize(), "f")


# ---------------------------------------------------------------- 마감 (7.5절 "마감월 실적")

def production_closed(s: Session, biz_unit_seq: int | None, d: date) -> bool:
    """작업일이 든 달이 05 업무마감 `생산실적마감`으로 닫혀 있는가. 사업단위에 회계단위가 없으면 닫히지 않은 것으로 본다."""
    from ..ac.services import get_close_status

    try:
        return bool(get_close_status(s, on_date=d, biz_unit_seq=biz_unit_seq).biz.get("PRODUCTION"))
    except NotFound:
        return False


def assert_production_open(s: Session, biz_unit_seq: int | None, d: date) -> None:
    """05 `assert_open(…, "PRODUCTION")`. 닫혀 있으면 `Conflict`."""
    from ..ac.services import assert_open

    try:
        assert_open(s, d, "PRODUCTION", biz_unit_seq=biz_unit_seq)
    except NotFound:
        return


def close_reason(d: date) -> str:
    """`hold_inbound`의 사유. 05 업무마감이 `release_hold`에 같은 글자로 넘긴다(7.5절)."""
    return f"생산실적마감 {d.strftime('%Y%m')}"


def waiting_reason(result_no: str) -> str:
    """실적보다 공수·투입·입고대상이 먼저 온 건을 보류하는 사유. 실적이 들어오면 `release_hold`로 푼다(7.5절 "공수 수신")."""
    return f"실적 없음 {result_no}"


# ---------------------------------------------------------------- 작업지시 갱신 (7.5절 "작업지시 갱신", 7.8절, 7.12절)

def live_results(s: Session, wo_seq: int) -> list[PdWorkResult]:
    return list(s.scalars(select(PdWorkResult).where(PdWorkResult.wo_seq == wo_seq, PdWorkResult.is_canceled == False)  # noqa: E712
                          .order_by(PdWorkResult.work_date, PdWorkResult.result_seq)))


def refresh_workorder(s: Session, wo: PdWorkorder) -> str | None:
    """양품 누계·공정 완료 표시를 취소되지 않은 실적에서 다시 세고 완료 조건(7.8절)을 본다. 바뀐 진행상태 이름 또는 `None`.
    작업지시에 WBS가 있으면 IF-PMS-06을 쌓는다(7.12절)."""
    s.flush()
    rows = live_results(s, wo.wo_seq)
    wo.good_qty_sum = sum((d5(r.good_qty) for r in rows), Decimal(0))
    wo.is_proc_done = any(bool(r.is_proc_done) for r in rows)
    changed = ps.refresh_completion(s, wo)
    pms_actual.enqueue_actual(s, wo)
    return changed


def is_mes(s: Session, res: PdWorkResult) -> bool:
    return res.source == code("6013", "MES", session=s)


def is_rework(s: Session, wo: PdWorkorder) -> bool:
    return wo.work_kind == code("6011", "재작업", session=s)


def is_in_target(s: Session, res: PdWorkResult, wo: PdWorkorder) -> bool:
    """생산입고 대상 실적인가: 최종 공정 작업지시의 실적이고 재작업이 아니며 양품이 있다(7.5절 "최종 공정 실적")."""
    return bool(wo.is_last_proc) and not is_rework(s, wo) and not res.is_canceled and d5(res.good_qty) > 0


def sync_in_status(s: Session, res: PdWorkResult, wo: PdWorkorder) -> None:
    """입고상태(4.4절): 대상이면 `입고대기`(입고 누계가 양품을 채우면 `입고완료`), 대상이 아니고 입고가 없으면 비운다."""
    if is_in_target(s, res, wo):
        res.in_status = code("6015", "입고완료" if d5(res.in_qty) >= d5(res.good_qty) else "입고대기", session=s)
    elif d5(res.in_qty) == 0:
        res.in_status = None


def site_item(s: Session, biz_unit_seq: int | None, item_seq: int) -> PdSiteItem | None:
    return s.scalars(select(PdSiteItem).where(PdSiteItem.biz_unit_seq == biz_unit_seq, PdSiteItem.item_seq == item_seq)).first()


def lot_seq_of(s: Session, item_seq: int, lot_no: str | None) -> int | None:
    from ..lg.models import LgLot

    if not lot_no:
        return None
    return s.scalars(select(LgLot.lot_seq).where(LgLot.item_seq == item_seq, LgLot.lot_no == lot_no)).first()


def ensure_final_insp(s: Session, res: PdWorkResult, wo: PdWorkorder, site: PdSiteItem | None, warnings: list[str]) -> None:
    """최종검사여부가 켜진 품목의 최종 공정 실적이면 검사의뢰(`최종검사`, 원천 `PDRES`)를 만든다(7.5절, 6.5절). 이미 검사가 시작된 의뢰는 고치지 못한다."""
    if not (site and site.is_final_insp and is_in_target(s, res, wo)):
        return
    from ..qc.services import create_insp_req

    try:
        create_insp_req(s, insp_kind="최종검사", src_kind=SRC_RESULT, src_seq=res.result_seq, item_seq=res.item_seq,
                        req_qty=d5(res.good_qty), req_date=res.work_date, biz_unit_seq=res.biz_unit_seq,
                        lot_seq=lot_seq_of(s, res.item_seq, res.lot_no), pjt_seq=res.pjt_seq, unit_seq=res.unit_seq)
        res.final_insp_yn = True
    except Conflict as e:
        warnings.append(f"최종검사 의뢰를 고치지 못했습니다: {e}")


def auto_in_ready(s: Session, res: PdWorkResult, wo: PdWorkorder, site: PdSiteItem | None) -> bool:
    """자동입고 조건(7.5절): 환경설정 `PD_AUTO_IN` + 생산사업장별생산품목의 자동입고여부 + 실적 워크센터가 사내생산 + 최종검사여부가 꺼진 품목.
    (최종검사 합격 뒤의 자동입고는 최종검사 쪽 몫이다, 7.7절)"""
    if not (site and site.is_auto_in and not site.is_final_insp and is_in_target(s, res, wo)):
        return False
    if not env_bool("PD_AUTO_IN", True, session=s):
        return False
    wc = s.get(PdWorkcenter, res.wc_seq) if res.wc_seq else None
    return bool(wc and wc.wc_kind == code("6010", "사내생산", session=s))


def try_auto_in(s: Session, res: PdWorkResult, wo: PdWorkorder, site: PdSiteItem | None, warnings: list[str]) -> bool:
    """자동입고. 7.7절 차단·창고 없음·마감 같은 업무 사유로 못 하면 입고대기로 두고 경고를 남긴다. 만들었으면 `True`."""
    rest = d5(res.good_qty) - d5(res.in_qty)
    if rest <= 0 or not auto_in_ready(s, res, wo, site):
        return False
    try:
        pd_services.create_prod_in(s, result_seq=res.result_seq, in_qty=rest, in_date=res.work_date, is_auto=True)
    except (Conflict, Invalid) as e:
        warnings.append(f"자동입고를 하지 못해 입고대기로 둡니다({res.result_no}): {e}")
        return False
    s.refresh(res)
    return True


def recompute_labor(s: Session, res: PdWorkResult) -> None:
    """작업공수(7.5절)와 공수 행의 작업일·워크센터·프로젝트 칸 맞춤: 작업자 행이 있으면 그 합, 없으면 작업시간(분) × 작업인원 ÷ 60. 이미 값이 있고(MES가 보낸 값) 계산할 수 없으면 그대로 둔다."""
    s.flush()
    rows = list(s.scalars(select(PdWorkLabor).where(PdWorkLabor.result_seq == res.result_seq)))
    for r in rows:  # 공수 행의 작업일·워크센터·프로젝트 칸은 실적을 따라간다(06 원가가 작업일로 월을, 프로젝트·호기로 배부기준을 가른다)
        r.wo_seq, r.wc_seq, r.work_date, r.biz_unit_seq = res.wo_seq, res.wc_seq, res.work_date, res.biz_unit_seq
        r.pjt_seq, r.unit_seq, r.wbs_key = res.pjt_seq, res.unit_seq, res.wbs_key
    if rows:
        res.labor_hr = sum((d5(r.labor_hr) for r in rows), Decimal(0))
    elif res.work_min is not None and res.worker_cnt is not None:
        res.labor_hr = (Decimal(res.work_min) * Decimal(res.worker_cnt) / Decimal(60)).quantize(Q5, rounding=ROUND_HALF_UP)


def apply_result_effects(s: Session, res: PdWorkResult, wo: PdWorkorder, warnings: list[str]) -> None:
    """실적을 저장·수신한 뒤의 일(7.5절 "최종 공정 실적"·"작업지시 갱신"·"사후 송신")."""
    s.flush()
    recompute_labor(s, res)
    sync_in_status(s, res, wo)
    site = site_item(s, res.biz_unit_seq, res.item_seq)
    ensure_final_insp(s, res, wo, site, warnings)
    try_auto_in(s, res, wo, site, warnings)
    sync_in_status(s, res, wo)
    refresh_workorder(s, wo)


# ---------------------------------------------------------------- 실적 되돌리기 (취소·삭제)

def prod_in_rows_of(s: Session, result_seq: int) -> list[PdProdInRow]:
    return list(s.scalars(select(PdProdInRow).where(PdProdInRow.result_seq == result_seq)))


def revert_prod_in(s: Session, res: PdWorkResult) -> int:
    """그 실적의 생산입고(자동입고 포함)를 지운다: 원장 `PDIN`을 취소하고 명세·빈 머리를 지운다. 입고된 품목이 이미 출고돼 재고가 모자라면
    `Conflict`(원장 취소가 막힌다, 7.5절 "입고된 품목이 이미 출고됐으면 거부"). 지운 행 수."""
    from ..lg.services import cancel_ledger

    n = 0
    for row in prod_in_rows_of(s, res.result_seq):
        try:
            cancel_ledger(s, src_kind="PDIN", src_seq=row.prod_in_seq, src_serl=row.serl)
        except Conflict as e:
            raise Conflict(f"실적 {res.result_no}의 생산입고를 되돌릴 수 없습니다(이미 출고됐거나 마감됨): {e}") from e
        head_seq = row.prod_in_seq
        s.delete(row)
        s.flush()
        if s.scalar(select(func.count()).select_from(PdProdInRow).where(PdProdInRow.prod_in_seq == head_seq)) == 0:
            head = s.get(PdProdIn, head_seq)
            if head is not None:
                s.delete(head)
        n += 1
    res.in_qty = Decimal(0)
    return n


def cancel_final_insp(s: Session, res: PdWorkResult) -> bool:
    """실적의 최종검사 의뢰를 04의 취소 처리로 지우고 `final_insp_yn`을 끈다(6.5절). 의뢰가 없으면 `False`.
    검사가 시작된 의뢰면 `Conflict`(사유는 04가 돌려준다)."""
    from ..qc.services import cancel_insp_req

    done = cancel_insp_req(s, src_kind=SRC_RESULT, src_seq=res.result_seq)
    if done or res.final_insp_yn:
        res.final_insp_yn = False
    return done


def revert_result(s: Session, res: PdWorkResult, warnings: list[str] | None = None, *, strict_insp: bool = True) -> None:
    """공수·투입(원장 포함)·생산입고·최종검사 의뢰를 되돌린다(5.4.1절·7.5절·6.5절).
    검사가 시작된 의뢰가 있으면 `strict_insp`일 때(화면의 삭제) `Conflict`로 막고, 아니면(MES가 보낸 취소) 그대로 반영하고 경고만 남긴다."""
    warnings = warnings if warnings is not None else []
    try:
        cancel_final_insp(s, res)
    except Conflict as e:
        if strict_insp:
            raise Conflict(f"실적 {res.result_no}: {e}") from e
        warnings.append(f"실적 {res.result_no}: 검사가 시작된 검사의뢰가 남아 있습니다. 검사 쪽에서 정리하십시오. ({e})")
    revert_prod_in(s, res)
    for m in list(s.scalars(select(PdMatInput).where(PdMatInput.result_seq == res.result_seq))):
        delete_input(s, res, m)
    for lb in list(s.scalars(select(PdWorkLabor).where(PdWorkLabor.result_seq == res.result_seq))):
        s.delete(lb)
    s.flush()


# ---------------------------------------------------------------- 자재투입 (4.2절, 6.6절, 7.5절 "투입 수신")

def delete_input(s: Session, res: PdWorkResult, m: PdMatInput) -> None:
    """투입 행을 지운다. 수불을 일으킨 행(표준품 투입처리)은 원장 `PDMAT`을 취소한다."""
    if m.ledger_yn:
        from ..lg.services import cancel_ledger

        cancel_ledger(s, src_kind=SRC_MAT, src_seq=m.result_seq, src_serl=m.serl)
    s.delete(m)
    s.flush()


def next_input_serl(s: Session, result_seq: int) -> int:
    return int(s.scalar(select(func.max(PdMatInput.serl)).where(PdMatInput.result_seq == result_seq)) or 0) + 1


def standard_requirements(s: Session, res: PdWorkResult, wo: PdWorkorder) -> list[dict]:
    """소요자재조회(5.4.1절 자재 탭): 표준품 작업지시의 제품별공정별소요자재(5.1.4절)로 소요수량을 구한다.
    소요수량 = 생산수량 × 소요량분자 ÷ 소요량분모 × (1 + 로스율 ÷ 100). 이미 이 실적에 있는 자재는 뺀다. 프로젝트 작업지시는 쓰지 않는다(4.2절)."""
    if wo.pjt_seq:
        raise Conflict("프로젝트 작업지시의 자재는 소요자재조회를 쓰지 않습니다. 02 프로젝트자재출고 뒤 [출고자재가져오기]를 쓰십시오(4.2절).")
    have = {m.mat_item_seq for m in s.scalars(select(PdMatInput).where(PdMatInput.result_seq == res.result_seq))}
    wc = s.get(PdWorkcenter, res.wc_seq) if res.wc_seq else None
    out = []
    for r in s.scalars(select(PdItemProcMat).where(PdItemProcMat.item_seq == wo.item_seq, PdItemProcMat.routing_seq == wo.routing_seq,
                                                   PdItemProcMat.step_no == wo.step_no).order_by(PdItemProcMat.item_proc_mat_seq)):
        if r.mat_item_seq in have:
            continue
        denom = Decimal(str(r.qty_denom or 0))
        if denom == 0:
            continue
        qty = Decimal(str(res.prod_qty or 0)) * Decimal(str(r.qty_numer or 0)) / denom * (1 + Decimal(str(r.loss_rate or 0)) / 100)
        qty = qty.quantize(Q5, rounding=ROUND_HALF_UP)
        out.append({"_state": "A", "result_seq": res.result_seq, "mat_item_seq": r.mat_item_seq, "unit_cd": r.unit_cd,
                    "req_qty": qty, "input_qty": qty, "field_wh_seq": r.out_wh_seq or (wc.field_wh_seq if wc else None),
                    "source": code("6013", "ERP", session=s)})
    return out


def post_input(s: Session, res: PdWorkResult, wo: PdWorkorder, m: PdMatInput) -> None:
    """투입처리: 표준품 작업지시의 투입 행으로 현장창고 출고 수불(`생산투입`, 원천 `PDMAT`)을 일으킨다. 프로젝트 작업지시는 수불을 만들지 않는다(4.2절)."""
    from ..da.services import convert_to_base
    from ..lg.services import record_ledger

    if wo.pjt_seq:
        raise Conflict("프로젝트 작업지시의 투입은 수불을 일으키지 않습니다(02 프로젝트자재출고에서 이미 출고됨, 4.2절).")
    if d5(m.input_qty) <= 0:
        raise Invalid("투입수량은 0보다 커야 투입처리를 할 수 있습니다.")
    if not m.field_wh_seq:
        raise Invalid("현장(출고)창고가 없습니다.")
    base_qty = convert_to_base(s, m.mat_item_seq, m.unit_cd, m.input_qty) if m.unit_cd else d5(m.input_qty)
    record_ledger(s, src_kind=SRC_MAT, src_seq=m.result_seq, src_serl=m.serl, io_kind="생산투입", io_date=res.work_date,
                  wh_seq=m.field_wh_seq, item_seq=m.mat_item_seq, qty=base_qty, biz_unit_seq=res.biz_unit_seq, lot_seq=m.lot_seq,
                  wo_seq=res.wo_seq, dept_seq=res.result_dept_seq)
    m.ledger_yn, m.out_kind = True, SRC_MAT


def cancel_input(s: Session, m: PdMatInput) -> None:
    """투입취소: 원장 `PDMAT`을 취소하고 투입수량을 0으로 둔다(행은 남는다)."""
    from ..lg.services import cancel_ledger

    if not m.ledger_yn:
        raise Conflict("투입처리하지 않은 행입니다.")
    cancel_ledger(s, src_kind=SRC_MAT, src_seq=m.result_seq, src_serl=m.serl)
    m.ledger_yn, m.out_kind, m.input_qty = False, None, Decimal(0)


def out_rows_for_workorder(s: Session, wo: PdWorkorder, *, item_seq: int | None = None, lot_seq: int | None = None) -> list[tuple[PjMatOut, PjMatOutRow]]:
    """프로젝트 작업지시에 출고된 자재 행(5.4.1절 [출고자재가져오기], 7.5절). 출고 행에 작업지시번호가 있으면 그 작업지시의 것,
    없으면 같은 프로젝트·호기(작업지시에 호기가 없으면 같은 프로젝트)의 것. 출고구분은 `프로젝트출고`만(사급·매출대상외출고는 현장 투입 자재가 아니다)."""
    if not wo.pjt_seq:
        return []
    q = (select(PjMatOut, PjMatOutRow).join(PjMatOutRow, PjMatOutRow.out_seq == PjMatOut.out_seq)
         .where(PjMatOut.out_kind_cd == code("7011", "프로젝트출고", session=s), PjMatOutRow.pjt_seq == wo.pjt_seq)
         .order_by(PjMatOut.out_date, PjMatOut.out_seq, PjMatOutRow.serl))
    same_axis = PjMatOutRow.wo_seq.is_(None)
    if wo.unit_seq:
        same_axis = same_axis & (PjMatOutRow.unit_seq == wo.unit_seq)
    q = q.where(or_(PjMatOutRow.wo_seq == wo.wo_seq, same_axis))
    if item_seq is not None:
        q = q.where(PjMatOutRow.item_seq == item_seq)
    if lot_seq is not None:
        q = q.where(PjMatOutRow.lot_seq == lot_seq)
    return list(s.execute(q))


def find_out_row(s: Session, wo: PdWorkorder, item_seq: int, lot_seq: int | None) -> tuple[int, int] | None:
    """IF-MES-06이 온 투입에 잇는 출고 행(7.5절). 작업지시번호가 박힌 출고 행을 먼저 본다. 없으면 `None`(출고 없는 투입)."""
    rows = out_rows_for_workorder(s, wo, item_seq=item_seq, lot_seq=lot_seq)
    rows.sort(key=lambda t: 0 if t[1].wo_seq == wo.wo_seq else 1)
    return (rows[0][1].out_seq, rows[0][1].serl) if rows else None


def import_out_rows(s: Session, res: PdWorkResult, wo: PdWorkorder) -> list[dict]:
    """[출고자재가져오기]: 이 실적에 아직 이어지지 않은 출고 행을 투입 새 행으로. 수불은 일으키지 않는다(`ledger_yn` 0, 연결 종류 `PJOUT`)."""
    have = {(m.out_seq, m.out_serl) for m in s.scalars(select(PdMatInput).where(PdMatInput.result_seq == res.result_seq))}
    out = []
    for _head, r in out_rows_for_workorder(s, wo):
        if (r.out_seq, r.serl) in have:
            continue
        qty = d5(r.base_qty if r.base_qty is not None else r.qty)
        out.append({"_state": "A", "result_seq": res.result_seq, "mat_item_seq": r.item_seq, "unit_cd": r.base_unit_seq or r.qty_unit_seq,
                    "req_qty": qty, "input_qty": qty, "lot_seq": r.lot_seq, "field_wh_seq": r.wh_seq, "out_kind": "PJOUT",
                    "out_seq": r.out_seq, "out_serl": r.serl, "source": code("6013", "ERP", session=s)})
    return out


# ---------------------------------------------------------------- 번호

def new_result_no(s: Session, d: date) -> str:
    no = next_no("PD_RESULT", d, session=s)
    if no is None:
        raise Conflict("작업실적번호 자동생성이 꺼져 있어 새 실적을 저장할 수 없습니다.")
    return no


# ---------------------------------------------------------------- 표시 칸

def fill_result_rows(s: Session, rows: list[dict]) -> list[dict]:
    """작업실적 행의 표시 칸. 작업지시에서 읽는 값(제품·공정차수·공정·작업지시수량·프로젝트)은 행에 없으면 작업지시 값으로 채운다
    (작업지시조회의 Jump가 보내는 새 행도 같은 길로 채운다)."""
    wos = {w.wo_seq: w for w in s.scalars(select(PdWorkorder).where(PdWorkorder.wo_seq.in_({r.get("wo_seq") for r in rows} - {None})))}
    for r in rows:
        wo = wos.get(r.get("wo_seq"))
        if wo is None:
            continue
        for col in ("item_seq", "routing_seq", "proc_seq", "pjt_seq", "unit_seq", "wbs_key", "wo_qty", "wc_seq"):
            if r.get(col) is None:
                r[col] = getattr(wo, col)
        r["wo_no"] = r["wo_cd"] = wo.wo_no
        r["step_no"] = wo.step_no
    items = {i.item_seq: i for i in s.scalars(select(DaItem).where(DaItem.item_seq.in_({r.get("item_seq") for r in rows} - {None})))}
    pwc = {(p.item_seq, p.routing_seq, p.step_no, p.wc_seq): p for p in s.scalars(select(PdItemProcWc).where(
        PdItemProcWc.item_seq.in_(set(items) or [-1])))}
    for r in rows:
        it = items.get(r.get("item_seq"))
        r["item_nm"] = it.item_name if it else None
        r["item_no"] = it.item_no if it else None
        r["spec"] = it.spec if it else None
        r["wo_nm"] = it.item_name if it else None
        p = pwc.get((r.get("item_seq"), r.get("routing_seq"), r.get("step_no"), r.get("wc_seq")))
        r["proc_item_nm"] = p.proc_item_name if p else None
        r["proc_item_no"] = p.proc_item_no if p else None
    fill_help(s, rows, "wc_seq", "wc")
    fill_help(s, rows, "routing_seq", "routing")
    fill_help(s, rows, "proc_seq", "proc")
    fill_help(s, rows, "rep_emp_seq", "emp")
    fill_help(s, rows, "defect_type_seq", "defect_type")
    fill_help(s, rows, "result_dept_seq", "dept")
    req_services.fill_project_cols(s, rows)
    return rows


def fill_mat_rows(s: Session, rows: list[dict]) -> list[dict]:
    """자재투입 행의 표시 칸: 자재·단위·Lot(용해번호·자재성적서번호)·현장창고, 출고가 연결됐는지."""
    from ..lg.models import LgLot

    fill_help(s, rows, "mat_item_seq", "item")
    fill_help(s, rows, "lot_seq", "lot")
    fill_help(s, rows, "field_wh_seq", "wh")
    items = {i.item_seq: i for i in s.scalars(select(DaItem).where(DaItem.item_seq.in_({r.get("mat_item_seq") for r in rows} - {None})))}
    units = {u.unit_seq: u for u in s.scalars(select(DaUnit).where(DaUnit.unit_seq.in_({r.get("unit_cd") for r in rows} - {None})))}
    lots = {lt.lot_seq: lt for lt in s.scalars(select(LgLot).where(LgLot.lot_seq.in_({r.get("lot_seq") for r in rows} - {None})))}
    for r in rows:
        it = items.get(r.get("mat_item_seq"))
        r["spec"] = it.spec if it else None
        u = units.get(r.get("unit_cd"))
        r["unit_cd_cd"] = u.unit_cd if u else None
        r["unit_cd_nm"] = u.unit_name if u else None
        lt = lots.get(r.get("lot_seq"))
        r["heat_no"] = lt.heat_no if lt else None
        r["mill_cert_no"] = lt.mill_cert_no if lt else None
    return rows


def fill_labor_rows(s: Session, rows: list[dict]) -> list[dict]:
    fill_help(s, rows, "emp_seq", "emp")
    return rows
