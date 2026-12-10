"""P05-06 수압시험 패널 `QI_HYDRO`의 본문 — MES 05 7.10절 표의 `QI_HYDRO` 열, 5.6절, 03 5.2절(슬롯 규격). `qi/pop/hydro.py`가 `@pop_panel`로 등록한다.

| 키 | 값 |
|---|---|
| `can_save` | 그 공정의 ITP에 수압 활동이 있으면 참. 아니면 거짓과 `QI_NO_HYDRO_ACT` |
| `can_proc_done` | ① 자체 수압 기록이 확정·합격 ② ITP 수압 활동의 공인검사원 H 실행 행이 `완료` ③ 발주처 W(SW)는 완료·포기·면제. 아니면 거짓과 `QI_HYDRO_OPEN`·`QI_WITNESS_OPEN` |
| `block_codes[]`·`messages[]` | 위 코드 + 작성 중 기록의 `QI_GAUGE_INVALID`(압력계 무효)·`QI_HOLD_SHORT`(유지가 최소보다 짧음) |
| `progress` | `{done: 유지 분, total: 최소 유지 분, label: "유지"}` |
| `selection` | 수압 기록이 있으면 `{targets[{target_kind 생산Lot·품목, item_seq, target_no, defect_rev None, qty 1}], insp_seq}`(`ncr_create`의 대상 모양), 없으면 None |
| `pending_input` | 작성·정정중 수압 기록이 있으면 참 |

`on_close(ctx)`: 유지 시작 뒤 유지 끝이 없으면 `{"block": True, "messages": ["유지 끝 기록 먼저"]}`(정상 종료만 막고, 자동·강제 종료는 03 틀이 경고로 바꾼다).
`linked_count(result_seq)`: 그 실적의 수압 기록 수(취소 제외).
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..md.models import MdItem
from ..wo.models import WoWorkorder
from . import hydro_services as hy
from . import point_services as ps
from .common import cd, nm, sess
from .models import QiHydro, QiInsp, QiInspGauge

__all__ = ["panel_state", "panel_on_close", "panel_linked_count"]


def _wo_seq(ctx: dict) -> int | None:
    w = ctx.get("wo") or {}
    return w.get("wo_seq") if isinstance(w, dict) else getattr(w, "wo_seq", None)


def _ext_status(wo: WoWorkorder, act, party: str, s: Session) -> tuple[str | None, str | None]:
    """(포인트구분 이름, 진행 이름) — 그 작업지시의 그 주체 실행 행(없으면 있어야 할 행의 `미도래`)."""
    from .itp_services import itp_of_plan

    itp = itp_of_plan(wo.plan_seq, s)
    for e in ps.expected_runs(itp, s):
        if e.act.act_seq == act.act_seq and e.party_name == party and e.wo_seq == wo.wo_seq:
            return e.kind_name, e.status_name
    return None, None


def panel_state(ctx: dict, *, session: Session | None = None) -> dict:
    s = sess(session)
    wo_seq = _wo_seq(ctx)
    wo = s.get(WoWorkorder, wo_seq) if wo_seq else None
    if wo is None:
        return {"can_save": False, "can_proc_done": True, "block_codes": [], "messages": [], "progress": None, "pending_input": False,
                "selection": None}
    act = hy.hydro_act(wo, s)
    codes, msgs = [], []
    if act is None:
        codes.append("QI_NO_HYDRO_ACT")
        msgs.append("ITP에 수압 활동이 없습니다")
    rec = hy.hydro_of_wo(wo.wo_seq, s)
    st = nm(rec.status, s) if rec else None
    if rec is None or st != "확정" or nm(rec.judge, s) != "합격":  # ①
        codes.append("QI_HYDRO_OPEN")
        msgs.append("자체 수압 기록 확정·합격 필요" + (f"({rec.insp_no} {st})" if rec else ""))
    if act is not None:
        for party, ok_set in (("공인검사원", ("완료",)), ("발주처", ("완료", "포기", "면제"))):  # ②③
            kind, run_st = _ext_status(wo, act, party, s)
            if kind is None:
                continue
            need = (party == "공인검사원" and kind == "H") or (party == "발주처" and kind in ("H", "W", "SW"))
            if need and run_st not in ok_set:
                if "QI_WITNESS_OPEN" not in codes:
                    codes.append("QI_WITNESS_OPEN")
                msgs.append(f"{party} {kind} 입회확인 필요({run_st})")
    h = s.get(QiHydro, rec.insp_seq) if rec else None
    minh = (hy.min_hold(rec, s) if rec else (int(act.hold_min) if act and act.hold_min else 0)) or 0
    extra_codes = []
    if rec is not None and st in ("작성", "정정중"):
        from ..cl.services import gauge_valid

        for g in s.scalars(select(QiInspGauge).where(QiInspGauge.insp_seq == rec.insp_seq)):
            gv = gauge_valid(g.gauge_no, rec.insp_date, session=s)
            if not gv["valid"] and gv["block"]:
                extra_codes.append("QI_GAUGE_INVALID")
                msgs.append(f"압력계 {g.gauge_no}: {gv['message']}")
                break
        if h is not None and h.hold_to is not None and (h.hold_min or 0) < minh:
            extra_codes.append("QI_HOLD_SHORT")
            msgs.append(f"유지 {h.hold_min}분 < 최소 {minh}분")
    sel = None
    if rec is not None:
        it = s.get(MdItem, h.target_item_seq) if h else None
        sel = {"targets": [{"target_kind": "생산Lot" if h and h.prod_lot_no else "품목", "item_seq": h.target_item_seq if h else wo.item_seq,
                            "target_no": (h.prod_lot_no if h and h.prod_lot_no else (it.item_no if it else None)), "defect_rev": None, "qty": 1}],
               "insp_seq": rec.insp_seq}
    return {"can_save": act is not None, "can_proc_done": not codes, "block_codes": codes + extra_codes, "messages": msgs,
            "progress": {"done": (h.hold_min or 0) if h else 0, "total": minh, "label": "유지"},
            "pending_input": rec is not None and st in ("작성", "정정중"), "selection": sel}


def panel_on_close(ctx: dict, *, session: Session | None = None) -> dict:
    s = sess(session)
    wo_seq = _wo_seq(ctx)
    rec = hy.hydro_of_wo(wo_seq, s) if wo_seq else None
    h = s.get(QiHydro, rec.insp_seq) if rec is not None and nm(rec.status, s) in ("작성", "정정중") else None
    if h is not None and h.hold_from is not None and h.hold_to is None:
        return {"block": True, "messages": ["유지 끝 기록 먼저"]}
    return {"block": False}


def panel_linked_count(result_seq: int, *, session: Session | None = None) -> int:
    s = sess(session)
    return int(s.scalar(select(func.count()).select_from(QiInsp).where(QiInsp.result_seq == result_seq,
                                                                       QiInsp.insp_form == cd("5512", "수압시험", s),
                                                                       QiInsp.status != cd("5509", "취소", s))) or 0)
