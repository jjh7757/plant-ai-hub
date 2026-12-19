"""05 포인트 실행과 `hold_check` — MES 05 7.2절(포인트와 hold_check), 4.3절 포인트진행(5505), 6.2절 `qi_itp_point_run`, 7.3절(포기·면제), 9.4절.

세션 규약은 `mes/core.py` 머리말과 같다. 거절은 `plant_common.errors`(코드는 `code`). 이 파일은 `mes.core`를 import하지 않는다.

## 실행 행이 생기는 때 (7.1·7.2·7.13절)

활동 × 주체(칸이 빈 주체 제외) × 작업지시마다 한 줄. **있어야 할 행**(`expected_runs`)은 이렇게 정한다(정함):

| 활동 | 작업지시 | 막는 작업지시(`block_wo_seq`, 구분이 H일 때만) |
|---|---|---|
| 공정에 맨 활동(`보수(발생 시)` 아님) | 같은 생산계획의 그 순서(`step_no`) 작업지시 중 재작업지시·취소가 아닌 것(순서가 없으면 같은 공정) | `이 공정 시작` = 그 작업지시, `다음 공정 시작` = 다음 순서의 작업지시(재작업지시 제외, 없으면 NULL), `이음 단위`·`없음` = NULL |
| `보수(발생 시)` 활동 | 같은 생산계획의 재작업지시(작업구분 `재작업`) 중 그 공정의 것 — 원작업지시에는 걸리지 않는다 | `이 공정 시작`이면 그 재작업지시 |
| 공정에 매지 않은 활동 | NULL 한 줄 | NULL |

- 확정 때(`itp_services._confirm`)와 `QI.DAILY`가 `point_sync`로 행을 만든다. 확정 뒤에 받은 작업지시(다음 공정, 재작업지시)의 행은
  `QI.DAILY`·검사 요청·`point_complete`가 만들기 전까지 **없는 행을 `미도래`로 보고 판정한다**(`hold_check`는 읽기만 하므로 쓰지 않는다).
- 새 Rev 확정 때는 `point_sync(reconcile=True)`: 바뀐 칸의 `미도래` 행만 고치고(구분·막는 작업지시), 없어진 주체·무효 활동의 `미도래` 행은 지우며,
  진행된 행은 그대로 둔다(7.1절 "개정").

## 상태 전이 (5505, 4.3절)

```
미도래 ─(검사 요청)→ 요청 ─(외부 통지 기록)→ 통지 ─(약속 시각·입회 기록)→ 입회확정 ─(그 주체의 기록 확정: point_complete)→ 완료
W·SW: 약속 시각(없으면 희망 일시) + qi.w_wait_h 경과 + [입회 없이 진행](QI.WAIVE, 사유★) → 포기.  H는 포기할 수 없다(409 hold_no_waive)
발주처 서면 면제(서면 첨부★ + 서면을 낸 발주처 입회자★, H도 받을 수 있음. SW의 일부 입회는 실제 입회한 다른 요청이 있을 때 품질책임자가 사유만으로) → 면제
검사 요청이 반려·취소되면 `요청` → `미도래`. 검사 기록이 취소되면 그 기록이 완료시킨 행 → `요청`(요청이 있으면) / `미도래` (`point_uncomplete`)
```

자체 포인트만 있는 활동은 요청 없이 바로 검사할 수 있다: 검사 기록 확정이 `point_complete`로 `미도래`에서 곧바로 `완료`로 만든다(7.3절).

## 개정 중의 판정 (7.1절 "개정 중에도 앞 Rev가 유효")

`expected_runs`는 `itp_services.effective_acts`의 활동으로 판정한다: 개정 중이면 앞 Rev의 사본, 아니면 지금 활동 행. 확정되지 않은 개정의 변경
(H 칸 비움·H → W·막는대상 완화·활동 삭제)은 새 Rev가 확정될 때에만 반영된다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.errors import Conflict, FieldError, Forbidden, Invalid, NotFound

from ..md.models import MdInspItem, MdProc
from ..sy.services import env_int
from ..wo.models import WoWorkorder
from .common import (
    PARTY_COLS, RUN_DONE, Actor, cd, files_in, group_users, leader_user, need, nm, notify, now, row, sess,
)
from .models import QiInsp, QiItp, QiItpAct, QiItpPointRun, QiNotice, QiReq, QiWitness

__all__ = [
    "expected_runs", "point_sync", "ensure_run", "hold_check_impl", "insp_points_impl", "runs_view", "point_complete",
    "point_uncomplete", "point_waive", "point_exempt", "point_add_rework", "req_refresh",
]


@dataclass
class Exp:
    """있어야 할 실행 행 하나(또는 있는 행). `run`은 있는 행(없으면 None)."""

    act: QiItpAct
    party: str  # 6032 코드값
    party_name: str
    kind: str  # 5502 코드값
    kind_name: str
    wo_seq: int | None
    block_wo_seq: int | None
    run: QiItpPointRun | None = None
    extra: dict = field(default_factory=dict)

    @property
    def status_name(self) -> str:
        return self._st

    def set_status(self, name: str) -> None:
        self._st = name


def _wos_of_plan(plan_seq: int, s: Session) -> list[WoWorkorder]:
    cancel = cd("2501", "취소", s)
    return [w for w in s.scalars(select(WoWorkorder).where(WoWorkorder.plan_seq == plan_seq).order_by(WoWorkorder.wo_seq))
            if w.status != cancel]


def _is_rework(w: WoWorkorder, s: Session) -> bool:
    return w.orig_wo_seq is not None or w.work_kind == cd("6011", "재작업", s)


def expected_runs(itp: QiItp, s: Session, *, wos: list[WoWorkorder] | None = None) -> list[Exp]:
    """있어야 할 실행 행(머리말 표). 있는 행이 있으면 `run`에 붙인다(구분·막는 작업지시는 있는 행의 값을 먼저 쓰고, 막는 작업지시가 비었으면 계산한 값)."""
    wos = wos if wos is not None else _wos_of_plan(itp.plan_seq, s)
    regular = [w for w in wos if not _is_rework(w, s)]
    rework = [w for w in wos if _is_rework(w, s)]
    h = cd("5502", "H", s)
    repair_kind = cd("5503", "보수(발생 시)", s)
    blocks = {n: cd("5504", n, s) for n in ("없음", "이 공정 시작", "다음 공정 시작", "이음 단위")}
    steps = sorted({w.step_no for w in regular if w.step_no is not None})

    def next_wo(w: WoWorkorder) -> int | None:
        later = [st for st in steps if w.step_no is not None and st > w.step_no]
        if not later:
            return None
        cands = [x for x in regular if x.step_no == later[0]]
        return cands[0].wo_seq if cands else None

    from .itp_services import effective_acts

    acts = effective_acts(itp, s)  # 개정 중에는 앞 Rev의 활동(7.1절) — 확정되지 않은 변경은 판정에 넣지 않는다
    have = {(r.act_seq, r.insp_party, r.wo_seq): r for r in
            s.scalars(select(QiItpPointRun).where(QiItpPointRun.act_seq.in_([a.act_seq for a in acts] or [-1])))}
    out: list[Exp] = []
    for a in acts:
        if a.act_kind == repair_kind:
            targets = [w for w in rework if a.proc_seq is None or w.proc_seq == a.proc_seq]
        elif a.proc_seq is not None:
            targets = [w for w in regular if (w.step_no == a.step_no if a.step_no is not None else w.proc_seq == a.proc_seq)]
        else:
            targets = [None]
        for col, pname in PARTY_COLS.items():
            kind = getattr(a, col)
            if not kind:
                continue
            party = cd("6032", pname, s)
            for w in targets:
                block = None
                if kind == h and w is not None:
                    if a.block_target == blocks["이 공정 시작"]:
                        block = w.wo_seq
                    elif a.block_target == blocks["다음 공정 시작"] and a.act_kind != repair_kind:
                        block = next_wo(w)
                r = have.get((a.act_seq, party, w.wo_seq if w else None))
                e = Exp(a, party, pname, r.point_kind if r else kind, nm(r.point_kind if r else kind, s) or "", w.wo_seq if w else None,
                        (r.block_wo_seq or block) if r else block, r)
                e.set_status(nm(r.status, s) if r else "미도래")
                out.append(e)
    return out


def _new_run(e: Exp, s: Session) -> QiItpPointRun:
    r = QiItpPointRun(act_seq=e.act.act_seq, insp_party=e.party, point_kind=e.kind, wo_seq=e.wo_seq, block_wo_seq=e.block_wo_seq,
                      status=cd("5505", "미도래", s))
    s.add(r)
    s.flush()
    e.run = r
    return r


def point_sync(itp_seq: int, *, reconcile: bool = False, session: Session | None = None) -> dict:
    """확정 ITP의 실행 행을 맞춘다. 없는 행을 `미도래`로 만들고, `미도래` 행의 막는 작업지시가 비었으면 채운다.
    `reconcile=True`(새 Rev 확정): `미도래` 행의 구분·막는 작업지시를 ITP 값으로 고치고, 있어야 할 행이 아닌 `미도래` 행을 지운다. 진행된 행은 그대로.
    반환 `{created, updated, deleted}`. 유효하지 않은 ITP는 아무것도 하지 않는다."""
    from .itp_services import itp_effective

    s = sess(session)
    itp = s.get(QiItp, itp_seq)
    out = {"created": 0, "updated": 0, "deleted": 0}
    if itp is None or not itp_effective(itp, s):
        return out
    first = cd("5505", "미도래", s)
    exps = expected_runs(itp, s)
    keep: set[int] = set()
    for e in exps:
        if e.run is None:
            _new_run(e, s)
            out["created"] += 1
        elif e.run.status == first:
            kind = getattr(e.act, {v: k for k, v in PARTY_COLS.items()}[e.party_name])
            block = _block_of(e.act, e.run.wo_seq, kind, s) if reconcile else (e.run.block_wo_seq or e.block_wo_seq)
            if reconcile and e.run.point_kind != kind:
                e.run.point_kind = kind
                out["updated"] += 1
            if e.run.block_wo_seq != block:
                e.run.block_wo_seq = block
                out["updated"] += 1
        keep.add(e.run.run_seq)
    if reconcile:
        acts = [a.act_seq for a in s.scalars(select(QiItpAct).where(QiItpAct.itp_seq == itp_seq))]
        for r in s.scalars(select(QiItpPointRun).where(QiItpPointRun.act_seq.in_(acts or [-1]))):
            if r.run_seq not in keep and r.status == first:
                s.delete(r)
                out["deleted"] += 1
    s.flush()
    return out


def _block_of(act: QiItpAct, wo_seq: int | None, kind: str | None, s: Session) -> int | None:
    if wo_seq is None or kind != cd("5502", "H", s):
        return None
    itp = s.get(QiItp, act.itp_seq)
    blocks = {n: cd("5504", n, s) for n in ("이 공정 시작", "다음 공정 시작")}
    if act.block_target == blocks["이 공정 시작"]:
        return wo_seq
    if act.block_target == blocks["다음 공정 시작"] and nm(act.act_kind, s) != "보수(발생 시)":
        wos = [w for w in _wos_of_plan(itp.plan_seq, s) if not _is_rework(w, s)]
        me = next((w for w in wos if w.wo_seq == wo_seq), None)
        later = sorted({w.step_no for w in wos if me is not None and me.step_no is not None and w.step_no is not None and w.step_no > me.step_no})
        if later:
            return next((w.wo_seq for w in wos if w.step_no == later[0]), None)
    return None


def ensure_run(act_seq: int, insp_party: str, wo_seq: int | None, *, session: Session | None = None) -> QiItpPointRun | None:
    """(활동, 주체, 작업지시)의 실행 행. 없고 있어야 할 행이면 만든다(`미도래`). 있어야 할 행이 아니면 None.
    `insp_party`는 6032 코드값이나 이름."""
    s = sess(session)
    act = s.get(QiItpAct, act_seq)
    if act is None:
        return None
    party = insp_party if (len(str(insp_party)) == 7 and str(insp_party).isdigit()) else cd("6032", insp_party, s)
    r = s.scalars(select(QiItpPointRun).where(QiItpPointRun.act_seq == act_seq, QiItpPointRun.insp_party == party,
                                              QiItpPointRun.wo_seq.is_(None) if wo_seq is None else QiItpPointRun.wo_seq == wo_seq)).first()
    if r is not None:
        return r
    itp = s.get(QiItp, act.itp_seq)
    for e in expected_runs(itp, s):
        if e.act.act_seq == act_seq and e.party == party and e.wo_seq == wo_seq:
            return _new_run(e, s)
    return None


# ================================================================ hold_check · insp_points


def _wo_no(wo_seq: int | None, s: Session) -> str | None:
    w = s.get(WoWorkorder, wo_seq) if wo_seq else None
    return w.erp_wo_no if w else None


def _req(req_seq: int | None, s: Session) -> QiReq | None:
    return s.get(QiReq, req_seq) if req_seq else None


def hold_check_impl(wo_seq: int, s: Session) -> dict:
    """7.2절 판정. `services.hold_check`의 본문(그 docstring이 계약이다)."""
    from .itp_services import itp_effective, itp_of_plan
    from .services import QiReject

    w = s.get(WoWorkorder, wo_seq) if wo_seq is not None else None
    if w is None:
        raise QiReject("not_found", "없는 작업지시입니다.")
    itp = itp_of_plan(w.plan_seq, s)
    if not itp_effective(itp, s):  # 1
        return {"waiting": True, "points": [], "message": f"ITP 미확정 {itp.itp_no if itp else '없음'}", "itp_no": itp.itp_no if itp else None}
    done = ("완료", "면제")
    pts = []
    for e in expected_runs(itp, s):  # 2·4 (재작업지시는 `보수(발생 시)` 활동의 행이 그 재작업지시를 막는다)
        if e.block_wo_seq != wo_seq or e.kind_name != "H" or e.status_name in done:
            continue
        rq = _req(e.run.req_seq if e.run else None, s)
        p = s.get(MdProc, e.act.proc_seq) if e.act.proc_seq else None
        pts.append({"run_seq": e.run.run_seq if e.run else None, "act_no": e.act.sort_no, "act_name": e.act.act_name,
                    "point_kind": e.kind, "point_kind_name": e.kind_name, "insp_party": e.party, "insp_party_name": e.party_name,
                    "proc_cd": p.proc_cd if p else None, "wo_no": _wo_no(e.wo_seq, s), "wo_seq": e.wo_seq,
                    "status": e.run.status if e.run else cd("5505", "미도래", s), "status_name": e.status_name,
                    "req_no": rq.req_no if rq else None, "req_at": rq.requested_at if rq else None})
    pts.sort(key=lambda p: (p["act_no"], p["insp_party"]))
    if not pts:  # 5
        return {"waiting": False, "points": [], "message": "", "itp_no": itp.itp_no}
    first = pts[0]
    msg = f"H 포인트 대기: {first['act_name']}({first['insp_party_name']})"  # 3
    if len(pts) > 1:
        msg += f" 외 {len(pts) - 1}건"
    return {"waiting": True, "points": pts, "message": msg, "itp_no": itp.itp_no}


def _insp_no(insp_seq: int | None, s: Session) -> str | None:
    i = s.get(QiInsp, insp_seq) if insp_seq else None
    return i.insp_no if i else None


def _point_dict(e: Exp, s: Session) -> dict:
    rq = _req(e.run.req_seq if e.run else None, s)
    return {"insp_party": e.party, "insp_party_name": e.party_name, "point_kind": e.kind, "point_kind_name": e.kind_name,
            "status": e.run.status if e.run else cd("5505", "미도래", s), "status_name": e.status_name,
            "insp_no": _insp_no(e.run.insp_seq if e.run else None, s), "run_seq": e.run.run_seq if e.run else None,
            "wo_seq": e.wo_seq, "block_wo_seq": e.block_wo_seq, "req_no": rq.req_no if rq else None,
            "done_at": e.run.done_at if e.run else None, "waive_reason": e.run.waive_reason if e.run else None}


def _act_dict(a: QiItpAct, s: Session, items: dict) -> dict:
    it = items.get(a.insp_item_seq)
    return {"act_seq": a.act_seq, "sort_no": a.sort_no, "act_name": a.act_name, "act_kind": a.act_kind, "act_kind_name": nm(a.act_kind, s),
            "insp_item_seq": a.insp_item_seq, "insp_item_cd": it.insp_item_cd if it else None,
            "insp_item_name": it.insp_item_name if it else None, "block_target": a.block_target, "block_target_name": nm(a.block_target, s),
            "std_ref": a.std_ref, "accept_text": a.accept_text, "hydro_factor": a.hydro_factor, "hold_min": a.hold_min}


def insp_points_impl(wo_seq: int, s: Session) -> list[dict]:
    """9.4절 `insp_points(wo_seq)`의 본문(`services.insp_points`의 docstring이 계약이다)."""
    from .itp_services import effective_acts, itp_effective, itp_of_plan

    w = s.get(WoWorkorder, wo_seq) if wo_seq is not None else None
    if w is None:
        return []
    itp = itp_of_plan(w.plan_seq, s)
    if not itp_effective(itp, s):
        return []
    items = {i.insp_item_seq: i for i in s.scalars(select(MdInspItem))}
    exps = expected_runs(itp, s)
    by_act: dict[int, dict] = {}
    order: list[int] = []
    rework = _is_rework(w, s)
    for e in exps:
        mine = e.wo_seq == wo_seq or e.wo_seq is None
        blocks_me = e.block_wo_seq == wo_seq and e.wo_seq != wo_seq and e.kind_name == "H"
        if not (mine or blocks_me):
            continue
        a = e.act
        if a.act_seq not in by_act:
            d = _act_dict(a, s, items)
            d["points"] = []
            if not mine:
                other = s.get(WoWorkorder, e.wo_seq)
                d["shown_for"] = "before" if (other and other.step_no is not None and w.step_no is not None and other.step_no < w.step_no) else "after"
                d["wo_no"] = _wo_no(e.wo_seq, s)
            by_act[a.act_seq] = d
            order.append(a.act_seq)
        by_act[a.act_seq]["points"].append(_point_dict(e, s))
    # 원작업지시 화면에서도 `보수(발생 시)` 활동을 보인다(재작업지시에서 실행, 5.1절 그림)
    if not rework:
        repair = cd("5503", "보수(발생 시)", s)
        for a in effective_acts(itp, s):
            if a.act_kind != repair:
                continue
            if a.act_seq in by_act or (a.proc_seq is not None and a.proc_seq != w.proc_seq):
                continue
            d = _act_dict(a, s, items)
            d["rework_only"] = True
            d["points"] = [{"insp_party": cd("6032", p, s), "insp_party_name": p, "point_kind": getattr(a, c), "point_kind_name": nm(getattr(a, c), s),
                            "status": None, "status_name": None, "insp_no": None, "run_seq": None, "wo_seq": None, "block_wo_seq": None,
                            "req_no": None, "done_at": None, "waive_reason": None}
                           for c, p in PARTY_COLS.items() if getattr(a, c)]
            by_act[a.act_seq] = d
            order.append(a.act_seq)
    out = [by_act[k] for k in order]
    out.sort(key=lambda d: d["sort_no"])
    return out


def runs_view(itp_seq: int, *, session: Session | None = None) -> list[dict]:
    """ITP의 실행 행(없는 행은 `run_seq` None의 `미도래`) — 05-02 [포인트 실행] 탭. 요청번호·통지 일시·입회 일시·연결 검사번호를 더한다."""
    from .itp_services import itp_effective

    s = sess(session)
    itp = s.get(QiItp, itp_seq)
    exps = expected_runs(itp, s) if itp is not None and itp_effective(itp, s) else []
    out = []
    for e in exps:
        rq = _req(e.run.req_seq if e.run else None, s)
        nt = s.get(QiNotice, e.run.notice_seq) if e.run and e.run.notice_seq else None
        out.append({"run_seq": e.run.run_seq if e.run else None, "act_seq": e.act.act_seq, "act_no": e.act.sort_no, "act_name": e.act.act_name,
                    "insp_party": e.party, "insp_party_name": e.party_name, "point_kind": e.kind, "point_kind_name": e.kind_name,
                    "wo_seq": e.wo_seq, "wo_no": _wo_no(e.wo_seq, s), "block_wo_seq": e.block_wo_seq, "block_wo_no": _wo_no(e.block_wo_seq, s),
                    "status": e.run.status if e.run else cd("5505", "미도래", s), "status_name": e.status_name,
                    "req_seq": rq.req_seq if rq else None, "req_no": rq.req_no if rq else None, "notice_at": nt.notice_at if nt else None,
                    "witness_at": nt.outcome_at if nt and nm(nt.outcome, s) in ("입회", "서류확인") else None,
                    "insp_seq": e.run.insp_seq if e.run else None, "insp_no": _insp_no(e.run.insp_seq if e.run else None, s),
                    "done_at": e.run.done_at if e.run else None, "waive_reason": e.run.waive_reason if e.run else None})
    out.sort(key=lambda r: (r["act_no"], r["wo_no"] or "", r["insp_party"]))
    return out


# ================================================================ 진행 바꾸기


def _set(r: QiItpPointRun, name: str, s: Session) -> None:
    r.status = cd("5505", name, s)


def req_refresh(req_seq: int | None, s: Session) -> None:
    """요청의 실행 행이 모두 완료·포기·면제면 요청 `완료`(7.3절 "완료")."""
    rq = _req(req_seq, s)
    if rq is None or nm(rq.status, s) in ("완료", "반려", "취소"):
        return
    runs = list(s.scalars(select(QiItpPointRun).where(QiItpPointRun.req_seq == rq.req_seq)))
    if runs and all(nm(r.status, s) in RUN_DONE for r in runs):
        rq.status = cd("5506", "완료", s)
        s.flush()


def point_complete(*, run_seq: int | None = None, act_seq: int | None = None, insp_party: str | None = None, wo_seq: int | None = None,
                   insp_seq: int | None = None, done_at: datetime | None = None, basis: str | None = None,
                   session: Session | None = None) -> dict | None:
    """검사 기록이 확정될 때 그 포인트 실행을 `완료`로 바꾼다(7.5절 "확정의 한 트랜잭션: … 실행 행 완료, 요청 갱신", 7.4절 입회확인 확정).
    **검사 기록·부적합 에이전트가 부른다.** 커밋하지 않는다.

    - 행 찾기: `run_seq`, 또는 (`act_seq`, `insp_party`(6032 코드값·이름), `wo_seq`). 행이 아직 없고 있어야 할 행이면 만든 뒤 바꾼다(`ensure_run`).
      있어야 할 행이 아니면(활동에 그 주체의 포인트가 없음, ITP가 유효하지 않음) None — 부른 쪽은 경고만 남긴다.
    - `insp_seq` = 완료시킨 확정 검사 기록(자체 기록, 또는 외부 주체면 입회확인 기록). 공인검사원 동의처럼 검사 기록이 아닌 근거로 끝낼 때는
      `insp_seq` 없이 `basis`(근거 글, 예 "부적합 동의 NCR-2026-0031")를 준다(7.13절 7: 동의 기록이 그 H 포인트의 기록).
    - `done_at`(기본 지금). 이미 `완료`면 `insp_seq`·`done_at`만 새 값으로(정정 확정). `포기`·`면제` 행에 기록이 오면 `완료`로 바꾼다(기록이 우선).
    - 연결한 통지(`notice_seq`)가 있고 입회결과가 `대기`면 `입회`로. 요청의 행이 모두 끝나면 요청 `완료`.
    반환: 실행 행 dict(`status_name` 포함) 또는 None.
    """
    s = sess(session)
    r = s.get(QiItpPointRun, run_seq) if run_seq else None
    if r is None and act_seq is not None and insp_party is not None:
        r = ensure_run(act_seq, insp_party, wo_seq, session=s)
    if r is None:
        return None
    _set(r, "완료", s)
    r.insp_seq = insp_seq if insp_seq is not None else r.insp_seq
    r.done_at = (done_at or now()).replace(microsecond=0)
    if basis and insp_seq is None:
        r.waive_reason = basis.strip()[:200]  # 근거 글(정함: 칸이 따로 없어 포기·면제 사유 칸에 둔다)
    nt = s.get(QiNotice, r.notice_seq) if r.notice_seq else None
    if nt is not None and nm(nt.outcome, s) == "대기":
        nt.outcome = cd("5508", "입회", s)
        nt.outcome_at = nt.outcome_at or r.done_at
    s.flush()
    req_refresh(r.req_seq, s)
    return {**row(r), "status_name": "완료"}


def point_uncomplete(insp_seq: int, *, session: Session | None = None) -> int:
    """검사 기록이 취소될 때(7.5절 "취소") 그 기록이 완료시킨 실행 행을 되돌린다: 요청이 있으면 `요청`, 없으면 `미도래`. 되돌린 행 수.
    **검사 기록 에이전트가 부른다.** 요청이 `완료`였으면 `검사중`으로 되돌린다."""
    s = sess(session)
    n = 0
    for r in s.scalars(select(QiItpPointRun).where(QiItpPointRun.insp_seq == insp_seq)):
        _set(r, "요청" if r.req_seq else "미도래", s)
        r.insp_seq = None
        r.done_at = None
        rq = _req(r.req_seq, s)
        if rq is not None and nm(rq.status, s) == "완료":
            rq.status = cd("5506", "검사중", s)
        n += 1
    s.flush()
    return n


def _run(run_seq: int, s: Session) -> QiItpPointRun:
    r = s.get(QiItpPointRun, run_seq) if run_seq else None
    if r is None:
        raise NotFound("포인트 실행 행이 없습니다. 다시 조회하십시오.")
    return r


def _ctx_of(r: QiItpPointRun, s: Session) -> tuple[QiItpAct, QiItp, WoWorkorder | None]:
    a = s.get(QiItpAct, r.act_seq)
    itp = s.get(QiItp, a.itp_seq)
    return a, itp, (s.get(WoWorkorder, r.wo_seq) if r.wo_seq else None)


def _need_run_plant(actor: Actor | None, r: QiItpPointRun, s: Session) -> None:
    """포기·면제는 부르는 사람의 **쓰기 공장**이 그 포인트(작업지시, 없으면 요청·ITP)의 공장이어야 한다(403). 시스템 호출(`who` 없음)·설치 관리자는 건너뛴다.
    화면 말고 다른 경로로 불려도 닫히게 처리 입구에서 본다."""
    if actor is None or actor.who is None:
        return
    from ..sy.services import data_scope, is_super

    if is_super(actor.who):
        return
    plant = None
    if r.wo_seq:
        w = s.get(WoWorkorder, r.wo_seq)
        plant = w.plant_seq if w else None
    if plant is None and r.req_seq:
        rq = s.get(QiReq, r.req_seq)
        plant = rq.plant_seq if rq else None
    if plant is None:
        a = s.get(QiItpAct, r.act_seq)
        itp = s.get(QiItp, a.itp_seq) if a else None
        plant = itp.plant_seq if itp else None
    if plant is None or plant not in data_scope(actor.who, "공장", session=s)["write"]:
        raise Forbidden("이 공장의 처리 데이터 권한이 없습니다.", code="forbidden")


def point_waive(run_seq: int, reason: str, *, actor: Actor | None = None, at: datetime | None = None,
                session: Session | None = None) -> dict:
    """[입회 없이 진행](7.3절 "W·SW 포기", 5.12절 규칙 ③): W·SW만(H는 409 `hold_no_waive`), 약속 시각(없으면 요청의 희망 일시) +
    `qi.w_wait_h`(24시간)가 지났을 때(409 `wait_not_over`), 사유★(422 `need_reason`). 기능 `QI.WAIVE`. 실행 행 `포기`, 통지의 입회결과
    `포기(기한경과)`, `QI-W-WAIVED`(품질책임자, 반장). 자체 포인트는 포기하지 않는다(409 `not_external`)."""
    s = sess(session)
    need(actor, "QI.WAIVE", s, "입회 없이 진행할")
    r = _run(run_seq, s)
    _need_run_plant(actor, r, s)
    kind = nm(r.point_kind, s)
    if kind == "H":
        raise Conflict("H 포인트는 입회 없이 진행할 수 없습니다(7.2절). 발주처 서면 면제만 받을 수 있습니다.", code="hold_no_waive")
    if kind not in ("W", "SW"):
        raise Conflict(f"{kind} 포인트는 입회 없이 진행할 대상이 아닙니다(W·SW만).", code="not_witness_point")
    if nm(r.insp_party, s) == "자체":
        raise Conflict("자체 포인트는 포기할 수 없습니다.", code="not_external")
    if nm(r.status, s) in RUN_DONE:
        raise Conflict(f"이미 끝난 포인트입니다({nm(r.status, s)}).", code="bad_state")
    if not (reason or "").strip():
        raise Invalid("사유를 넣으십시오.", [FieldError("params", None, "reason", "필수 항목입니다.")], code="need_reason")
    nt = s.get(QiNotice, r.notice_seq) if r.notice_seq else s.scalars(select(QiNotice).where(QiNotice.run_seq == r.run_seq)
                                                                       .order_by(QiNotice.notice_seq.desc())).first()
    rq = _req(r.req_seq or (nt.req_seq if nt else None), s)
    base = (nt.appoint_at if nt and nt.appoint_at else None) or (rq.want_at if rq else None)
    t = (at or now())
    wait = env_int("qi.w_wait_h", 24, session=s)
    if base is None or t < base + timedelta(hours=wait):
        until = (base + timedelta(hours=wait)) if base else None
        raise Conflict(f"약속 시각 + {wait}시간이 지나야 입회 없이 진행할 수 있습니다" + (f"({until:%m-%d %H:%M} 뒤)." if until else "."),
                       code="wait_not_over")
    _set(r, "포기", s)
    r.waive_reason, r.waived_by, r.done_at = reason.strip()[:200], (actor.worker_or_zero if actor else 0), t
    if nt is not None:
        nt.outcome, nt.outcome_at, nt.outcome_reason = cd("5508", "포기(기한경과)", s), t, reason.strip()[:200]
    s.flush()
    req_refresh(r.req_seq, s)
    a, itp, w = _ctx_of(r, s)
    notify("QI-W-WAIVED", group_users("QAMGR", itp.plant_seq, s) + leader_user(w.crew_seq if w else None, s),
           {"plant_seq": itp.plant_seq, "ref_table": "qi_itp_point_run", "ref_seq": r.run_seq, "sec_grade": itp.sec_grade},
           {"act_name": a.act_name, "party": nm(r.insp_party, s), "reason": reason.strip()}, f"WAIVE:{r.run_seq}", s=s)
    return {**row(r), "status_name": "포기"}


_PARTIAL = re.compile(r"^\s*일부 입회\s*[—-]\s*(\S+)\s*$")


def _partial_attended(r: QiItpPointRun, reason: str, s: Session) -> str | None:
    """SW "일부 입회" 닫기(7.3절 "SW")의 근거를 확인한다: 사유가 "일부 입회 — {요청번호}"이고, 그 요청이 **같은 활동의 다른 요청**이며 같은 주체가
    **실제로 입회했거나(입회·서류확인 기록, 입회확정·완료) ** 이 행이 속한 요청에는 입회 기록이 없을 때. 맞으면 입회한 요청번호, 아니면 None."""
    m = _PARTIAL.match(reason or "")
    if not m or nm(r.point_kind, s) != "SW":
        return None
    other = s.scalars(select(QiReq).where(QiReq.req_no == m.group(1))).first()
    if other is None or other.req_seq == r.req_seq or other.act_seq != r.act_seq:
        return None
    attended = ("입회", "서류확인")
    done_runs = s.scalars(select(QiItpPointRun).where(QiItpPointRun.req_seq == other.req_seq, QiItpPointRun.act_seq == r.act_seq,
                                                      QiItpPointRun.insp_party == r.insp_party)).all()
    notes = s.scalars(select(QiNotice).where(QiNotice.req_seq == other.req_seq, QiNotice.insp_party == r.insp_party)).all()
    if not (any(nm(x.status, s) in ("입회확정", "완료") for x in done_runs) or any(nm(n.outcome, s) in attended for n in notes)):
        return None
    mine = s.scalars(select(QiNotice).where(QiNotice.run_seq == r.run_seq)).all()
    if any(nm(n.outcome, s) in attended for n in mine):  # 이 행에도 입회 기록이 있으면 일부 입회로 닫을 일이 아니다
        return None
    return other.req_no


def point_exempt(run_seq: int, reason: str, attach_group_seq: int | None = None, *, owner_witness_seq: int | None = None,
                 actor: Actor | None = None, at: datetime | None = None, session: Session | None = None) -> dict:
    """[면제 기록](7.3절 "면제"·"SW", 개요 4.5절): **발주처가 서면으로** 입회를 면제했을 때. 외부 주체의 행만(409 `not_external`), 사유★, 기능 `QI.NOTICE`
    (검사원·품질책임자, 8.2절). 실행 행 `면제`(사유·근거 묶음·확정자), 통지의 입회결과 `면제(서면)`. H도 면제받을 수 있다(포기가 아니라 상대의 서면 결정).

    - 근거 서면(정함, 닫는 쪽): 첨부 파일 1개 이상(422 `need_document`)과 **그 서면을 낸 발주처 입회자**(05-18 명부, 주체 `발주처`; 422 `need_witness`·`bad_value`).
      입회자의 이름을 사유 뒤에 남긴다. 공인검사원의 행도 마찬가지다 — 면제는 발주처의 결정이므로 공인검사원 자신의 서면으로는 닫지 못한다.
    - SW "일부 입회"는 서면 없이 닫는다. 단 사유가 "일부 입회 — {입회한 요청번호}"이고 그 요청이 같은 활동의 다른 요청으로 실제 입회(입회·서류확인·입회확정·완료)가
      있었으며, 이 행에는 입회 기록이 없고, 하는 사람이 품질책임자 기능(`QI.WAIVE`)이 있을 때만(`_partial_attended`). 하나라도 어긋나면 서면 면제 규칙을 따른다.
    """
    s = sess(session)
    need(actor, "QI.NOTICE", s, "면제를 기록할")
    r = _run(run_seq, s)
    _need_run_plant(actor, r, s)
    if nm(r.insp_party, s) == "자체":
        raise Conflict("자체 포인트는 면제 대상이 아닙니다(발주처의 서면 면제).", code="not_external")
    if nm(r.status, s) in RUN_DONE:
        raise Conflict(f"이미 끝난 포인트입니다({nm(r.status, s)}).", code="bad_state")
    if not (reason or "").strip():
        raise Invalid("사유를 넣으십시오.", [FieldError("params", None, "reason", "필수 항목입니다.")], code="need_reason")
    why = reason.strip()
    partial = _partial_attended(r, why, s) if (actor is None or actor.can("QI.WAIVE", s)) else None
    if partial is None:
        if not (attach_group_seq and files_in(attach_group_seq, s)):
            raise Invalid("발주처의 면제 서면을 첨부하십시오.", [FieldError("head", None, "attach_group_seq", "서면이 필요합니다.")], code="need_document")
        w = s.get(QiWitness, int(owner_witness_seq)) if owner_witness_seq not in (None, "") else None
        if w is None:
            raise Invalid("면제 서면을 낸 발주처 입회자를 외부입회자 명부(05-18)에서 고르십시오.",
                          [FieldError("params", None, "witness_seq", "필수 항목입니다.")], code="need_witness")
        if nm(w.insp_party, s) != "발주처":
            raise Invalid("면제는 발주처의 서면 결정입니다. 발주처 입회자를 고르십시오.", [FieldError("params", None, "witness_seq", "발주처가 아닙니다.")],
                          code="bad_value")
        why = f"{why} / 발주처 서면: {w.witness_name}"[:200]
    t = at or now()
    _set(r, "면제", s)
    r.waive_reason, r.waive_attach_group_seq, r.waived_by, r.done_at = why[:200], attach_group_seq or None, (actor.worker_or_zero if actor else 0), t
    nt = s.get(QiNotice, r.notice_seq) if r.notice_seq else s.scalars(select(QiNotice).where(QiNotice.run_seq == r.run_seq)
                                                                       .order_by(QiNotice.notice_seq.desc())).first()
    if nt is not None:
        nt.outcome, nt.outcome_at, nt.outcome_reason = cd("5508", "면제(서면)", s), t, why[:200]
        if attach_group_seq and not nt.attach_group_seq:
            nt.attach_group_seq = attach_group_seq
    s.flush()
    req_refresh(r.req_seq, s)
    return {**row(r), "status_name": "면제"}


def point_add_rework(plan_seq: int, wo_seq: int, *, consent_at: datetime | None = None, consent_basis: str | None = None,
                     cond_note: str | None = None, session: Session | None = None) -> list[dict]:
    """재작업지시의 `보수(발생 시)` 실행 행을 주체마다 만든다(7.1절 "재작업지시", 7.13절 7). **부적합 에이전트의 `ncr_rework_linked`가 부른다.**
    이미 있으면 그대로 둔다. `consent_at`이 있으면(공인검사원 동의 `동의`) 공인검사원 H 행을 바로 `완료`(`insp_seq` 없이, `done_at` = 동의 일시,
    근거 글 `consent_basis`)로 한다. `cond_note`(조건부동의의 조건)가 있으면 공인검사원 행의 `cond_note`에 덧붙인다(7.12절). 그 활동이 ITP에 없거나 ITP가 유효하지 않으면 빈 목록(부른 쪽이 경고만 남긴다). 반환: 행 dict들."""
    from .itp_services import itp_effective, itp_of_plan

    s = sess(session)
    itp = itp_of_plan(plan_seq, s)
    if not itp_effective(itp, s):
        return []
    out = []
    for e in expected_runs(itp, s):
        if e.wo_seq != wo_seq or nm(e.act.act_kind, s) != "보수(발생 시)":
            continue
        r = e.run or _new_run(e, s)
        if cond_note and e.party_name == "공인검사원":
            r.cond_note = cond_note[:500]
        if consent_at is not None and e.party_name == "공인검사원" and e.kind_name == "H" and nm(r.status, s) not in RUN_DONE:
            point_complete(run_seq=r.run_seq, done_at=consent_at, basis=consent_basis or "공인검사원 동의", session=s)
        out.append({**row(r), "status_name": nm(r.status, s)})
    return out
