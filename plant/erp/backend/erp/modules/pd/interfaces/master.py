"""생산 기준정보를 MES로 내리는 IF-MES-01 본문과 쌓기 (ERP 04 9.1절, 연동 계약 4.3절, MES 01 9.2절).

송신 경로(`/if/v1/mes/master/{묶음}`)는 01의 `ifm/interfaces/master.py`가 이미 등록했다. 여기는 묶음마다 본문 행을 만들고 대기열에 쌓는다.
저장 처리와 같은 트랜잭션에서 부른다(`enqueue_master`, 같은 연동 키의 아직 안 보낸 옛 건은 01이 취소한다).

| 묶음 | 연동 키 | 행 단위 |
|---|---|---|
| `processes` | 공정코드 | 공정 하나 |
| `routings` | `유형코드-차수` | 유형·차수 하나와 그 순서 목록 전부(`steps`) |
| `item-routings` | `품번:유형코드-차수` | 품목 × 유형·차수 |
| `workcenters` | 워크센터코드 | 워크센터 하나(사업단위코드 포함) |
| `item-proc-wcs` | `품번:유형코드-차수:순서:워크센터코드` | 제품별공정별워크센터 한 줄 |

지운 행은 한 번이라도 보낸 적이 있을 때만 `deleted: true`로 보낸다(01 9.1절). 모든 행에 `changed_at`(원천 `updated_at`)을 싣는다.
코드값은 `{code, name}`으로 싣는다(01의 다른 묶음과 같다).

매일 예약 작업 `IF-MES-01.DAILY`(01 `sy/seed/s180_jobs.py`에 일정만 있고 처리 함수는 아직 없다)가 만들어지면 `enqueue_all(s, since)`를 그 안에서
부르면 된다(04의 다섯 묶음을 차분으로 쌓는다. `since`가 없으면 전체).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code_name

from ...da.models import DaBizUnit, DaCust, DaDept, DaItem, DaWh
from ...hr.org_sync import was_sent
from ...ifm.interfaces.master import enqueue_master
from ..models import PdItemProcWc, PdItemRouting, PdProc, PdRoutingStep, PdRoutingType, PdWorkcenter

IF_NO = "IF-MES-01"


def _cv(cd: str | None) -> dict | None:
    return {"code": cd, "name": code_name(cd)} if cd else None


def _at(obj: Any) -> str | None:
    t = getattr(obj, "updated_at", None)
    return t.isoformat() if t else None


def routing_key(r: PdRoutingType) -> str:
    return f"{r.routing_cd}-{r.routing_rev}"


# ---------------------------------------------------------------- 본문 행

def proc_row(p: PdProc) -> dict:
    return {"proc_cd": p.proc_cd, "proc_name": p.proc_name, "proc_abbr": p.proc_abbr, "is_proc_insp": bool(p.is_proc_insp),
            "is_last_default": bool(p.is_last_default), "sort_no": p.sort_no, "remark": p.remark, "use_yn": bool(p.use_yn),
            "changed_at": _at(p)}


def routing_row(s: Session, r: PdRoutingType) -> dict:
    """유형·차수 하나와 순서 목록 전부(받는 쪽이 목록에서 빠진 순서를 지운다)."""
    steps = []
    changed = r.updated_at
    for st in s.scalars(select(PdRoutingStep).where(PdRoutingStep.routing_seq == r.routing_seq).order_by(PdRoutingStep.step_no)):
        # 순서 줄만 바뀐 저장도 새 changed_at으로 나가게 머리와 순서 줄 가운데 가장 늦은 값을 싣는다
        if st.updated_at is not None and (changed is None or st.updated_at > changed):
            changed = st.updated_at
        proc = s.get(PdProc, st.proc_seq)
        steps.append({"step_no": st.step_no, "proc_cd": proc.proc_cd if proc else None, "is_last": bool(st.is_last),
                      "remark": st.remark})
    return {"routing_cd": r.routing_cd, "routing_name": r.routing_name, "routing_rev": r.routing_rev, "rev_name": r.rev_name,
            "use_yn": bool(r.use_yn), "steps": steps, "changed_at": changed.isoformat() if changed else None}


def _item_no(s: Session, item_seq: int) -> str | None:
    it = s.get(DaItem, item_seq)
    return it.item_no if it else None


def item_routing_row(s: Session, ir: PdItemRouting) -> dict:
    r = s.get(PdRoutingType, ir.routing_seq)
    return {"item_no": _item_no(s, ir.item_seq), "routing_cd": r.routing_cd if r else None,
            "routing_rev": r.routing_rev if r else None, "is_default": bool(ir.is_default), "changed_at": _at(ir)}


def workcenter_row(s: Session, w: PdWorkcenter) -> dict:
    bu = s.get(DaBizUnit, w.biz_unit_seq) if w.biz_unit_seq else None
    dept = s.get(DaDept, w.prod_dept_seq) if w.prod_dept_seq else None
    cust = s.get(DaCust, w.os_cust_seq) if w.os_cust_seq else None
    wh = s.get(DaWh, w.field_wh_seq) if w.field_wh_seq else None
    return {"wc_cd": w.wc_cd, "wc_name": w.wc_name, "wc_kind": _cv(w.wc_kind), "biz_unit_cd": bu.biz_unit_cd if bu else None,
            "prod_dept_cd": dept.dept_cd if dept else None, "os_cust_cd": cust.cust_cd if cust else None,
            "field_wh_cd": wh.wh_cd if wh else None, "day_capa_min": w.day_capa_min, "use_yn": bool(w.use_yn),
            "changed_at": _at(w)}


def item_proc_wc_key(s: Session, row: PdItemProcWc) -> str:
    r = s.get(PdRoutingType, row.routing_seq)
    w = s.get(PdWorkcenter, row.wc_seq)
    return f"{_item_no(s, row.item_seq)}:{routing_key(r) if r else row.routing_seq}:{row.step_no}:{w.wc_cd if w else row.wc_seq}"


def item_proc_wc_row(s: Session, row: PdItemProcWc) -> dict:
    r = s.get(PdRoutingType, row.routing_seq)
    w = s.get(PdWorkcenter, row.wc_seq)
    return {"item_no": _item_no(s, row.item_seq), "routing_cd": r.routing_cd if r else None,
            "routing_rev": r.routing_rev if r else None, "step_no": row.step_no, "wc_cd": w.wc_cd if w else None,
            "is_default": bool(row.is_default), "proc_item_name": row.proc_item_name, "proc_item_no": row.proc_item_no,
            "std_time_min": row.std_time_min, "changed_at": _at(row)}


# ---------------------------------------------------------------- 쌓기 (저장 처리가 같은 트랜잭션에서 부른다)

def enqueue_proc(s: Session, p: PdProc) -> None:
    enqueue_master(IF_NO, "processes", p.proc_cd, proc_row(p), src=("pd_proc", p.proc_seq))


def enqueue_routing(s: Session, r: PdRoutingType) -> None:
    enqueue_master(IF_NO, "routings", routing_key(r), routing_row(s, r), src=("pd_routing_type", r.routing_seq))


def enqueue_item_routing(s: Session, ir: PdItemRouting) -> None:
    r = s.get(PdRoutingType, ir.routing_seq)
    key = f"{_item_no(s, ir.item_seq)}:{routing_key(r)}"
    enqueue_master(IF_NO, "item-routings", key, item_routing_row(s, ir), src=("pd_item_routing", ir.item_routing_seq))


def enqueue_workcenter(s: Session, w: PdWorkcenter) -> None:
    enqueue_master(IF_NO, "workcenters", w.wc_cd, workcenter_row(s, w), src=("pd_workcenter", w.wc_seq))


def enqueue_item_proc_wc(s: Session, row: PdItemProcWc) -> None:
    enqueue_master(IF_NO, "item-proc-wcs", item_proc_wc_key(s, row), item_proc_wc_row(s, row),
                   src=("pd_item_proc_wc", row.item_proc_wc_seq))


def enqueue_deleted(s: Session, bundle: str, key: str, row: dict, *, src: tuple[str, int] | None = None) -> bool:
    """지운 행. 그 키로 한 번이라도 보낸 적이 있을 때만 `deleted: true`를 쌓는다(01 9.1절). 쌓았으면 참."""
    if not was_sent(s, IF_NO, f"{bundle}:{key}"):
        return False
    enqueue_master(IF_NO, bundle, key, {**row, "deleted": True, "changed_at": clock.now().isoformat()}, src=src)
    return True


def enqueue_deleted_item_routing(s: Session, ir: PdItemRouting) -> bool:
    r = s.get(PdRoutingType, ir.routing_seq)
    no = _item_no(s, ir.item_seq)
    return enqueue_deleted(s, "item-routings", f"{no}:{routing_key(r)}",
                           {"item_no": no, "routing_cd": r.routing_cd, "routing_rev": r.routing_rev})


def enqueue_deleted_item_proc_wc(s: Session, row: PdItemProcWc) -> bool:
    r = s.get(PdRoutingType, row.routing_seq)
    w = s.get(PdWorkcenter, row.wc_seq)
    return enqueue_deleted(s, "item-proc-wcs", item_proc_wc_key(s, row),
                           {"item_no": _item_no(s, row.item_seq), "routing_cd": r.routing_cd, "routing_rev": r.routing_rev,
                            "step_no": row.step_no, "wc_cd": w.wc_cd})


# ---------------------------------------------------------------- 매일 예약(IF-MES-01.DAILY)에 얹을 묶음

def _newer(obj: Any, since: datetime | None) -> bool:
    if since is None:
        return True
    t = getattr(obj, "updated_at", None)
    return t is not None and t >= since


def enqueue_all(s: Session, since: datetime | None = None) -> int:
    """04 생산 묶음 다섯을 쌓는다. `since`가 있으면 그 뒤에 바뀐 행만(차분), 없으면 전체(전체재전송). 쌓은 건수."""
    n = 0
    for p in s.scalars(select(PdProc).order_by(PdProc.proc_cd)):
        if _newer(p, since):
            enqueue_proc(s, p)
            n += 1
    for r in s.scalars(select(PdRoutingType).order_by(PdRoutingType.routing_cd, PdRoutingType.routing_rev)):
        steps = list(s.scalars(select(PdRoutingStep).where(PdRoutingStep.routing_seq == r.routing_seq)))
        if _newer(r, since) or any(_newer(st, since) for st in steps):
            enqueue_routing(s, r)
            n += 1
    for ir in s.scalars(select(PdItemRouting).order_by(PdItemRouting.item_routing_seq)):
        if _newer(ir, since):
            enqueue_item_routing(s, ir)
            n += 1
    for w in s.scalars(select(PdWorkcenter).order_by(PdWorkcenter.wc_cd)):
        if _newer(w, since):
            enqueue_workcenter(s, w)
            n += 1
    for row in s.scalars(select(PdItemProcWc).order_by(PdItemProcWc.item_proc_wc_seq)):
        if _newer(row, since):
            enqueue_item_proc_wc(s, row)
            n += 1
    return n
