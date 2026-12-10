"""05 검사 기록 화면(05-06~05-09·05-17)이 함께 쓰는 도우미 — 조회조건 거르기, 목록 행, 작업지시·요청·활동 찾기, 처리 버튼의 공통 동작.

- 공장 조건·데이터 권한은 01 기준정보 화면의 것(8.3절). 행은 등급으로 거르지 않는다(8.3절). 성적서 출력은 등급 검사(`print_api`).
- 처리하는 사람: `actor_of_screen(ctx)`(관리 화면 `ctx.user`). 기능 권한은 처리(`insp_services` 등)가 본다.
- 성적서 [성적서]: `open_url` = `/api/v1/mes/qi/reports/{insp_seq}/print`(05-17, 9.3절 `reports`).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select

from plant_common.errors import FieldError, Invalid, NotFound
from plant_common.screen import F, ScreenContext

from ...md.models import MdProc
from ...wo.models import WoPlan, WoWorkorder
from .. import insp_services as ins
from ..common import actor_of_screen, cd, nm, worker_name
from ..models import QiInsp, QiItp, QiItpAct, QiReq
from ._common import plant_cond
from ._flow_common import cond_plant, need_grade, write_plant

__all__ = ["base_cond", "filter_insps", "list_row", "wo_by_no", "act_by_no", "req_by_no", "load_doc", "report_url", "actor", "LIST_COLS"]

LIST_COLS = [
    F("insp_seq", "검사", "int", hidden=True),
    F("insp_no", "검사번호", readonly=True, width=110),
    F("insp_date", "검사일", "date", readonly=True, width=85),
    F("wo_no", "작업지시", readonly=True, width=100),
    F("proc_cd", "공정", readonly=True, width=50),
    F("insp_form", "검사형태", "code", major="5512", readonly=True, width=70),
    F("mode", "검사방식", "code", major="5511", readonly=True, width=60),
    F("stage", "검사시점", "code", major="5510", readonly=True, width=60),
    F("insp_party", "검사주체", "code", major="6032", readonly=True, width=70),
    F("judge", "판정", "code", major="6034", readonly=True, width=55),
    F("status", "상태", "code", major="5509", readonly=True, width=55),
]


def actor(ctx: ScreenContext):
    return actor_of_screen(ctx)


def base_cond() -> list:
    return [plant_cond(), F("insp_date_from", "검사일", "date"), F("insp_date_to", "검사일", "date"), F("wo_no", "작업지시")]


def report_url(insp_seq: int) -> str:
    return f"/api/v1/mes/qi/reports/{insp_seq}/print"


def wo_by_no(ctx: ScreenContext, wo_no: Any, *, field: str = "wo_no") -> WoWorkorder:
    w = ctx.session.scalars(select(WoWorkorder).where(WoWorkorder.erp_wo_no == str(wo_no or "").strip())).first() if wo_no else None
    if w is None:
        raise Invalid("작업지시번호를 넣으십시오.", [FieldError("head", None, field, "없는 작업지시입니다.")], code="need_wo")
    write_plant(ctx, w.plant_seq)
    return w


def act_by_no(ctx: ScreenContext, w: WoWorkorder, act_no: Any) -> int | None:
    """ITP 활동 순서(`sort_no`) → 활동 키. 비면 None."""
    if act_no in (None, ""):
        return None
    itp = ctx.session.scalars(select(QiItp).where(QiItp.plan_seq == w.plan_seq)).first()
    a = ctx.session.scalars(select(QiItpAct).where(QiItpAct.itp_seq == itp.itp_seq, QiItpAct.sort_no == int(act_no),
                                                   QiItpAct.is_void == False)).first() if itp else None  # noqa: E712
    if a is None:
        raise Invalid("그 순서의 ITP 활동이 없습니다.", [FieldError("head", None, "act_no", "없는 활동입니다.")], code="bad_value")
    return a.act_seq


def req_by_no(ctx: ScreenContext, req_no: Any, plant_seq: int | None = None) -> int | None:
    if not req_no:
        return None
    r = ctx.session.scalars(select(QiReq).where(QiReq.req_no == str(req_no).strip())).first()
    if r is not None and plant_seq is not None and r.plant_seq != plant_seq:
        raise Invalid("다른 공장의 검사요청입니다.", [FieldError("head", None, "req_no", "이 작업지시의 공장 요청이 아닙니다.")], code="bad_value")
    if r is None:
        raise Invalid("없는 검사요청번호입니다.", [FieldError("head", None, "req_no", "없는 요청입니다.")], code="bad_value")
    return r.req_seq


def filter_insps(ctx: ScreenContext, cond: dict, *, forms: tuple[str, ...] | None = None, witness: bool = False) -> list[QiInsp]:
    """조회조건으로 거른 검사 기록(최근 순, 1000건까지). `witness`가 거짓이면 입회확인 기록은 뺀다."""
    s = ctx.session
    plants = cond_plant(ctx, cond)
    q = select(QiInsp).where(QiInsp.plant_seq.in_(plants))
    if forms:
        q = q.where(QiInsp.insp_form.in_([cd("5512", f, s) for f in forms]))
    if not witness:
        q = q.where(QiInsp.mode != cd("5511", "입회확인", s))
    if cond.get("insp_date_from"):
        q = q.where(QiInsp.insp_date >= _d(cond["insp_date_from"]))
    if cond.get("insp_date_to"):
        q = q.where(QiInsp.insp_date <= _d(cond["insp_date_to"]))
    for k in ("mode", "stage", "insp_party", "status", "judge", "insp_form"):
        if cond.get(k):
            q = q.where(getattr(QiInsp, k) == cond[k])
    if cond.get("proc_seq"):
        q = q.where(QiInsp.proc_seq == int(cond["proc_seq"]))
    if cond.get("insp_no"):
        q = q.where(QiInsp.insp_no == str(cond["insp_no"]).strip())
    if cond.get("wo_no"):
        w = s.scalars(select(WoWorkorder).where(WoWorkorder.erp_wo_no == str(cond["wo_no"]).strip())).first()
        q = q.where(QiInsp.wo_seq == (w.wo_seq if w else -1))
    if cond.get("pjt_no"):
        q = q.where(QiInsp.pjt_no == str(cond["pjt_no"]).strip())
    if cond.get("unit_no"):
        q = q.where(QiInsp.unit_no == str(cond["unit_no"]).strip())
    if cond.get("plan_no"):
        p = s.scalars(select(WoPlan).where(WoPlan.erp_plan_no == str(cond["plan_no"]).strip())).first()
        q = q.where(QiInsp.plan_seq == (p.plan_seq if p else -1))
    return list(s.scalars(q.order_by(QiInsp.insp_date.desc(), QiInsp.insp_seq.desc()).limit(1000)))


def _d(v: Any) -> date:
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def list_row(i: QiInsp, s) -> dict:
    w = s.get(WoWorkorder, i.wo_seq)
    p = s.get(MdProc, i.proc_seq)
    return {"insp_seq": i.insp_seq, "insp_no": i.insp_no, "insp_date": i.insp_date, "wo_no": w.erp_wo_no if w else None,
            "proc_cd": p.proc_cd if p else None, "insp_form": i.insp_form, "mode": i.mode, "stage": i.stage, "insp_party": i.insp_party,
            "judge": i.judge, "status": i.status, "inspector_nm": worker_name(i.inspector_seq, s)}


def load_doc(ctx: ScreenContext, key: dict | None, *, form: tuple[str, ...] | None = None, write: bool = False) -> QiInsp:
    """검사 기록 하나를 키로 연다. 읽기 공장·열람 등급(`grade_ceiling`)을 늘 보고, `write=True`(저장·삭제·확정·정정·취소)면 쓰기 공장도 본다(403)."""
    i = ctx.session.get(QiInsp, int((key or {}).get("insp_seq") or 0))
    if i is None:
        raise NotFound("검사 기록을 먼저 고르십시오.")
    if form and nm(i.insp_form, ctx.session) not in form:
        raise NotFound("이 화면의 검사 기록이 아닙니다.")
    cond_plant(ctx, {"plant_seq": i.plant_seq})
    if write:
        write_plant(ctx, i.plant_seq)
    need_grade(ctx, i.sec_grade, "이 검사 기록")
    return i


def confirm_message(out: dict) -> str:
    msg = f"{out['insp_no']}을(를) 확정했습니다(판정 {out.get('judge_name') or '-'})."
    if out.get("warnings"):
        msg += " " + " ".join(out["warnings"])
    return msg
