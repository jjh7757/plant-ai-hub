"""IF-MES-07 검사결과·부적합 수신 (ERP 04 6.5·7.6·7.11절·9.1절, 연동 계약 4.3·6절, MES 05 9.2절).

주소는 둘이다(ERP 01 9.5절): 검사 `POST /if/v1/erp/mes/inspections`(연동 키 검사번호), 부적합 `POST /if/v1/erp/mes/ncrs`(연동 키 부적합번호).
MES 05 9.2절은 항목과 ERP 칸의 대응만 적고 JSON 키 이름을 정하지 않았다(MES 쪽 보내는 코드도 아직 없다). 그래서 `qc_proc_insp`·`qc_ncr`의 칸 이름을 따라 정했다.
코드값 칸은 **이름**(예 `합격`·`불합격`, 처리유형 `재작업`)으로 받고 코드값 7자리나 `{code, name}`도 받는다. 등급·출처는 정수다.

검사 본문: `insp_no`, `seq_no`, `insp_date`, `wo_no`, `pjt_no`, `unit_no`, `wbs_key`, `proc_cd`, `insp_kind`(비면 `공정검사`), `insp_party`, `witness_kind`, `judge`(검사판정),
`inspector_emp_no`(사번, 비어도 됨), `inspector_name`(입회확인 기록은 입회자 성명(소속)), `report_no`, `repair_rev`, `ncr_no`, `link_insp_no`, `sec_grade`, `data_origin`,
`items`: `[{insp_item_cd, result_value, item_judge}]`(0줄 = 그 검사번호 취소).

부적합 본문: `ncr_no`, `seq_no`, `issue_date`, `wo_no`(결함을 만든 작업지시), `proc_cd`, `found_insp_no`, `target_desc`, `content`, `defect_type_cd`, `defect_cause_cd`, `disp_kind`,
`disp_confirmed`, `repair_rev`, `status`, `closed_date`, `close_kind`, `lot_no`(대상 자재 Lot. Lot은 (품목, LotNo)가 키라 `item_no`가 오면 그 품목의 Lot을 찾는다), `item_no`, `qty`(대상수량),
`pjt_no`, `unit_no`, `wbs_key`, `sec_grade`, `data_origin`.

처리:
- 통지 순번이 같은 키의 저장된 값보다 작거나 같으면 무시한다(`skipped`).
- 검사: 같은 검사번호의 줄을 모두 지우고 받은 항목으로 다시 쓴다(검사 기록 하나 = 검사주체 하나). 항목 줄이 0개면 그 검사번호의 취소라 줄을 모두 지우고 다시 쓰지 않는다(7.6절).
  마지막 통지 순번은 `qc_proc_insp_seq`에 검사번호마다 남긴다(줄이 없던 검사번호의 취소도 순번이 남아, 뒤늦게 온 작은 순번의 정정이 취소를 되살리지 못한다).
  검사주체가 비어 온 줄은 그 공정·검사항목의 필수 검사주체가 하나뿐일 때만 그 주체의 결과로 센다(둘 이상이면 저장하되 세지 않고 응답에 경고, 7.6절).
  판정이 불합격이거나(취소로 불합격 줄이 사라지는 경우도) 그 프로젝트의 품질 현황이 바뀌면 IF-PMS-08(즉시)을 쌓는다.
- 부적합: 처음 오면 만들고 다시 오면 MES가 원천인 칸만 덮어쓴다(`rework_wo_seq`·`scrap_etc_seq`는 ERP가 채우므로 건드리지 않는다). 대상이 자재 Lot이면 미결(`종결`이 아님) 동안
  `lg_lot.is_hold`를 켜고, 종결되면(그 Lot에 다른 미결 부적합이 없을 때) 끈다(7.11절). 부적합을 발견한 검사번호의 `qc_proc_insp.ncr_seq`를 잇고 IF-PMS-08(즉시)을 쌓는다.
- 작업지시를 못 찾으면 404 `wo_not_found`(업무 거절). 본문이 틀리면 422 `invalid_body`.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import NotFound
from plant_common.integration.inbound import InboundRequest, InboundResult, accept_seq, if_endpoint

from ...da.models import DaItem
from ...hr.models import HrEmp
from ...lg import services as lg
from ...lg.models import LgLot
from ...pd.models import PdProc, PdWorkorder
from ...pd.interfaces import mes_common as mc
from ...pd.interfaces.workorder import mark_mes_received
from ...pj.models import PjProject, PjUnit
from ..models import QcDefectCause, QcDefectType, QcInspItem, QcNcr, QcProcInsp, QcProcInspItem, QcProcInspSeq
from . import pms_quality

IF_NO = "IF-MES-07"


# ---------------------------------------------------------------- 본문 읽기 도우미

def _plain(d: dict, key: str):
    v = d.get(key)
    if isinstance(v, dict):
        v = v.get("name") or v.get("code")
    return v


def _code_of(s: Session, d: dict, key: str, major: str, *, required: bool = False, default: str | None = None) -> str | None:
    """코드값 칸. 이름·코드값 7자리·`{code, name}`을 받는다. 그 대분류에 없는 값이면 422."""
    v = _plain(d, key)
    if v is None or (isinstance(v, str) and not v.strip()):
        if default is not None:
            return code(major, default, session=s)
        if required:
            raise mc.bad(key, "필수 항목입니다.")
        return None
    v = str(v).strip()
    if len(v) == 7 and v.isdigit():
        if v.startswith(major) and code_name(v, session=s):
            return v
        raise mc.bad(key, f"코드 {major}에 없는 값입니다: {v}")
    try:
        return code(major, v, session=s)
    except LookupError:
        raise mc.bad(key, f"{major}에 없는 값입니다: {v}") from None


def _grade(d: dict, key: str, lo: int, hi: int) -> int | None:
    v = mc.integer(d, key)
    if v is not None and not (lo <= v <= hi):
        raise mc.bad(key, f"{lo}~{hi} 사이 정수여야 합니다.")
    return v


def _scope(s: Session, d: dict, wo: PdWorkorder) -> dict:
    """프로젝트·호기·WBS: 본문에 있으면 그 값을 찾고 없으면 작업지시의 값을 쓴다."""
    pjt_seq, unit_seq, wbs_key = wo.pjt_seq, wo.unit_seq, wo.wbs_key
    if (no := mc.text(d, "pjt_no", maxlen=30)):
        p = s.scalars(select(PjProject).where(PjProject.pjt_no == no, PjProject.is_current == True)).first()  # noqa: E712
        if p is not None:
            pjt_seq = p.pjt_seq
    if (no := mc.text(d, "unit_no", maxlen=40)) and pjt_seq:
        u = s.scalars(select(PjUnit).where(PjUnit.pjt_seq == pjt_seq, PjUnit.unit_no == no)).first()
        if u is not None:
            unit_seq = u.unit_seq
    wk = mc.text(d, "wbs_key", maxlen=36)
    return {"pjt_seq": pjt_seq, "unit_seq": unit_seq, "wbs_key": wk or wbs_key}


def _workorder(s: Session, wo_no: str | None) -> PdWorkorder:
    wo = s.scalars(select(PdWorkorder).where(PdWorkorder.wo_no == wo_no)).first() if wo_no else None
    if wo is None:
        raise NotFound(f"작업지시를 찾을 수 없습니다: {wo_no}", code="wo_not_found")
    mark_mes_received(s, wo)  # MES가 이 작업지시로 검사·부적합을 보냈다: 보류됐던 IF-MES-02는 받은 것이다
    return wo


def _proc_seq(s: Session, d: dict, wo: PdWorkorder) -> int | None:
    cd = mc.text(d, "proc_cd", maxlen=10)
    if cd:
        p = s.scalars(select(PdProc).where(PdProc.proc_cd == cd)).first()
        if p is not None:
            return p.proc_seq
    return wo.proc_seq


# ---------------------------------------------------------------- 검사 (연동 키 검사번호)

def _insp_key(p) -> str | None:
    return p.get("insp_no") if isinstance(p, dict) else None


@if_endpoint(IF_NO, "/erp/mes/inspections", key_of=_insp_key)
def receive_inspection(req: InboundRequest):
    return handle_inspection(req.session, req.payload)


def handle_inspection(s: Session, payload) -> InboundResult:
    d = mc.body_dict(payload)
    insp_no = mc.text(d, "insp_no", required=True, maxlen=20)
    seq_no = mc.integer(d, "seq_no", required=True)
    items = d.get("items")
    if items is None:
        items = []
    if not isinstance(items, list):
        raise mc.bad("items", "목록이어야 합니다.")
    wo = _workorder(s, mc.text(d, "wo_no", required=True, maxlen=20))

    old = list(s.scalars(select(QcProcInsp).where(QcProcInsp.mes_insp_no == insp_no)))
    mark = s.scalars(select(QcProcInspSeq).where(QcProcInspSeq.mes_insp_no == insp_no)).first()
    # 줄이 없는 검사번호의 취소도 순번을 남기므로(`qc_proc_insp_seq`) 취소보다 늦게 온 더 작은 순번의 정정은 무시된다
    cur_seq = max([(r.mes_seq_no or 0) for r in old] + ([mark.mes_seq_no] if mark else [])) if (old or mark) else None
    body_grade = _grade(d, "sec_grade", 1, 4) or 0
    if cur_seq is not None and not accept_seq(cur_seq, seq_no):
        return InboundResult(skipped=1, if_key=insp_no, sec_grade=max(body_grade, wo.sec_grade or 0) or None)
    fail = code("6034", "불합격", session=s)
    was_fail = any(r.insp_judge == fail for r in old)
    pjt_before = {r.pjt_seq for r in old if r.pjt_seq}

    new_rows: list[QcProcInsp] = []
    if items:
        insp_date = mc.a_date(d, "insp_date", required=True)
        scope = _scope(s, d, wo)
        inspector_seq = None
        if (emp_no := mc.text(d, "inspector_emp_no", maxlen=20)):
            inspector_seq = s.scalars(select(HrEmp.emp_seq).where(HrEmp.emp_no == emp_no)).first()
        kind = _code_of(s, d, "insp_kind", "6031", default="공정검사")
        party = _code_of(s, d, "insp_party", "6032")
        witness = _code_of(s, d, "witness_kind", "6033")
        judge = _code_of(s, d, "judge", "6034", required=True)
        ncr_no = mc.text(d, "ncr_no", maxlen=20)
        ncr = s.scalars(select(QcNcr).where(QcNcr.ncr_no == ncr_no)).first() if ncr_no else None
        rev = mc.text(d, "repair_rev", maxlen=5)
        grade = max([body_grade] + [r.sec_grade or 0 for r in old]) or None
        origin = _grade(d, "data_origin", 1, 3)
        proc_seq = _proc_seq(s, d, wo)
        seen: set[str] = set()
        for i, it in enumerate(items):
            if not isinstance(it, dict):
                raise mc.bad(f"items[{i}]", "항목이 객체가 아닙니다.")
            cd = mc.text(it, "insp_item_cd", required=True, maxlen=10)
            if cd in seen:
                raise mc.bad(f"items[{i}].insp_item_cd", f"같은 검사번호에 검사항목 {cd}가 두 번 있습니다.")
            seen.add(cd)
            item = s.scalars(select(QcInspItem).where(QcInspItem.insp_item_cd == cd)).first()
            if item is None:
                raise mc.bad(f"items[{i}].insp_item_cd", f"없는 검사항목입니다: {cd}")
            new_rows.append(QcProcInsp(
                mes_insp_no=insp_no, insp_date=insp_date, wo_seq=wo.wo_seq, plan_seq=wo.plan_seq, proc_seq=proc_seq, insp_kind=kind,
                insp_item_seq=item.insp_item_seq, result_value=mc.text(it, "result_value", maxlen=50),
                item_judge=_code_of(s, it, "item_judge", "6034"), insp_judge=judge, insp_party=party, witness_kind=witness,
                inspector_name=mc.text(d, "inspector_name", maxlen=100), inspector_seq=inspector_seq,
                report_no=mc.text(d, "report_no", maxlen=40), repair_rev=rev, ncr_seq=ncr.ncr_seq if ncr else None,
                link_insp_no=mc.text(d, "link_insp_no", maxlen=20), sec_grade=grade, data_origin=origin, mes_seq_no=seq_no,
                recv_at=clock.now().replace(microsecond=0), biz_unit_seq=wo.biz_unit_seq, **scope))
    for r in old:
        s.delete(r)
    s.flush()  # 같은 검사번호의 옛 줄을 지운 뒤에 새 줄을 넣는다(고유 키 (회사, 검사번호, 검사항목))
    s.add_all(new_rows)
    if mark is None:
        s.add(QcProcInspSeq(mes_insp_no=insp_no, mes_seq_no=seq_no, is_canceled=not items))
    else:
        mark.mes_seq_no, mark.is_canceled = seq_no, not items
    s.flush()

    warnings: list[str] = []
    for nm in _blank_party_items(s, new_rows):
        warnings.append(f"검사항목 {nm}의 필수 검사주체가 둘 이상인데 검사주체가 비어 있어 공정검사 최종판정에 세지 않습니다. 검사주체를 보내십시오.")
    if items and not new_rows[0].proc_seq:
        warnings.append(f"검사 {insp_no}의 공정을 알 수 없습니다(작업지시에 공정이 없음). 공정검사 최종판정에 반영되지 않습니다.")
    pjts = pjt_before | {r.pjt_seq for r in new_rows if r.pjt_seq}
    now_fail = any(r.insp_judge == fail for r in new_rows)
    if was_fail or now_fail:  # 판정 불합격(또는 불합격이던 검사의 정정·취소)은 PMS에 즉시 알린다
        for pjt_seq in sorted(pjts):
            pms_quality.enqueue_quality(s, pjt_seq)
    return InboundResult(processed=1, warnings=warnings, if_key=insp_no, sec_grade=max(body_grade, wo.sec_grade or 0, *[r.sec_grade or 0 for r in old]) or None)


def _blank_party_items(s: Session, rows: list[QcProcInsp]) -> list[str]:
    """검사주체가 비어 온 줄 가운데 그 공정·검사항목의 필수 검사주체가 둘 이상이라 판정에 세지 못하는 줄의 검사항목 코드(7.6절)."""
    out: list[str] = []
    for r in rows:
        if r.insp_party is not None or r.proc_seq is None:
            continue
        n = s.scalar(select(func.count()).select_from(QcProcInspItem).where(
            QcProcInspItem.proc_seq == r.proc_seq, QcProcInspItem.insp_item_seq == r.insp_item_seq, QcProcInspItem.is_required == True))  # noqa: E712
        if n and n > 1:
            item = s.get(QcInspItem, r.insp_item_seq)
            out.append(item.insp_item_cd if item else str(r.insp_item_seq))
    return out


# ---------------------------------------------------------------- 부적합 (연동 키 부적합번호)

def _ncr_key(p) -> str | None:
    return p.get("ncr_no") if isinstance(p, dict) else None


@if_endpoint(IF_NO, "/erp/mes/ncrs", key_of=_ncr_key)
def receive_ncr(req: InboundRequest):
    return handle_ncr(req.session, req.payload)


def _find_lot(s: Session, lot_no: str | None, item_no: str | None, warnings: list[str]) -> int | None:
    if not lot_no:
        return None
    q = select(LgLot).where(LgLot.lot_no == lot_no)
    if item_no:
        item = s.scalars(select(DaItem).where(DaItem.item_no == item_no)).first()
        if item is None:
            warnings.append(f"품번 {item_no}를 찾을 수 없어 LotNo {lot_no}를 잇지 못했습니다.")
            return None
        q = q.where(LgLot.item_seq == item.item_seq)
    lots = list(s.scalars(q))
    if len(lots) == 1:
        return lots[0].lot_seq
    warnings.append(f"LotNo {lot_no}를 찾을 수 없어 Lot에 잇지 못했습니다." if not lots else
                    f"LotNo {lot_no}가 여러 품목에 있어 Lot에 잇지 못했습니다(품번 item_no를 함께 보내십시오).")
    return None


def _open_ncr_on_lot(s: Session, lot_seq: int, except_ncr_seq: int | None) -> bool:
    closed = code("6036", "종결", session=s)
    q = select(QcNcr.ncr_seq).where(QcNcr.lot_seq == lot_seq, (QcNcr.status.is_(None)) | (QcNcr.status != closed))
    if except_ncr_seq is not None:
        q = q.where(QcNcr.ncr_seq != except_ncr_seq)
    return s.scalars(q.limit(1)).first() is not None


def sync_lot_hold(s: Session, ncr: QcNcr, old_lot_seq: int | None) -> None:
    """7.11절: 자재 Lot이 대상인 미결 부적합은 Lot을 보류하고, 종결되면(다른 미결 부적합이 없을 때) 푼다."""
    closed = ncr.status == code("6036", "종결", session=s)
    if old_lot_seq and old_lot_seq != ncr.lot_seq and not _open_ncr_on_lot(s, old_lot_seq, ncr.ncr_seq):
        lg.set_lot_hold(s, old_lot_seq, False, f"{ncr.ncr_no} 대상 Lot 변경")
    if ncr.lot_seq:
        if not closed:
            lg.set_lot_hold(s, ncr.lot_seq, True, f"{ncr.ncr_no} 부적합 {code_name(ncr.status) or '미결'}")
        elif not _open_ncr_on_lot(s, ncr.lot_seq, ncr.ncr_seq):
            lg.set_lot_hold(s, ncr.lot_seq, False, f"{ncr.ncr_no} 종결")


def handle_ncr(s: Session, payload) -> InboundResult:
    d = mc.body_dict(payload)
    ncr_no = mc.text(d, "ncr_no", required=True, maxlen=20)
    seq_no = mc.integer(d, "seq_no", required=True)
    wo = _workorder(s, mc.text(d, "wo_no", required=True, maxlen=20))
    ncr = s.scalars(select(QcNcr).where(QcNcr.ncr_no == ncr_no)).first()
    if ncr is not None and not accept_seq(ncr.mes_seq_no, seq_no):
        return InboundResult(skipped=1, if_key=ncr_no, sec_grade=wo.sec_grade)

    warnings: list[str] = []
    status = _code_of(s, d, "status", "6036", required=True)
    disp = _code_of(s, d, "disp_kind", "6035")
    scope = _scope(s, d, wo)
    qty = mc.decimal(d, "qty")
    if qty is not None and qty < 0:
        raise mc.bad("qty", "수량은 0 이상이어야 합니다.")
    types = {}
    for key, model, col, cd_col in (("defect_type_cd", QcDefectType, "defect_type_seq", "defect_type_cd"),
                                    ("defect_cause_cd", QcDefectCause, "defect_cause_seq", "defect_cause_cd")):
        cd = mc.text(d, key, maxlen=10)
        row = s.scalars(select(model).where(getattr(model, cd_col) == cd)).first() if cd else None
        if cd and row is None:
            warnings.append(f"{key} {cd}를 찾을 수 없어 비워 둡니다.")
        types[col] = getattr(row, col) if row is not None else None
    lot_seq = _find_lot(s, mc.text(d, "lot_no", maxlen=40), mc.text(d, "item_no", maxlen=40), warnings)
    old_lot = None
    if ncr is None:
        ncr = QcNcr(ncr_no=ncr_no, disp_confirmed=False)
        s.add(ncr)
    else:
        old_lot = ncr.lot_seq
    ncr.issue_date = mc.a_date(d, "issue_date")
    ncr.wo_seq, ncr.proc_seq = wo.wo_seq, _proc_seq(s, d, wo)
    ncr.found_insp_no = mc.text(d, "found_insp_no", maxlen=20)
    ncr.target_desc = mc.text(d, "target_desc", maxlen=200)
    ncr.lot_seq = lot_seq
    ncr.content = mc.text(d, "content", maxlen=1000)
    ncr.defect_type_seq, ncr.defect_cause_seq = types["defect_type_seq"], types["defect_cause_seq"]
    ncr.disp_kind = disp
    ncr.disp_confirmed = mc.flag(d, "disp_confirmed")
    ncr.repair_rev = mc.text(d, "repair_rev", maxlen=5)
    ncr.qty = qty
    ncr.status = status
    ncr.closed_date = mc.a_date(d, "closed_date")
    ncr.close_kind = mc.text(d, "close_kind", maxlen=20)
    ncr.pjt_seq, ncr.unit_seq, ncr.wbs_key = scope["pjt_seq"], scope["unit_seq"], scope["wbs_key"]
    ncr.sec_grade = max(_grade(d, "sec_grade", 1, 4) or 0, ncr.sec_grade or 0) or None
    ncr.data_origin = _grade(d, "data_origin", 1, 3)
    ncr.biz_unit_seq = wo.biz_unit_seq
    ncr.mes_seq_no = seq_no
    ncr.recv_at = clock.now().replace(microsecond=0)
    s.flush()

    sync_lot_hold(s, ncr, old_lot)
    # 발견 검사번호의 검사 줄에 이 부적합을 잇는다(검사가 부적합보다 먼저 와 `ncr_seq`가 비어 있다)
    if ncr.found_insp_no:
        for r in s.scalars(select(QcProcInsp).where(QcProcInsp.mes_insp_no == ncr.found_insp_no, QcProcInsp.ncr_seq.is_(None))):
            r.ncr_seq = ncr.ncr_seq
    s.flush()
    pms_quality.enqueue_quality(s, ncr.pjt_seq)
    return InboundResult(processed=1, warnings=warnings, if_key=ncr_no, sec_grade=ncr.sec_grade or wo.sec_grade)
