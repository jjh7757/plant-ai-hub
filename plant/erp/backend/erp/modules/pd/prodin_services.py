"""생산입고 처리 (ERP 04 5.4.9·5.4.10절, 7.5·7.7·7.8절, 6.4절 `pd_prod_in`·`pd_prod_in_row`).

`services.create_prod_in`(작업실적의 자동입고·최종검사 합격의 자동입고)과 생산입고입력 화면의 저장이 **같은 규칙과 같은 코드**를 쓴다.
모든 처리는 부르는 쪽의 트랜잭션 안에서 하고 커밋하지 않는다.

| 처리 | 하는 일 |
|---|---|
| `check_row` | 입고 대상 실적인가(최종 공정·재작업 아님·양품 있음), 프로젝트(권한·프로젝트마감), 7.7절 차단 조건, 입고수량 한도 |
| `add_row`·`update_row`·`remove_row` | 명세 한 줄을 쓰고(원장 `생산입고` `PDIN`, Lot 등록) 지운다. 뒤에 `recount`가 실적·작업지시를 맞춘다 |
| `recount` | 실적의 기입고수량·입고상태(`sync_in_status`)와 작업지시의 완료 판정·IF-PMS-06(`refresh_workorder`, 7.8절) |
| `wait_rows`·`wait_info` | 생산입고대기조회·코드도움 `pd_result_in`이 쓰는 입고대기 실적 |

입고수량 한도(7.7절): 실적별 입고 누계 ≤ 양품수량. 생산사업장별생산품목의 최종검사여부가 켜진 품목은 최종검사 합격수량(`qc_final_insp.pass_qty` 합)이다.
검사구분은 최종검사여부가 꺼진 품목 `무검사`, 켜졌고 합격수량이 없으면 `미검사`(입고할 수 없다), 있으면 `합격`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Invalid, NotFound
from plant_common.numbering import next_no
from plant_common.web.principal import Principal

from ...lookups import fill_help
from ..da.models import DaItem
from ..pj import services as pj
from . import req_services
from . import result_services as rs
from .models import PdProdIn, PdProdInRow, PdSiteItem, PdWorkorder, PdWorkResult

SRC_PDIN = "PDIN"
IO_KIND = "생산입고"
D0 = Decimal(0)


# ---------------------------------------------------------------- 검사구분·입고 가능 수량 (7.7절)

def final_insp_rows(s: Session, result_seq: int) -> list:
    """그 실적의 최종검사 결과(`qc_final_insp`). 실적번호 칸이 있거나 검사의뢰(원천 `PDRES`)로 이어진 줄."""
    from ..qc.models import QcFinalInsp, QcInspReq

    reqs = select(QcInspReq.insp_req_seq).where(QcInspReq.src_kind == "PDRES", QcInspReq.src_seq == result_seq)
    return list(s.scalars(select(QcFinalInsp).where(
        or_(QcFinalInsp.result_seq == result_seq, QcFinalInsp.insp_req_seq.in_(reqs))).order_by(QcFinalInsp.insp_seq, QcFinalInsp.serl)))


def final_pass_qty(s: Session, result_seq: int) -> Decimal:
    return sum((rs.d5(r.pass_qty) for r in final_insp_rows(s, result_seq)), D0)


def insp_kind(s: Session, res: PdWorkResult, site: PdSiteItem | None) -> str:
    """검사구분 이름: `무검사`(최종검사여부가 꺼진 품목), `미검사`(켜졌고 합격수량이 없음), `합격`."""
    if not (site and site.is_final_insp):
        return "무검사"
    return "합격" if final_pass_qty(s, res.result_seq) > 0 else "미검사"


def in_limit(s: Session, res: PdWorkResult, kind: str) -> Decimal:
    """실적별 입고 누계의 한도: 무검사는 양품수량, 검사품은 최종검사 합격수량(양품수량을 넘지 않는다)."""
    good = rs.d5(res.good_qty)
    return good if kind == "무검사" else min(good, final_pass_qty(s, res.result_seq))


def last_pass_insp_seq(s: Session, result_seq: int) -> int | None:
    """합격수량이 있는 가장 나중 최종검사의 `insp_seq`."""
    ok = [r for r in final_insp_rows(s, result_seq) if rs.d5(r.pass_qty) > 0]
    return ok[-1].insp_seq if ok else None


def in_rows(s: Session, result_seq: int, *, exclude: tuple[int, int] | None = None) -> list[PdProdInRow]:
    q = select(PdProdInRow).where(PdProdInRow.result_seq == result_seq)
    rows = list(s.scalars(q))
    return [r for r in rows if exclude is None or (r.prod_in_seq, r.serl) != exclude]


# ---------------------------------------------------------------- 검사 (7.5·7.7절)

def check_target(s: Session, res: PdWorkResult, wo: PdWorkorder | None) -> PdWorkorder:
    """입고 대상 실적인가(7.5절 "최종 공정 실적")."""
    if wo is None:
        raise NotFound("실적의 작업지시가 없습니다.")
    if res.is_canceled:
        raise Conflict(f"취소된 실적입니다({res.result_no}).")
    if rs.is_rework(s, wo):
        raise Invalid(f"재작업 작업지시의 실적은 생산입고 대상이 아닙니다({res.result_no}).")
    if not wo.is_last_proc:
        raise Invalid(f"최종 공정이 아닌 작업지시의 실적은 생산입고할 수 없습니다({res.result_no}).")
    if rs.d5(res.good_qty) <= 0:
        raise Invalid(f"양품수량이 없는 실적은 생산입고할 수 없습니다({res.result_no}).")
    return wo


def blockers(s: Session, wo: PdWorkorder):
    """7.7절 차단 조건. 프로젝트 품목만 본다(표준품은 `None`)."""
    if not wo.pjt_seq:
        return None
    from ..qc.services import open_ncr_blockers

    return open_ncr_blockers(s, wo_seq=wo.wo_seq)


def assert_not_blocked(s: Session, wo: PdWorkorder, res: PdWorkResult) -> None:
    b = blockers(s, wo)
    if b is not None and b.blocked:
        raise Conflict(f"생산입고할 수 없습니다({res.result_no}): " + "; ".join(b.reasons or ["공정검사 최종 판정·미결 부적합을 확인하십시오."]))


def assert_project(s: Session, res: PdWorkResult, d: date, user: Principal | None) -> None:
    """프로젝트가 있는 실적은 프로젝트·호기·권한·프로젝트마감을 본다(7.1절). 이미 진행 중인 작업의 다음 단계라 완료·중단 프로젝트도 허용한다."""
    if res.pjt_seq:
        pj.validate_project_ref(s, res.pjt_seq, unit_seq=res.unit_seq, user=user, ref_date=d, new_input=False, check_close=True)


def assert_production_open(s: Session, biz_unit_seq: int | None, d: date) -> None:
    """05 업무마감 `생산실적마감`(7.5절). 수불마감은 `record_ledger`·`cancel_ledger`가 본다."""
    rs.assert_production_open(s, biz_unit_seq, d)


def check_row(s: Session, res: PdWorkResult, wo: PdWorkorder | None, qty: Decimal, *, in_date: date,
              exclude: tuple[int, int] | None = None, user: Principal | None = None) -> str:
    """명세 한 줄을 쓰기 전의 검사. 검사구분 이름(`무검사`·`합격`)을 돌려준다. `exclude`는 고치는 줄 자신(`prod_in_seq`, `serl`)."""
    wo = check_target(s, res, wo)
    qty = rs.d5(qty)
    if qty <= 0:
        raise Invalid("입고수량은 0보다 커야 합니다.")
    assert_project(s, res, in_date, user)
    assert_not_blocked(s, wo, res)
    site = rs.site_item(s, res.biz_unit_seq, res.item_seq)
    kind = insp_kind(s, res, site)
    if kind == "미검사":
        raise Conflict(f"최종검사에 합격한 수량이 없어 생산입고할 수 없습니다({res.result_no}).")
    others = sum((rs.d5(r.in_qty) for r in in_rows(s, res.result_seq, exclude=exclude)), D0)
    limit = in_limit(s, res, kind)
    if others + qty > limit:
        what = "양품수량" if kind == "무검사" else "최종검사 합격수량"
        raise Invalid(f"입고수량 {rs.qstr(qty)}이(가) 입고 가능 수량({rs.qstr(limit - others)})을 넘습니다"
                      f"({res.result_no}: {what} {rs.qstr(limit)} − 기입고 {rs.qstr(others)}).")
    return kind


# ---------------------------------------------------------------- 쓰기

def new_head(s: Session, *, biz_unit_seq: int | None, in_date: date, in_dept_seq: int | None, in_emp_seq: int | None, is_auto: bool,
             remark: str | None = None, prod_in_no: str | None = None) -> PdProdIn:
    """생산입고 머리. 번호는 채번 규칙 `PD_PROD_IN`. 자동생성이 꺼져 있으면 사람이 넣은 번호를 쓴다(중복 검사)."""
    no = next_no("PD_PROD_IN", in_date, session=s)
    if no is None:
        no = (prod_in_no or "").strip()
        if not no:
            raise Conflict("생산입고번호 자동생성이 꺼져 있어 생산입고번호를 넣어야 합니다.")
        if s.scalars(select(PdProdIn.prod_in_seq).where(PdProdIn.prod_in_no == no)).first() is not None:
            raise Conflict(f"생산입고번호 {no}이(가) 이미 있습니다.")
    head = PdProdIn(prod_in_no=no, in_date=in_date, in_dept_seq=in_dept_seq, in_emp_seq=in_emp_seq, is_auto=is_auto, remark=remark,
                    biz_unit_seq=biz_unit_seq)
    s.add(head)
    s.flush()
    return head


def lot_of(s: Session, res: PdWorkResult, wo: PdWorkorder) -> str:
    """생산 Lot. 실적의 LotNo, 없으면 기본값 `작업지시번호-01`(4.5절)."""
    return res.lot_no or f"{wo.wo_no}-01"


def write_ledger(s: Session, head: PdProdIn, row: PdProdInRow, res: PdWorkResult, wo: PdWorkorder) -> None:
    """Lot 등록(Lot 관리 품목)과 원장 `생산입고`(원천 `PDIN`). 프로젝트 행은 프로젝트·호기 축의 프로젝트 재고로, 단가는 없는 수량 수불이다(6.6·7.11절).
    같은 원천 키로 다시 부르면 고쳐 쓴다(`record_ledger`)."""
    from ..lg.services import record_ledger, register_lot

    item = s.get(DaItem, row.item_seq)
    row.lot_seq = None
    if item is not None and item.is_lot:
        row.lot_seq = register_lot(s, item_seq=row.item_seq, lot_no=lot_of(s, res, wo), src_kind=SRC_PDIN, src_seq=head.prod_in_seq,
                                   src_serl=row.serl, first_in_date=head.in_date, valid_date=row.valid_date or res.valid_date)
    s.flush()
    record_ledger(s, src_kind=SRC_PDIN, src_seq=head.prod_in_seq, src_serl=row.serl, io_kind=IO_KIND, io_date=head.in_date,
                  wh_seq=row.wh_seq, item_seq=row.item_seq, qty=rs.d5(row.in_qty), biz_unit_seq=head.biz_unit_seq, lot_seq=row.lot_seq,
                  pjt_seq=row.pjt_seq, unit_seq=row.unit_seq, wbs_key=row.wbs_key, wo_seq=row.wo_seq, dept_seq=row.result_dept_seq or head.in_dept_seq)


def recount(s: Session, res: PdWorkResult, wo: PdWorkorder | None) -> None:
    """실적의 기입고수량·입고상태와 작업지시의 완료 판정(7.8절)·IF-PMS-06(7.12절)을 맞춘다. 입고를 저장·삭제한 뒤마다 부른다."""
    s.flush()
    res.in_qty = sum((rs.d5(r.in_qty) for r in in_rows(s, res.result_seq)), D0)
    if wo is not None:
        rs.sync_in_status(s, res, wo)
        rs.refresh_workorder(s, wo)


def add_row(s: Session, head: PdProdIn, res: PdWorkResult, wo: PdWorkorder | None, *, qty: Decimal, wh_seq: int | None = None,
            dept_seq: int | None = None, valid_date: date | None = None, remark: str | None = None, final_insp_seq: int | None = None,
            user: Principal | None = None) -> PdProdInRow:
    """실적 하나의 입고 한 줄을 더한다(검사 → 명세 → Lot·원장 → 실적·작업지시 갱신)."""
    qty = rs.d5(qty)
    kind = check_row(s, res, wo, qty, in_date=head.in_date, user=user)
    if res.biz_unit_seq and head.biz_unit_seq and res.biz_unit_seq != head.biz_unit_seq:
        raise Invalid(f"실적 {res.result_no}의 사업단위가 입고의 사업단위와 다릅니다.")
    site = rs.site_item(s, res.biz_unit_seq, res.item_seq)
    wh_seq = wh_seq or (site.in_wh_seq if site else None)
    if not wh_seq:
        raise Invalid(f"입고 창고가 없습니다({res.result_no}). 창고를 고르거나 생산사업장별생산품목의 생산입고기본창고를 정하십시오.")
    item = s.get(DaItem, res.item_seq)
    serl = int(s.scalar(select(func.max(PdProdInRow.serl)).where(PdProdInRow.prod_in_seq == head.prod_in_seq)) or 0) + 1
    if kind == "합격" and final_insp_seq is None:
        final_insp_seq = last_pass_insp_seq(s, res.result_seq)
    row = PdProdInRow(
        prod_in_seq=head.prod_in_seq, serl=serl, wo_seq=res.wo_seq, result_seq=res.result_seq, item_seq=res.item_seq, in_qty=qty, wh_seq=wh_seq,
        result_dept_seq=dept_seq or res.result_dept_seq or (wo.prod_dept_seq if wo else None), insp_status=code("6030", kind, session=s),
        final_insp_seq=final_insp_seq if kind == "합격" else None, valid_date=valid_date or res.valid_date, pjt_seq=res.pjt_seq,
        unit_seq=res.unit_seq, wbs_key=res.wbs_key, is_valued=bool(item.is_valued) if item is not None else False, remark=remark,
        biz_unit_seq=head.biz_unit_seq)
    s.add(row)
    s.flush()
    write_ledger(s, head, row, res, wo)
    recount(s, res, wo)
    return row


def update_row(s: Session, head: PdProdIn, row: PdProdInRow, res: PdWorkResult, wo: PdWorkorder | None, *, qty: Decimal, wh_seq: int | None,
               dept_seq: int | None, valid_date: date | None, remark: str | None, user: Principal | None = None) -> None:
    """고칠 수 있는 칸: 입고수량·창고·실적부서·유효일자·비고. 한도를 다시 보고 원장을 고쳐 쓴다."""
    qty = rs.d5(qty)
    check_row(s, res, wo, qty, in_date=head.in_date, exclude=(row.prod_in_seq, row.serl), user=user)
    if not (wh_seq or row.wh_seq):
        raise Invalid("입고 창고가 없습니다.")
    row.in_qty, row.wh_seq, row.result_dept_seq, row.valid_date, row.remark = qty, wh_seq or row.wh_seq, dept_seq, valid_date, remark
    s.flush()
    write_ledger(s, head, row, res, wo)
    recount(s, res, wo)


def remove_row(s: Session, head: PdProdIn, row: PdProdInRow, res: PdWorkResult | None, wo: PdWorkorder | None) -> None:
    """명세 한 줄을 지운다: 원장 `PDIN`을 취소(수불마감된 달이거나 이미 출고돼 재고가 모자라면 `Conflict`)하고 실적·작업지시를 맞춘다."""
    from ..lg.services import cancel_ledger

    try:
        cancel_ledger(s, src_kind=SRC_PDIN, src_seq=row.prod_in_seq, src_serl=row.serl)
    except Conflict as e:
        raise Conflict(f"생산입고 {head.prod_in_no}의 {row.serl}번 줄을 지울 수 없습니다(수불마감 또는 이미 출고됨): {e}") from e
    s.delete(row)
    s.flush()
    if res is not None:
        recount(s, res, wo)


# ---------------------------------------------------------------- 생산입고 생성 (`services.create_prod_in`의 본문)

def create(s: Session, *, result_seq: int, in_qty: Decimal, in_date: date | None, wh_seq: int | None, is_auto: bool,
           final_insp_seq: int | None) -> tuple[int, int]:
    """`pd.services.create_prod_in`의 본문(5.4.10절, 7.5·7.7절). 실패하면 이 호출이 쓴 것을 savepoint로 되돌리고 예외를 올린다
    (자동입고가 입고대기로 두고 경고만 남기는 길에서 반쯤 쓴 머리·명세가 남지 않게 한다)."""
    res = s.get(PdWorkResult, result_seq)
    if res is None:
        raise NotFound("작업실적이 없습니다.")
    wo = s.get(PdWorkorder, res.wo_seq)
    d = in_date or clock.today()
    with s.begin_nested():
        assert_production_open(s, res.biz_unit_seq, d)
        head = new_head(s, biz_unit_seq=res.biz_unit_seq, in_date=d, in_dept_seq=res.result_dept_seq or (wo.prod_dept_seq if wo else None),
                        in_emp_seq=None, is_auto=is_auto)
        row = add_row(s, head, res, wo, qty=in_qty, wh_seq=wh_seq, final_insp_seq=final_insp_seq)
    return head.prod_in_seq, row.serl


# ---------------------------------------------------------------- 입고대기 (5.4.9절)

def wait_info(s: Session, res: PdWorkResult, wo: PdWorkorder, site: PdSiteItem | None) -> dict:
    """입고대기 실적 한 건의 수량·검사구분·미결 부적합(7.7절). 입고대기수량 = 입고 한도 − 기입고수량."""
    kind = insp_kind(s, res, site)
    limit = in_limit(s, res, kind)
    done = rs.d5(res.in_qty)
    b = blockers(s, wo)
    return {"insp_kind": kind, "pass_qty": final_pass_qty(s, res.result_seq) if kind != "무검사" else None, "in_qty": done,
            "wait_qty": max(limit - done, D0), "open_ncr_cnt": (b.open_ncr_cnt if b is not None else 0),
            "blocked": bool(b and b.blocked), "block_reasons": list(b.reasons) if b is not None and b.blocked else []}


def wait_query(s: Session, user: Principal | None, cond: dict):
    """입고대기 후보 실적: 최종 공정 실적(재작업 제외)에 양품이 있고 입고상태가 `입고대기`인 것. 조건으로 거른다."""
    rework = code("6011", "재작업", session=s)
    q = (select(PdWorkResult, PdWorkorder, DaItem)
         .join(PdWorkorder, PdWorkorder.wo_seq == PdWorkResult.wo_seq).join(DaItem, DaItem.item_seq == PdWorkResult.item_seq)
         .where(PdWorkResult.is_canceled == False, PdWorkorder.is_last_proc == True, PdWorkResult.good_qty > 0,  # noqa: E712
                or_(PdWorkorder.work_kind.is_(None), PdWorkorder.work_kind != rework),
                PdWorkResult.in_status == code("6015", "입고대기", session=s))
         .order_by(PdWorkResult.work_date, PdWorkResult.result_no))
    if cond.get("work_date_from"):
        q = q.where(PdWorkResult.work_date >= cond["work_date_from"])
    if cond.get("work_date_to"):
        q = q.where(PdWorkResult.work_date <= cond["work_date_to"])
    if cond.get("prod_dept_seq"):
        q = q.where(PdWorkResult.result_dept_seq == cond["prod_dept_seq"])
    if cond.get("biz_unit_seq"):
        q = q.where(PdWorkResult.biz_unit_seq == cond["biz_unit_seq"])
    if cond.get("item_name"):
        q = q.where(or_(DaItem.item_name.contains(str(cond["item_name"]).strip()), DaItem.item_no.contains(str(cond["item_name"]).strip())))
    if cond.get("pjt_seq"):
        q = q.where(PdWorkResult.pjt_seq == cond["pjt_seq"])
    if cond.get("unit_seq"):
        q = q.where(PdWorkResult.unit_seq == cond["unit_seq"])
    if user is not None and (vis := req_services.project_visible(s, user, PdWorkResult.pjt_seq)) is not None:
        q = q.where(vis)
    return q


def wait_rows(s: Session, user: Principal | None, cond: dict, *, limit: int | None = None) -> list[dict]:
    """생산입고대기조회·코드도움의 행. 입고대기수량이 남은 것만, 검사구분 조건으로 거른다."""
    want = cond.get("insp_status")
    want = (code_name(want, session=s) if isinstance(want, str) and want.isdigit() and len(want) == 7 else want) or None
    sites: dict[tuple, PdSiteItem | None] = {}
    out: list[dict] = []
    for res, wo, item in s.execute(wait_query(s, user, cond)):
        k = (res.biz_unit_seq, res.item_seq)
        if k not in sites:
            sites[k] = rs.site_item(s, res.biz_unit_seq, res.item_seq)
        info = wait_info(s, res, wo, sites[k])
        if info["wait_qty"] <= 0 or (want and info["insp_kind"] != want):
            continue
        out.append({
            "result_seq": res.result_seq, "wo_seq": wo.wo_seq, "wo_no": wo.wo_no, "result_no": res.result_no, "work_date": res.work_date,
            "item_seq": res.item_seq, "item_nm": item.item_name, "item_no": item.item_no, "spec": item.spec, "good_qty": res.good_qty,
            "pass_qty": info["pass_qty"], "in_qty": info["in_qty"], "wait_qty": info["wait_qty"],
            "insp_status": code("6030", info["insp_kind"], session=s), "open_ncr_cnt": info["open_ncr_cnt"], "blocked": info["blocked"],
            "lot_no": res.lot_no, "valid_date": res.valid_date, "pjt_seq": res.pjt_seq, "unit_seq": res.unit_seq, "wbs_key": res.wbs_key,
            "biz_unit_seq": res.biz_unit_seq, "result_dept_seq": res.result_dept_seq, "in_wh_seq": sites[k].in_wh_seq if sites[k] else None})
        if limit and len(out) >= limit:
            break
    fill_help(s, out, "in_wh_seq", "wh")
    req_services.fill_project_cols(s, out)
    return out


# ---------------------------------------------------------------- 표시 칸 (생산입고입력)

def fill_in_rows(s: Session, rows: list[dict]) -> list[dict]:
    """명세 행의 표시 칸: 작업지시번호·실적번호·품명·품번·규격·단위·창고·실적부서·LotNo·프로젝트·호기·WBS."""
    from ..lg.models import LgLot
    from ..lg.stock_services import fill_items

    wos = {w.wo_seq: w for w in s.scalars(select(PdWorkorder).where(PdWorkorder.wo_seq.in_({r.get("wo_seq") for r in rows} - {None})))}
    ress = {r.result_seq: r for r in s.scalars(select(PdWorkResult).where(PdWorkResult.result_seq.in_({r.get("result_seq") for r in rows} - {None})))}
    lots = {lt.lot_seq: lt.lot_no for lt in s.scalars(select(LgLot).where(LgLot.lot_seq.in_({r.get("lot_seq") for r in rows} - {None})))}
    for r in rows:
        w, res = wos.get(r.get("wo_seq")), ress.get(r.get("result_seq"))
        r["wo_cd"] = r["wo_no"] = w.wo_no if w else None
        r["result_cd"] = r["result_no"] = res.result_no if res else None
        r["lot_no"] = lots.get(r.get("lot_seq")) or r.get("lot_no")
        r["insp_status_nm"] = code_name(r.get("insp_status")) if r.get("insp_status") else None
    fill_help(s, rows, "item_seq", "item")
    fill_items(s, rows)
    fill_help(s, rows, "wh_seq", "wh")
    fill_help(s, rows, "result_dept_seq", "dept")
    req_services.fill_project_cols(s, rows)
    return rows
