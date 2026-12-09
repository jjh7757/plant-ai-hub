"""품질 기준정보를 MES로 내리는 IF-MES-01 본문과 쌓기 (ERP 04 9.1절, 연동 계약 4.3절, MES 01 9.2절).

송신 경로는 01의 `ifm/interfaces/master.py`가 등록했다. 저장 처리와 같은 트랜잭션에서 부른다. 모양은 `pd/interfaces/master.py`와 같다.

| 묶음 | 연동 키 | 행 단위 |
|---|---|---|
| `insp-items` | 검사항목코드 | 검사항목 하나 |
| `proc-insp-items` | 공정코드 | 공정 하나와 그 검사항목 목록 전부(`items`: 순서, 검사항목코드, 검사주체, 입회구분, 필수여부, 비고) |
| `defect-types` | 불량유형코드 | 불량유형 하나(관련 검사항목코드) |
| `defect-causes` | 불량원인코드 | 불량원인 하나 |

`enqueue_all(s, since)`는 매일 예약 `IF-MES-01.DAILY`(처리 함수는 아직 없다)에 얹을 자리다.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.codes import code_name

from ...ifm.interfaces.master import enqueue_master
from ...pd.interfaces.master import IF_NO, enqueue_deleted
from ...pd.models import PdProc
from ..models import QcDefectCause, QcDefectType, QcInspItem, QcProcInspItem


def _cv(cd: str | None) -> dict | None:
    return {"code": cd, "name": code_name(cd)} if cd else None


def _at(obj: Any) -> str | None:
    t = getattr(obj, "updated_at", None)
    return t.isoformat() if t else None


# ---------------------------------------------------------------- 본문 행

def insp_item_row(i: QcInspItem) -> dict:
    return {"insp_item_cd": i.insp_item_cd, "insp_item_name": i.insp_item_name, "is_incoming": bool(i.is_incoming),
            "is_process": bool(i.is_process), "is_final": bool(i.is_final), "method": i.method, "judge_kind": i.judge_kind,
            "std_value": i.std_value, "lower_limit": i.lower_limit, "upper_limit": i.upper_limit, "unit_name": i.unit_name,
            "use_yn": bool(i.use_yn), "changed_at": _at(i)}


def proc_insp_items_row(s: Session, proc: PdProc) -> dict:
    """공정 하나와 검사항목 목록 전부. 목록이 비어도 보낸다(받는 쪽이 그 공정의 검사항목을 모두 지운다)."""
    items = []
    last = proc.updated_at  # 공정 머리와 검사항목 줄들 가운데 가장 늦은 값
    q = select(QcProcInspItem).where(QcProcInspItem.proc_seq == proc.proc_seq).order_by(
        QcProcInspItem.sort_no, QcProcInspItem.insp_item_seq, QcProcInspItem.insp_party)
    for r in s.scalars(q):
        it = s.get(QcInspItem, r.insp_item_seq)
        items.append({"sort_no": r.sort_no, "insp_item_cd": it.insp_item_cd if it else None, "insp_party": _cv(r.insp_party),
                      "witness_kind": _cv(r.witness_kind), "is_required": bool(r.is_required), "remark": r.remark})
        if r.updated_at is not None and (last is None or r.updated_at > last):
            last = r.updated_at
    return {"proc_cd": proc.proc_cd, "items": items, "changed_at": last.isoformat() if last else None}


def defect_type_row(s: Session, d: QcDefectType) -> dict:
    it = s.get(QcInspItem, d.insp_item_seq) if d.insp_item_seq else None
    return {"defect_type_cd": d.defect_type_cd, "defect_type_name": d.defect_type_name,
            "insp_item_cd": it.insp_item_cd if it else None, "use_yn": bool(d.use_yn), "changed_at": _at(d)}


def defect_cause_row(d: QcDefectCause) -> dict:
    return {"defect_cause_cd": d.defect_cause_cd, "defect_cause_name": d.defect_cause_name, "use_yn": bool(d.use_yn),
            "changed_at": _at(d)}


# ---------------------------------------------------------------- 쌓기

def enqueue_insp_item(s: Session, i: QcInspItem) -> None:
    enqueue_master(IF_NO, "insp-items", i.insp_item_cd, insp_item_row(i), src=("qc_insp_item", i.insp_item_seq))


def enqueue_proc_insp_items(s: Session, proc: PdProc) -> None:
    enqueue_master(IF_NO, "proc-insp-items", proc.proc_cd, proc_insp_items_row(s, proc), src=("pd_proc", proc.proc_seq))


def enqueue_defect_type(s: Session, d: QcDefectType) -> None:
    enqueue_master(IF_NO, "defect-types", d.defect_type_cd, defect_type_row(s, d), src=("qc_defect_type", d.defect_type_seq))


def enqueue_defect_cause(s: Session, d: QcDefectCause) -> None:
    enqueue_master(IF_NO, "defect-causes", d.defect_cause_cd, defect_cause_row(d), src=("qc_defect_cause", d.defect_cause_seq))


def enqueue_deleted_insp_item(s: Session, i: QcInspItem) -> bool:
    return enqueue_deleted(s, "insp-items", i.insp_item_cd, {"insp_item_cd": i.insp_item_cd})


def enqueue_deleted_defect_type(s: Session, d: QcDefectType) -> bool:
    return enqueue_deleted(s, "defect-types", d.defect_type_cd, {"defect_type_cd": d.defect_type_cd})


def enqueue_deleted_defect_cause(s: Session, d: QcDefectCause) -> bool:
    return enqueue_deleted(s, "defect-causes", d.defect_cause_cd, {"defect_cause_cd": d.defect_cause_cd})


def _newer(obj: Any, since: datetime | None) -> bool:
    if since is None:
        return True
    t = getattr(obj, "updated_at", None)
    return t is not None and t >= since


def enqueue_all(s: Session, since: datetime | None = None) -> int:
    """04 품질 묶음 넷을 쌓는다. `since`가 있으면 그 뒤에 바뀐 행만, 없으면 전체. 쌓은 건수."""
    n = 0
    for i in s.scalars(select(QcInspItem).order_by(QcInspItem.insp_item_cd)):
        if _newer(i, since):
            enqueue_insp_item(s, i)
            n += 1
    for proc in s.scalars(select(PdProc).order_by(PdProc.proc_cd)):
        rows = list(s.scalars(select(QcProcInspItem).where(QcProcInspItem.proc_seq == proc.proc_seq)))
        if since is None and rows or any(_newer(r, since) for r in rows):
            enqueue_proc_insp_items(s, proc)
            n += 1
    for d in s.scalars(select(QcDefectType).order_by(QcDefectType.defect_type_cd)):
        if _newer(d, since):
            enqueue_defect_type(s, d)
            n += 1
    for d in s.scalars(select(QcDefectCause).order_by(QcDefectCause.defect_cause_cd)):
        if _newer(d, since):
            enqueue_defect_cause(s, d)
            n += 1
    return n
