"""재작업지시 처리 (ERP 04 5.4.8절, 7.8절, 9.1절 IF-MES-08).

재작업지시 화면(`screens/FrmWPDRework.py`)이 쓴다. 모든 처리는 부르는 쪽의 트랜잭션 안에서 하고 커밋하지 않는다.

| 처리 | 하는 일 |
|---|---|
| `check_origin` | 연 곳(불량 실적 또는 부적합)과 원작업지시를 서버가 다시 읽어 검사한다(머리 값은 믿지 않는다) |
| `default_rows` | 기본 공정: 원작업지시의 공정과 그 뒤의 검사 공정(공정검사여부가 켜진 공정, 비파괴검사 등) |
| `create_rework` | 작업구분 `재작업` 작업지시를 원작업지시와 같은 생산계획 아래 만들고 IF-MES-08을 쌓는다 |
| `bad_rest` | 불량 실적의 재작업 잔량(작업실적불량수량조회가 보이는 값과 같다) |

규칙:
- 연 곳은 둘 중 하나다. **불량 실적**(`src_result_seq`): 불량수량이 있고 그 작업지시(`orig_wo_seq`)의 실적이며, 재작업 잔량이 남아 있어야 하고 행의 지시수량은 잔량을 넘지 못한다.
  **부적합**(`ncr_seq`): 처리유형 `재작업`·`보수`, 상태 `처리중`, 처리유형확정 = 1이고 원작업지시는 그 부적합의 작업지시(`qc_ncr.wo_seq`)여야 한다. 이미 재작업지시가 있는 부적합은 다시 열지 못한다.
- 재작업 작업지시는 `pd_workorder`에 `orig_wo_seq`·`ncr_seq`(부적합에서 열었을 때)와 작업구분 `재작업`으로 만들고, 프로젝트·호기·WBS·등급·출처·납기는 원작업지시 것을 잇는다.
  `step_no`는 화면의 순서이고 공정 순서(`pd_routing_step`)와 상관없다. `is_last_proc`는 꺼서 생산입고 대상이 되지 않는다(5.4.8절 마지막 문장, 7.5절).
- 부적합에서 열면 `qc_ncr.rework_wo_seq`("ERP가 채움", 6.5절)에 첫 재작업 작업지시를 적는다(같은 04 모듈 테이블이다).
- 비고는 작업지시 테이블에 칸이 없어 변경내역(`log_change`)에만 남긴다.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.audit import log_change
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, Invalid, NotFound
from plant_common.numbering import next_no
from plant_common.web.principal import Principal

from ..da.models import DaItem
from ..pj import services as pj
from . import plan_services as ps
from . import result_services as rs
from .interfaces.rework import enqueue_rework
from .models import PdPlan, PdProc, PdRoutingStep, PdWorkcenter, PdWorkorder, PdWorkResult

D0 = Decimal(0)


# ---------------------------------------------------------------- 불량 실적의 잔량

def bad_rest(s: Session, res: PdWorkResult) -> Decimal:
    """불량 실적의 재작업 잔량 = 불량수량 − 배정된 재작업지시수량. 작업실적불량수량조회와 같은 계산이다(그 화면이 정한 식: 같은 원작업지시의 불량 실적에
    작업일·실적번호 순으로 부적합 없이 만든 재작업지시수량을 채워 준다)."""
    from .screens.FrmWPDBadQtyList import BadQtyListScreen

    left = BadQtyListScreen._rework_qty(s, {res.wo_seq}).get(res.wo_seq, D0)
    for r in s.scalars(select(PdWorkResult).where(PdWorkResult.wo_seq == res.wo_seq, PdWorkResult.is_canceled == False,  # noqa: E712
                                                  PdWorkResult.bad_qty > 0).order_by(PdWorkResult.work_date, PdWorkResult.result_no)):
        take = min(left, rs.d5(r.bad_qty))
        left -= take
        if r.result_seq == res.result_seq:
            return rs.d5(r.bad_qty) - take
    return rs.d5(res.bad_qty)


# ---------------------------------------------------------------- 연 곳 검사 (5.4.8절 규칙)

def check_origin(s: Session, orig_wo_seq: int | None, *, ncr_seq: int | None = None, src_result_seq: int | None = None):
    """(원작업지시, 불량 실적 또는 None, 부적합 또는 None, 재작업 가능 수량 또는 None). 못 열면 `Conflict`·`Invalid`·`NotFound`."""
    if not orig_wo_seq:
        raise Invalid("원작업지시가 없습니다. 작업실적불량수량조회나 부적합조회에서 재작업지시를 여십시오.")
    wo = s.get(PdWorkorder, int(orig_wo_seq))
    if wo is None:
        raise NotFound("원작업지시가 없습니다. 다시 조회하십시오.")
    if ncr_seq and src_result_seq:
        raise Invalid("재작업지시는 부적합과 불량 실적 중 한 곳에서만 엽니다.")
    if ncr_seq:
        from ..qc.models import QcNcr

        n = s.get(QcNcr, int(ncr_seq))
        if n is None:
            raise NotFound("부적합이 없습니다. 다시 조회하십시오.")
        kind = code_name(n.disp_kind, session=s)
        if kind not in ("재작업", "보수"):
            raise Conflict(f"처리유형이 재작업·보수인 부적합만 재작업지시를 열 수 있습니다({n.ncr_no}: {kind or '처리유형 없음'}).")
        if code_name(n.status, session=s) != "처리중":
            raise Conflict(f"상태가 처리중인 부적합만 재작업지시를 열 수 있습니다({n.ncr_no}: {code_name(n.status, session=s) or '상태 없음'}).")
        if not n.disp_confirmed:
            raise Conflict(f"처리유형확정 전입니다(발행 통지의 처리유형은 검사원의 제안입니다). 확정 뒤에 여십시오({n.ncr_no}).")
        if n.wo_seq != wo.wo_seq:
            raise Conflict(f"원작업지시는 부적합의 작업지시(결함을 만든 작업지시)여야 합니다({n.ncr_no}).")
        if n.rework_wo_seq and s.get(PdWorkorder, n.rework_wo_seq) is not None:
            raise Conflict(f"이미 재작업지시가 있는 부적합입니다({n.ncr_no}).")
        return wo, None, n, None
    if src_result_seq:
        res = s.get(PdWorkResult, int(src_result_seq))
        if res is None or res.is_canceled:
            raise NotFound("불량 실적이 없습니다. 다시 조회하십시오.")
        if res.wo_seq != wo.wo_seq:
            raise Conflict("불량 실적이 원작업지시의 것이 아닙니다.")
        if rs.d5(res.bad_qty) <= 0:
            raise Conflict(f"불량수량이 없는 실적입니다({res.result_no}).")
        rest = bad_rest(s, res)
        if rest <= 0:
            raise Conflict(f"재작업지시할 잔량이 없는 실적입니다({res.result_no}).")
        return wo, res, None, rest
    raise Invalid("재작업지시는 불량 실적이나 부적합에서 엽니다(둘 다 없습니다).")


# ---------------------------------------------------------------- 기본 공정 (5.4.8절 규칙)

def default_rows(s: Session, wo: PdWorkorder, qty: Decimal, *, work_date: date | None = None) -> list[dict]:
    """기본 공정: 원작업지시의 공정, 그 뒤의 검사 공정(공정검사여부가 켜진 공정)을 순서대로. 워크센터는 원작업지시의 워크센터와 제품별공정별워크센터의 기본값이다.
    지시수량은 `qty`, 작업예정일은 `work_date`(없으면 오늘)다. 새 행(`_state` A)이다."""
    d = work_date or clock.today()
    rows = [{"_state": "A", "step_no": 1, "proc_seq": wo.proc_seq, "wc_seq": wo.wc_seq, "wo_qty": qty, "work_date": d}]
    plan = s.get(PdPlan, wo.plan_seq) if wo.plan_seq else None
    routing_seq = wo.routing_seq or (plan.routing_seq if plan else None)
    if routing_seq and not rs.is_rework(s, wo):
        orig_step = s.scalars(select(PdRoutingStep).where(PdRoutingStep.routing_seq == routing_seq, PdRoutingStep.proc_seq == wo.proc_seq)
                              .order_by(PdRoutingStep.step_no)).first()
        for st in s.scalars(select(PdRoutingStep).where(PdRoutingStep.routing_seq == routing_seq,
                                                        PdRoutingStep.step_no > (orig_step.step_no if orig_step else (wo.step_no or 0)))
                            .order_by(PdRoutingStep.step_no)):
            proc = s.get(PdProc, st.proc_seq)
            if proc is None or not proc.is_proc_insp:
                continue
            w = ps.default_workcenter(s, wo.item_seq, routing_seq, st.step_no)
            rows.append({"_state": "A", "step_no": len(rows) + 1, "proc_seq": st.proc_seq, "wc_seq": w.wc_seq if w else None, "wo_qty": qty,
                         "work_date": d})
    return rows


# ---------------------------------------------------------------- 생성 (5.4.8절, 9.1절 IF-MES-08)

def create_rework(s: Session, user: Principal, head: dict, rows: list[dict]) -> list[PdWorkorder]:
    """재작업 작업지시를 만들고 작업지시마다 IF-MES-08을 쌓는다(같은 트랜잭션). 못 만들면 `Invalid`(행 오류)·`Conflict`."""
    wo, res, ncr, rest = check_origin(s, head.get("orig_wo_seq"), ncr_seq=head.get("ncr_seq"), src_result_seq=head.get("src_result_seq"))
    rows = [r for r in rows if r.get("_state") != "D"]
    if not rows:
        raise Invalid("재작업 공정을 한 줄 이상 넣으십시오(기본공정가져오기).")
    if wo.pjt_seq:  # 이미 진행 중인 작업의 다음 단계라 완료·중단 프로젝트도 허용한다(7.1절). 권한·확정은 본다
        pj.validate_project_ref(s, wo.pjt_seq, unit_seq=wo.unit_seq, user=user, new_input=False)
    errs = Errors()
    steps_seen: set[int] = set()
    for i, r in enumerate(rows):
        if not r.get("proc_seq"):
            errs.add("steps", i, "proc_seq", "공정을 고르십시오.")
        elif s.get(PdProc, r["proc_seq"]) is None:
            errs.add("steps", i, "proc_seq", "없는 공정입니다.")
        w = s.get(PdWorkcenter, r["wc_seq"]) if r.get("wc_seq") else None
        if r.get("wc_seq") is None:
            errs.add("steps", i, "wc_seq", "워크센터를 고르십시오.")
        elif w is None or not w.use_yn:
            errs.add("steps", i, "wc_seq", "없거나 사용하지 않는 워크센터입니다.")
        q = r.get("wo_qty")
        if q is None or Decimal(str(q)) <= 0:
            errs.add("steps", i, "wo_qty", "지시수량은 0보다 커야 합니다.")
        elif rest is not None and Decimal(str(q)) > rest:
            errs.add("steps", i, "wo_qty", f"지시수량이 재작업 잔량({rs.qstr(rest)})을 넘습니다.")
        if not r.get("work_date"):
            errs.add("steps", i, "work_date", "작업예정일을 넣으십시오.")
        step = r.get("step_no") or i + 1
        if step in steps_seen:
            errs.add("steps", i, "step_no", f"순서 {step}이(가) 겹칩니다.")
        steps_seen.add(step)
        r["step_no"] = step
    errs.raise_if_any()
    today = clock.today()
    grade, origin = int(wo.sec_grade or 1), int(wo.data_origin or 1)
    if ncr is not None and ncr.sec_grade:
        grade, origin = max((grade, origin), (int(ncr.sec_grade), int(ncr.data_origin or 1)))
    out: list[PdWorkorder] = []
    for r in sorted(rows, key=lambda x: x["step_no"]):
        no = next_no("PD_WO", today, session=s)
        if no is None:
            raise Conflict("작업지시번호 자동생성이 꺼져 있어 작업지시를 만들 수 없습니다.")
        wc = s.get(PdWorkcenter, r["wc_seq"])
        new = PdWorkorder(
            wo_no=no, wo_date=today, plan_seq=wo.plan_seq, step_no=r["step_no"], proc_seq=r["proc_seq"], routing_seq=wo.routing_seq,
            is_last_proc=False, wc_seq=r["wc_seq"], prod_dept_seq=wc.prod_dept_seq or wo.prod_dept_seq, work_kind=code("6011", "재작업", session=s),
            item_seq=wo.item_seq, wo_qty=rs.d5(r["wo_qty"]), work_date=r["work_date"], due_date=wo.due_date, status=code("6012", "작성", session=s),
            is_stopped=False, good_qty_sum=D0, is_proc_done=False, orig_wo_seq=wo.wo_seq, ncr_seq=ncr.ncr_seq if ncr is not None else None,
            pjt_seq=wo.pjt_seq, unit_seq=wo.unit_seq, wbs_key=wo.wbs_key, sec_grade=grade, data_origin=origin,
            mes_status=code("6014", "미전송", session=s), mes_notice_seq=0, biz_unit_seq=wo.biz_unit_seq)
        s.add(new)
        s.flush()
        if r.get("remark"):
            log_change("pd_workorder", new.wo_seq, "재작업지시", {"remark": [None, r["remark"]]}, session=s)
        enqueue_rework(s, new, wo, ncr)
        out.append(new)
    if ncr is not None:
        ncr.rework_wo_seq = out[0].wo_seq
        s.flush()
    return out


# ---------------------------------------------------------------- 머리 표시

def build_head(s: Session, *, orig_wo_seq: int | None, ncr_seq: int | None = None, src_result_seq: int | None = None) -> dict:
    """머리 값(표시용). 연 곳을 검사하지 않는다(검사는 `check_origin`). 모르는 값은 비운다."""
    from ..qc.models import QcNcr
    from . import req_services

    wo = s.get(PdWorkorder, orig_wo_seq) if orig_wo_seq else None
    ncr = s.get(QcNcr, ncr_seq) if ncr_seq else None
    res = s.get(PdWorkResult, src_result_seq) if src_result_seq else None
    item = s.get(DaItem, wo.item_seq) if wo else None
    head = {"orig_wo_seq": orig_wo_seq, "orig_wo_no": wo.wo_no if wo else None, "ncr_seq": ncr_seq, "ncr_no": ncr.ncr_no if ncr else None,
            "src_result_seq": src_result_seq, "item_seq": wo.item_seq if wo else None, "item_nm": item.item_name if item else None,
            "pjt_seq": wo.pjt_seq if wo else None, "unit_seq": wo.unit_seq if wo else None, "wbs_key": wo.wbs_key if wo else None,
            "bad_qty": res.bad_qty if res else None, "rest_qty": None}
    if res is not None:
        head["rest_qty"] = bad_rest(s, res)
    elif ncr is not None:
        head["rest_qty"] = ncr.qty
    req_services.fill_project_cols(s, [head])
    return head

