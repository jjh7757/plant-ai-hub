"""03 실적 송신 쌓기 (MES 03 7.18절, 9.3~9.6절). 원천 저장과 같은 트랜잭션에서 01 `if_enqueue`로 쌓는다.

같은 (인터페이스, 연동 키)의 아직 성공하지 않은 옛 건은 01이 취소하고 새 건이 지금 값 전체를 싣는다. 한 실행 안의 송신 순서는 01이
IF-MES-03 → 04 → 06 → 05로 지킨다.

ERP에 받는 쪽이 아직 없어 JSON 키는 03 9.3~9.6절의 키(= 6절 컬럼 이름, ERP 04 6.3절 `pd_work_result`·`pd_work_labor`·`pd_mat_input`의
컬럼과 같은 이름)로 정했다. 모양은 IF-MES-05 자재 식별 확인(`연동-요청.md` 16번)을 본떴다: 번호·`seq_no`는 그대로, **수량·공수는 문자열**
(뒤 0을 뗀 10진), 시각은 초 단위 ISO(`2027-01-16T17:20:00`), 날짜는 `YYYY-MM-DD`, 코드는 이름(종료구분 `정상`, 구분 `대상`), 참·거짓은 JSON bool.

| 인터페이스 | 주소 | 연동 키 | 키 |
|---|---|---|---|
| IF-MES-03 | `work-results` | 실적번호 | `result_no`, `seq_no`, `is_canceled`, `wo_no`, `proc_cd`, `wc_cd`, `work_date`, `prod_qty`, `good_qty`, `bad_qty`, `defect_type_cd`, `lot_no`, `rep_emp_no`, `start_at`, `end_at`, `work_min`, `worker_cnt`, `labor_hr`, `is_proc_done`, `close_kind` |
| IF-MES-04 | `labor` | `{실적번호}|{사번}` | `result_no`, `wo_no`, `emp_no`, `work_min`, `worker_cnt`, `labor_hr`, `result_seq_no` |
| IF-MES-05 생산입고 대상 | `prod-in-targets` | 실적번호 | `result_no`, `seq_no`, `target_kind`, `wo_no`, `item_no`, `good_qty`, `lot_no`, `pjt_no`, `unit_no`, `proc_done_at` |
| IF-MES-06 | `material-inputs` | `{실적번호}|{자재 품번}|{LotNo}` | `result_no`, `seq_no`, `wo_no`, `item_no`, `lot_no`, `input_qty`, `unit_cd`, `heat_no`, `ref_text` |
"""

from __future__ import annotations

from collections import OrderedDict
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..ifm.models import IfOutbox
from ..ifm.services import if_enqueue, if_next_seq
from ..md.models import MdDefectType, MdItem, MdProc, MdWorker, MdWorkcenter
from ..mt.models import MtIdtag, MtInput, MtPiece
from ..sy import services as _sy
from ..wo.models import WoWorkorder
from .models import PpResult, PpResultWorker

IF_RESULT, IF_LABOR, IF_IN, IF_INPUT = "IF-MES-03", "IF-MES-04", "IF-MES-05", "IF-MES-06"


def num(v) -> str | None:
    """수량·공수 → 문자열(뒤 0을 뗀 10진). None은 None."""
    if v is None:
        return None
    t = format(Decimal(v), "f")
    if "." in t:
        t = t.rstrip("0").rstrip(".")
    return t or "0"


def iso(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.replace(microsecond=0).isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return str(v)


def _wo_no(s: Session, wo_seq: int) -> str | None:
    w = s.get(WoWorkorder, wo_seq)
    return w.erp_wo_no if w else None


def result_payload(s: Session, r: PpResult, *, canceled: bool = False) -> dict:
    """IF-MES-03 본문(9.3절). `seq_no`는 `if_enqueue`가 더한다."""
    proc, wc = s.get(MdProc, r.proc_seq), s.get(MdWorkcenter, r.wc_seq)
    rep = s.get(MdWorker, r.rep_worker_seq) if r.rep_worker_seq else None
    dt = s.get(MdDefectType, r.defect_type_seq) if r.defect_type_seq else None
    return {"result_no": r.result_no, "is_canceled": bool(canceled), "wo_no": _wo_no(s, r.wo_seq), "proc_cd": proc.proc_cd if proc else None,
            "wc_cd": wc.wc_cd if wc else None, "work_date": iso(r.work_date), "prod_qty": num(r.prod_qty), "good_qty": num(r.good_qty),
            "bad_qty": num(r.bad_qty), "defect_type_cd": dt.defect_type_cd if dt else None, "lot_no": r.lot_no,
            "rep_emp_no": rep.emp_no if rep else None, "start_at": iso(r.start_at), "end_at": iso(r.end_at), "work_min": int(r.work_min or 0),
            "worker_cnt": int(r.worker_cnt or 0), "labor_hr": num(r.labor_hr), "is_proc_done": bool(r.is_proc_done),
            "close_kind": _sy.code_name(r.close_kind, session=s) if r.close_kind else None}


def enqueue_result(s: Session, r: PpResult, *, canceled: bool = False) -> int:
    """IF-MES-03을 쌓고 통지 순번을 실적(`seq_no`)에 남긴다. 종료 = 순번 1, 정정·취소 = +1(7.18절)."""
    seq = if_next_seq(IF_RESULT, r.result_no, session=s)
    r.seq_no = seq
    if_enqueue(IF_RESULT, r.result_no, result_payload(s, r, canceled=canceled), "pp_result", r.result_seq, r.sec_grade, seq_no=seq, session=s)
    return seq


def labor_by_person(s: Session, r: PpResult) -> "OrderedDict[int, int]":
    """사람별 작업시간(분) — 같은 사람의 여러 행은 합친다(6.2절). 들어온 순서."""
    out: OrderedDict[int, int] = OrderedDict()
    for w in s.scalars(select(PpResultWorker).where(PpResultWorker.result_seq == r.result_seq).order_by(PpResultWorker.from_at, PpResultWorker.serl)):
        out[w.worker_seq] = out.get(w.worker_seq, 0) + int(w.work_min or 0)
    return out


def enqueue_labor(s: Session, r: PpResult, *, zero_workers: set[int] | None = None) -> int:
    """IF-MES-04: 실적 × 사람마다 한 건(9.4절). 정정으로 빠진 사람은 같은 키로 작업시간 0·공수 0(7.8절). 쌓은 건수."""
    n = 0
    persons = labor_by_person(s, r)
    for ws in sorted(zero_workers or set()):
        persons.setdefault(ws, 0)
    wo_no = _wo_no(s, r.wo_seq)
    for ws, wm in persons.items():
        w = s.get(MdWorker, ws)
        emp = w.emp_no if w else str(ws)
        removed = zero_workers is not None and ws in zero_workers and wm == 0
        body = {"result_no": r.result_no, "wo_no": wo_no, "emp_no": emp, "work_min": 0 if removed else wm, "worker_cnt": int(r.worker_cnt or 0),
                "labor_hr": num((Decimal(wm) / 60).quantize(Decimal("0.00001")) if not removed else Decimal(0)), "result_seq_no": r.seq_no}
        if_enqueue(IF_LABOR, f"{r.result_no}|{emp}", body, "pp_result", r.result_seq, r.sec_grade, session=s)
        n += 1
    return n


def _input_key(result_no: str, item_no: str, lot_no: str) -> str:
    return f"{result_no}|{item_no}|{lot_no}"


def input_payload(s: Session, r: PpResult, item_seq: int, lot_no: str) -> tuple[str, dict]:
    """IF-MES-06 한 키(실적 + 자재 + Lot)의 지금 값: `투입` 상태 수량 합(없으면 0), 식별표·피스 번호 참고 글(9.6절)."""
    item = s.get(MdItem, item_seq)
    item_no = item.item_no if item else str(item_seq)
    live = _live_cd(s)
    rows = list(s.scalars(select(MtInput).where(MtInput.result_seq == r.result_seq, MtInput.item_seq == item_seq, MtInput.lot_no == lot_no)
                          .order_by(MtInput.input_seq)))
    act = [x for x in rows if x.status == live]
    total = sum((x.qty for x in act), Decimal("0"))
    refs: list[str] = []
    for x in act:
        if x.piece_seq:
            p = s.get(MtPiece, x.piece_seq)
            refs.append(p.piece_no if p else str(x.piece_seq))
        elif x.tag_seq:
            t = s.get(MtIdtag, x.tag_seq)
            refs.append(t.tag_no if t else str(x.tag_seq))
        else:
            refs.append(x.lot_no)
    heat = next((x.heat_no for x in rows if x.heat_no), None)
    unit = rows[0].unit_cd if rows else (item.base_unit_cd if item else None)
    body = {"result_no": r.result_no, "wo_no": _wo_no(s, r.wo_seq), "item_no": item_no, "lot_no": lot_no, "input_qty": num(total),
            "unit_cd": unit, "heat_no": heat, "ref_text": ", ".join(dict.fromkeys(refs))[:200] or None}
    return _input_key(r.result_no, item_no, lot_no), body


def _live_cd(s: Session) -> str:
    return _sy.code("3516", "투입", session=s)


def was_sent(s: Session, if_no: str, key: str) -> bool:
    return s.scalar(select(IfOutbox.outbox_seq).where(IfOutbox.if_no == if_no, IfOutbox.if_key == key[:100])) is not None


def enqueue_input_key(s: Session, r: PpResult, item_seq: int, lot_no: str, *, only_if_live_or_sent: bool = True) -> int | None:
    """IF-MES-06 한 키를 지금 합으로 쌓는다. 합이 0이고 보낸 적이 없는 키는 쌓지 않는다. 통지 순번(쌓지 않으면 None)."""
    key, body = input_payload(s, r, item_seq, lot_no)
    if only_if_live_or_sent and Decimal(body["input_qty"]) == 0 and not was_sent(s, IF_INPUT, key):
        return None
    seq = if_next_seq(IF_INPUT, key, session=s)
    if_enqueue(IF_INPUT, key, body, "pp_result", r.result_seq, r.sec_grade, seq_no=seq, session=s)
    return seq


def enqueue_inputs_of_result(s: Session, r: PpResult) -> int:
    """실적 종료 때 그 실적의 (자재, LotNo)마다 IF-MES-06(7.18절). 투입이 없거나 모두 취소된(보낸 적 없는) 키는 보내지 않는다. 쌓은 건수."""
    keys = list(dict.fromkeys((x.item_seq, x.lot_no) for x in s.scalars(
        select(MtInput).where(MtInput.result_seq == r.result_seq).order_by(MtInput.input_seq))))
    return sum(1 for item_seq, lot_no in keys if enqueue_input_key(s, r, item_seq, lot_no) is not None)


def prod_target_payload(s: Session, r: PpResult, kind: str) -> dict:
    """IF-MES-05 생산입고 대상 본문(9.5절). `kind` = `대상`·`대상취소`."""
    item = s.get(MdItem, r.item_seq)
    return {"result_no": r.result_no, "target_kind": kind, "wo_no": _wo_no(s, r.wo_seq), "item_no": item.item_no if item else None,
            "good_qty": num(r.good_qty), "lot_no": r.lot_no, "pjt_no": r.pjt_no, "unit_no": r.unit_no, "proc_done_at": iso(r.end_at)}


def enqueue_prod_target(s: Session, r: PpResult, kind: str) -> int:
    """IF-MES-05 생산입고 대상(키 실적번호, 주소 `prod-in-targets`). 순번을 실적의 `in_target_seq_no`에 남긴다."""
    seq = if_next_seq(IF_IN, r.result_no, session=s)
    if_enqueue(IF_IN, r.result_no, prod_target_payload(s, r, kind), "pp_result", r.result_seq, r.sec_grade, path="prod-in-targets",
               seq_no=seq, session=s)
    r.in_target_seq_no = seq
    return seq


def outbox_rows(s: Session, r: PpResult) -> list[dict]:
    """그 실적이 쌓은 송신(03-01 [송신] 탭·P03-11): 인터페이스, 연동키, 순번, 상태, 시도횟수, 마지막오류, 완료일시."""
    rows = s.scalars(select(IfOutbox).where(IfOutbox.src_table == "pp_result", IfOutbox.src_seq == r.result_seq).order_by(IfOutbox.outbox_seq))
    return [{"outbox_seq": o.outbox_seq, "if_no": o.if_no, "if_key": o.if_key, "seq_no": o.seq_no, "state": o.state,
             "state_name": _sy.code_name(o.state, session=s), "try_count": o.try_count, "last_error": o.last_error,
             "done_at": o.done_at} for o in rows]


def send_state(s: Session, r: PpResult) -> str | None:
    """IF-MES-03 마지막 건의 상태 이름(성공·대기·실패…). 보낸 적 없으면 None."""
    o = s.scalars(select(IfOutbox).where(IfOutbox.if_no == IF_RESULT, IfOutbox.if_key == r.result_no).order_by(IfOutbox.outbox_seq.desc())).first()
    return _sy.code_name(o.state, session=s) if o else None
