"""P05-01 품질검사 패널 `QI_POINT`의 본문 — MES 05 5.1절, 7.10절(패널 규격의 구현), 7.6절(자주·순회의 필요 칸), 03 5.2절(슬롯 규격).

`qi/pop/point.py`가 `@pop_panel('QI_POINT', '품질검사', '05')`로 등록하고 `GET /api/v1/pop/qi/point?wo=`가 `panel_view`를 돌려준다.

## `state(ctx)` (7.10절 표의 `QI_POINT` 열)

| 키 | 값 |
|---|---|
| `can_save` | 참(자주검사·요청의 열린 실적 규칙은 틀이 덮어쓴다. 순회검사는 `can_round`로 따로 허락 — 열린 실적이 없어도 저장, 5.1절 규칙 ①) |
| `can_proc_done` | ① `qi.self_check_stages`(기본 `종물`)의 자주검사가 확정됐고 판정이 합격 ② 이 작업지시의 활동 중 막는대상 `다음 공정 시작`인 H 실행 행이 모두 완료·면제 ③ 이 공정의 필수 검사항목(검사주체 자체)에 확정 결과가 있음. 아니면 거짓과 `QI_SELF_CHECK_MISSING`·`QI_HOLD_OPEN`·`QI_ITEM_MISSING` |
| `block_codes[]`·`messages[]` | 위 코드와 문구 |
| `progress` | `{done: 확정된 필요 칸, total: 필요 칸, label: "자주검사"}` |
| `pending_input` | 작성 중인 자주검사 기록이 있으면 참 |
| `selection` | None(이 패널에서 대상을 고르지 않는다) |

`on_close(ctx)`: 막지 않는다. 작성 중 자주검사가 있으면 경고 "자주검사 작성 중 — 확정 필요"(`{"block": False, "warnings": [...]}`).
`linked_count(result_seq)`: 그 실적의 검사 기록 수(취소 제외).
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..md.services import md_proc_insp_items
from ..sy.services import env, has_func
from ..wo.models import WoWorkorder
from . import point_services as ps
from .common import cd, nm, now, sess, worker_name
from .models import QiInsp, QiInspItem, QiReq

STAGES = ("초물", "중물", "종물")
MODES = ("자주", "순회")

__all__ = ["panel_state", "panel_on_close", "panel_linked_count", "panel_view", "self_check_stages"]


def self_check_stages(s: Session) -> list[str]:
    raw = env("qi.self_check_stages", "종물", session=s) or "종물"
    return [x.strip() for x in raw.replace(";", ",").split(",") if x.strip() in STAGES] or ["종물"]


def _confirmed(s: Session) -> list[str]:
    return [cd("5509", "확정", s), cd("5509", "정정중", s)]


def _last(wo_seq: int, mode: str, stage: str, s: Session, *, confirmed: bool = True) -> QiInsp | None:
    q = select(QiInsp).where(QiInsp.wo_seq == wo_seq, QiInsp.mode == cd("5511", mode, s), QiInsp.stage == cd("5510", stage, s),
                             QiInsp.insp_party == cd("6032", "자체", s))
    q = q.where(QiInsp.status.in_(_confirmed(s))) if confirmed else q.where(QiInsp.status == cd("5509", "작성", s))
    return s.scalars(q.order_by(QiInsp.insp_date.desc(), QiInsp.insp_seq.desc())).first()


def _wo_seq(ctx: dict) -> int | None:
    w = ctx.get("wo") or {}
    return w.get("wo_seq") if isinstance(w, dict) else getattr(w, "wo_seq", None)


def _state(wo_seq: int, s: Session) -> dict:
    w = s.get(WoWorkorder, wo_seq)
    codes, msgs = [], []
    need = self_check_stages(s)
    done = 0
    missing = []
    for st in need:  # ①
        i = _last(wo_seq, "자주", st, s)
        if i is not None and nm(i.judge, s) == "합격":
            done += 1
        else:
            missing.append(st)
    if missing:
        codes.append("QI_SELF_CHECK_MISSING")
        msgs.append(f"자주검사 {'·'.join(missing)} 확정·합격 필요")
    from .itp_services import itp_effective, itp_of_plan

    itp = itp_of_plan(w.plan_seq, s) if w else None
    if itp is not None and itp_effective(itp, s):  # ②
        nxt = cd("5504", "다음 공정 시작", s)
        open_h = [e for e in ps.expected_runs(itp, s) if e.wo_seq == wo_seq and e.kind_name == "H" and e.act.block_target == nxt
                  and e.status_name not in ("완료", "면제")]
        if open_h:
            codes.append("QI_HOLD_OPEN")
            msgs.append("H 포인트 미완료: " + ", ".join(f"{e.act.act_name}({e.party_name})" for e in open_h[:3])
                        + (f" 외 {len(open_h) - 3}건" if len(open_h) > 3 else ""))
    if w is not None:  # ③
        self_cd = cd("6032", "자체", s)
        have = set(s.scalars(select(QiInspItem.insp_item_seq).join(QiInsp, QiInsp.insp_seq == QiInspItem.insp_seq)
                             .where(QiInsp.wo_seq == wo_seq, QiInsp.insp_party == self_cd, QiInsp.status.in_(_confirmed(s)))))
        lack = [p["insp_item_name"] for p in md_proc_insp_items(w.proc_seq, session=s)
                if p["insp_party"] == self_cd and p["is_required"] and p["insp_item_seq"] not in have]
        if lack:
            codes.append("QI_ITEM_MISSING")
            msgs.append("필수 검사항목 결과 없음: " + ", ".join(dict.fromkeys(lack)))
    pending = s.scalar(select(func.count()).select_from(QiInsp).where(QiInsp.wo_seq == wo_seq, QiInsp.mode == cd("5511", "자주", s),
                                                                     QiInsp.status == cd("5509", "작성", s))) or 0
    return {"can_save": True, "can_proc_done": not codes, "block_codes": codes, "messages": msgs,
            "progress": {"done": done, "total": len(need), "label": "자주검사"}, "pending_input": bool(pending), "selection": None,
            "can_round": True}


def panel_state(ctx: dict, *, session: Session | None = None) -> dict:
    s = sess(session)
    wo_seq = _wo_seq(ctx)
    if not wo_seq or s.get(WoWorkorder, wo_seq) is None:
        return {"can_save": False, "can_proc_done": True, "block_codes": [], "messages": [], "progress": None, "pending_input": False,
                "selection": None}
    return _state(wo_seq, s)


def panel_on_close(ctx: dict, *, session: Session | None = None) -> dict:
    s = sess(session)
    wo_seq = _wo_seq(ctx)
    warns = []
    if wo_seq and s.scalar(select(func.count()).select_from(QiInsp).where(QiInsp.wo_seq == wo_seq, QiInsp.mode == cd("5511", "자주", s),
                                                                         QiInsp.status == cd("5509", "작성", s))):
        warns.append("자주검사 작성 중 — 확정 필요")
    return {"block": False, "warnings": warns}


def panel_linked_count(result_seq: int, *, session: Session | None = None) -> int:
    s = sess(session)
    return int(s.scalar(select(func.count()).select_from(QiInsp).where(QiInsp.result_seq == result_seq,
                                                                       QiInsp.status != cd("5509", "취소", s))) or 0)


def _cell(i: QiInsp | None, required: bool, s: Session, draft: QiInsp | None = None) -> dict:
    if i is None:
        return {"insp_seq": draft.insp_seq if draft else None, "insp_no": draft.insp_no if draft else None, "insp_date": None,
                "inspector_name": None, "judge_name": None, "status_name": nm(draft.status, s) if draft else None,
                "required": required, "missing": required}
    return {"insp_seq": i.insp_seq, "insp_no": i.insp_no, "insp_date": i.insp_date, "inspector_name": worker_name(i.inspector_seq, s),
            "judge_name": nm(i.judge, s), "status_name": nm(i.status, s), "required": required,
            "missing": required and nm(i.judge, s) != "합격"}


def panel_view(ctx: dict, *, session: Session | None = None) -> dict:
    """`GET /api/v1/pop/qi/point?wo=`의 응답(5.1절 화면 항목). `ctx`는 `state`와 같은 모양(`wo`는 02 `wo_get`)."""
    from ..md.doc_services import doc_for_pop, doc_open_url
    from .itp_services import itp_effective, itp_of_plan
    from .request_services import req_row

    s = sess(session)
    wo = ctx["wo"]
    w = s.get(WoWorkorder, wo["wo_seq"])
    itp = itp_of_plan(w.plan_seq, s)
    ok = itp_effective(itp, s)
    hold = ps.hold_check_impl(w.wo_seq, s)
    head = {"wo_seq": w.wo_seq, "erp_wo_no": w.erp_wo_no, "proc_cd": wo.get("proc_cd"), "proc_name": wo.get("proc_name"),
            "itp_seq": itp.itp_seq if itp else None, "itp_no": itp.itp_no if itp else None, "itp_rev": itp.rev_no if itp else None,
            "itp_status_name": nm(itp.status, s) if itp else None, "itp_ok": ok,
            "itp_label": (f"{itp.itp_no} Rev.{itp.rev_no} {nm(itp.status, s)}" if itp else "ITP 없음") if ok else "ITP 미확정",
            "hold": {"waiting": hold["waiting"], "message": hold["message"] or "H 대기 없음", "points": hold["points"]}}
    need = set(self_check_stages(s))
    grid = []
    for mode in MODES:
        cells = {}
        for st in STAGES:
            req = mode == "자주" and st in need
            cells[st] = _cell(_last(w.wo_seq, mode, st, s), req, s, draft=_last(w.wo_seq, mode, st, s, confirmed=False))
        grid.append({"mode": mode, "cells": cells})
    self_cd = cd("6032", "자체", s)
    items = []
    for p in md_proc_insp_items(w.proc_seq, session=s):
        last = s.execute(select(QiInsp.insp_no, QiInspItem.item_judge, QiInsp.insp_date)
                         .join(QiInsp, QiInsp.insp_seq == QiInspItem.insp_seq)
                         .where(QiInsp.wo_seq == w.wo_seq, QiInspItem.insp_item_seq == p["insp_item_seq"], QiInsp.insp_party == p["insp_party"],
                                QiInsp.status.in_(_confirmed(s)))
                         .order_by(QiInsp.insp_date.desc(), QiInsp.insp_seq.desc())).first()
        items.append({"insp_item_seq": p["insp_item_seq"], "insp_item_cd": p["insp_item_cd"], "insp_item_name": p["insp_item_name"],
                      "insp_party": p["insp_party"], "insp_party_name": p["insp_party_name"], "witness_name": p["witness_name"],
                      "is_required": p["is_required"], "is_self": p["insp_party"] == self_cd,
                      "last": {"insp_no": last[0], "judge_name": nm(last[1], s), "insp_date": last[2]} if last else None})
    docs = []
    try:
        for d in doc_for_pop(w.item_seq, w.proc_seq, w.disp_wc_seq, "검사기준서", w.routing_seq, session=s):
            docs.append({"rev_seq": d["rev_seq"], "doc_no": d.get("doc_no"), "title": d.get("title"), "rev_no": d.get("rev_no"),
                         "url": doc_open_url("검사기준서", d["rev_seq"], {"wo_no": w.erp_wo_no}, session=s)})
    except Exception:  # noqa: BLE001  문서가 없거나 종류가 없으면 버튼을 끈다
        docs = []
    worker = ctx.get("worker_seq")
    can_proxy = bool(worker) and has_func(worker, "QI.WITNESS.PROXY", session=s)
    open_reqs = [req_row(r, s) for r in s.scalars(select(QiReq).where(QiReq.wo_seq == w.wo_seq).order_by(QiReq.req_seq.desc()).limit(20))]
    st = panel_state(ctx, session=s)
    buttons = {
        "std_doc": {"enabled": bool(docs), "reason": None if docs else "검사기준서 없음"},
        "request": {"enabled": ok and bool(worker) and has_func(worker, "QI.REQ", session=s),
                    "reason": None if ok else "ITP 미확정"},
        "witness": {"visible": can_proxy, "enabled": can_proxy and ok, "reason": None if ok else "ITP 미확정"},
        # P05-03(자주·순회검사 입력, 검사 기록 에이전트)의 자리: 칸을 누르면 그 방식·시점으로 연다
        "self_input": {"enabled": bool(worker) and has_func(worker, "QI.SELF", session=s), "program_id": "P05-03"},
        "round_input": {"enabled": bool(worker) and has_func(worker, "QI.INSPECT", session=s), "program_id": "P05-03"},
    }
    return {"head": head, "grid": grid, "required_stages": sorted(need, key=STAGES.index), "points": ps.insp_points_impl(w.wo_seq, s) if ok else [],
            "items": items, "std_docs": docs, "buttons": buttons, "requests": open_reqs, "state": st, "now": now()}
