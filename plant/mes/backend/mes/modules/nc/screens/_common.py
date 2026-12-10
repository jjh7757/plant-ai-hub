"""05 부적합 화면(05-10~05-12)이 함께 쓰는 도우미 — 조회조건 거르기, 문서 열기와 쓰기 검사, 목록 행.

- 공장 조건·데이터 권한은 01 기준정보 화면의 것(8.3절). 목록 행은 등급으로 거르지 않는다(8.3절). **쓰기(저장·삭제·처리 버튼)는 문서 공장이 쓰기 공장이고
  문서 등급이 열람 상한 이하여야 한다**(`load_doc(..., write=True)`). 보고서 출력은 `print_api`가 등급을 본다.
- 처리하는 사람: `actor_of_screen(ctx)`. 기능 권한(`NC.*`)은 처리(`ncr_services`)가 본다.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import or_, select

from plant_common.errors import NotFound
from plant_common.screen import F, ScreenContext

from ...md.models import MdItem, MdProc
from ...qi.common import Actor, actor_of_screen
from ...qi.screens._common import plant_cond
from ...qi.screens._flow_common import cond_plant, need_grade, read_plant, write_plant
from ...wo.models import WoPlan, WoWorkorder
from ..common import NcReject, cd, today
from ..models import NcNcr, NcNcrTarget

__all__ = ["actor", "load_doc", "filter_ncrs", "list_row", "LIST_COLS", "report_url", "wo_by_no"]

LIST_COLS = [
    F("ncr_seq", "부적합", "int", hidden=True),
    F("ncr_no", "부적합번호", readonly=True, width=110),
    F("issue_date", "발행일", "date", readonly=True, width=85),
    F("target_text", "대상", readonly=True, width=170),
    F("status", "상태", "code", major="6036", readonly=True, width=65),
    F("detail_step", "세부 진행", "code", major="5515", readonly=True, width=85),
    F("disp_kind", "처리유형", "code", major="6035", readonly=True, width=60),
]


def actor(ctx: ScreenContext) -> Actor:
    return actor_of_screen(ctx)


def report_url(ncr_seq: int) -> str:
    return f"/api/v1/mes/nc/reports/{ncr_seq}/print"


def load_doc(ctx: ScreenContext, key: dict | None, *, write: bool = False) -> NcNcr:
    """키의 부적합. 읽기 공장이 아니면 403. `write`면 쓰기 공장·등급(열람 상한)도 본다."""
    k = (key or {}).get("ncr_seq")
    n = ctx.session.get(NcNcr, int(k)) if k not in (None, "") else None
    if n is None:
        raise NotFound("부적합을 먼저 고르십시오.")
    read_plant(ctx, n.plant_seq)
    if write:
        write_plant(ctx, n.plant_seq)
        need_grade(ctx, n.sec_grade, "이 부적합")
    return n


def wo_by_no(ctx: ScreenContext, wo_no: Any, field: str) -> WoWorkorder | None:
    if wo_no in (None, ""):
        return None
    w = ctx.session.scalars(select(WoWorkorder).where(WoWorkorder.erp_wo_no == str(wo_no).strip())).first()
    if w is None:
        raise NcReject("bad_value", f"없는 작업지시입니다: {wo_no}", {"field": field})
    write_plant(ctx, w.plant_seq)
    return w


def _d(v: Any) -> date:
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def _truth(v: Any) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true", "y", "yes", "on")


def filter_ncrs(ctx: ScreenContext, cond: dict) -> list[NcNcr]:
    """조회조건(5.18·5.19절)으로 거른 부적합(발행일 최근 순, 초안 먼저, 1000건까지)."""
    from ..jobs.watch import aged_ncrs
    from ...qi.models import QiInsp

    s = ctx.session
    plants = cond_plant(ctx, cond)
    q = select(NcNcr).where(NcNcr.plant_seq.in_(plants))
    if cond.get("issue_date_from"):
        q = q.where(NcNcr.issue_date >= _d(cond["issue_date_from"]))
    if cond.get("issue_date_to"):
        q = q.where(NcNcr.issue_date <= _d(cond["issue_date_to"]))
    for k in ("pjt_no", "unit_no", "ncr_no"):
        if cond.get(k):
            q = q.where(getattr(NcNcr, k) == str(cond[k]).strip())
    for k in ("status", "detail_step", "disp_kind"):
        if cond.get(k):
            q = q.where(getattr(NcNcr, k) == cond[k])
    for k in ("defect_type_seq", "defect_cause_seq"):
        if cond.get(k):
            q = q.where(getattr(NcNcr, k) == int(cond[k]))
    if cond.get("wo_no"):
        w = s.scalars(select(WoWorkorder).where(WoWorkorder.erp_wo_no == str(cond["wo_no"]).strip())).first()
        q = q.where(or_(NcNcr.wo_seq == (w.wo_seq if w else -1), NcNcr.found_wo_seq == (w.wo_seq if w else -1), NcNcr.rework_wo_seq == (w.wo_seq if w else -1)))
    if cond.get("plan_no"):
        p = s.scalars(select(WoPlan).where(WoPlan.erp_plan_no == str(cond["plan_no"]).strip())).first()
        q = q.where(NcNcr.wo_seq.in_(select(WoWorkorder.wo_seq).where(WoWorkorder.plan_seq == (p.plan_seq if p else -1))))
    if cond.get("item_no"):
        it = s.scalars(select(MdItem).where(MdItem.item_no == str(cond["item_no"]).strip())).first()
        q = q.where(NcNcr.wo_seq.in_(select(WoWorkorder.wo_seq).where(WoWorkorder.item_seq == (it.item_seq if it else -1))))
    if cond.get("found_insp_no"):
        i = s.scalars(select(QiInsp).where(QiInsp.insp_no == str(cond["found_insp_no"]).strip())).first()
        q = q.where(NcNcr.found_insp_seq == (i.insp_seq if i else -1))
    if cond.get("stamp_no"):
        from ...wd.models import WdWeld, WdWeldPass, WdWelder

        welders = select(WdWelder.welder_seq).where(WdWelder.stamp_no == str(cond["stamp_no"]).strip())
        joints = select(WdWeld.joint_seq).join(WdWeldPass, WdWeldPass.weld_seq == WdWeld.weld_seq).where(WdWeldPass.welder_seq.in_(welders))
        q = q.where(NcNcr.ncr_seq.in_(select(NcNcrTarget.ncr_seq).where(NcNcrTarget.joint_seq.in_(joints))))
    if _truth(cond.get("open_only")):
        q = q.where(NcNcr.detail_step != cd("5515", "종결", s))
    if _truth(cond.get("my_decide")):
        q = q.where(NcNcr.detail_step == cd("5515", "결정대기", s), NcNcr.ncr_no.is_not(None))
    rows = list(s.scalars(q.order_by(NcNcr.issue_date.desc(), NcNcr.ncr_seq.desc()).limit(1000)))
    if _truth(cond.get("aged_only")):
        aged = {n.ncr_seq for n in aged_ncrs(today(), s)}
        rows = [n for n in rows if n.ncr_seq in aged]
    return rows


def list_row(n: NcNcr, s) -> dict:
    return {"ncr_seq": n.ncr_seq, "ncr_no": n.ncr_no, "issue_date": n.issue_date, "target_text": n.target_text, "status": n.status,
            "detail_step": n.detail_step, "disp_kind": n.disp_kind}


def proc_cd(proc_seq: int | None, s) -> str | None:
    p = s.get(MdProc, proc_seq) if proc_seq else None
    return p.proc_cd if p else None


def base_cond() -> list:
    """조회조건 첫 칸 공장★(개요 3.1절)과 발행일 기간."""
    return [plant_cond(), F("issue_date_from", "발행일", "date"), F("issue_date_to", "발행일", "date")]
