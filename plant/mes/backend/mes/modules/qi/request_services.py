"""05 검사 요청·접수·입회 통지와 외부 입회의 대리 기록 — MES 05 7.3절, 7.4절, 5.2·5.8·5.12·5.13절, 6.4절 `qi_req`·`qi_req_target`·`qi_notice`.

세션 규약은 `mes/core.py` 머리말과 같다. 거절은 `plant_common.errors`(코드는 `code`). 이 파일은 `mes.core`를 import하지 않는다.

## 검사 요청 (7.3절, 5.2절, 요청 상태 5506)

```
[요청](QI.REQ) → 요청 ─[접수](QI.REQ.ACCEPT)→ 접수 ─(통지 기록)→ 통지중 ─(첫 검사 기록 작성: req_mark_inspecting)→ 검사중 ─(실행 행 모두 끝)→ 완료
요청 ─[취소](요청자, 접수 전)→ 취소.   요청·접수·통지중 ─[반려](검사원, 사유★)→ 반려
```

- 대상 활동은 그 작업지시와 다음 공정 작업지시의 활동 중 **자체 포인트가 있거나 외부 H·W·SW가 있는 것**(5.2절). 요청의 작업지시는 그 활동의
  작업지시다(P50 패널에서 P70 RT를 요청하면 요청은 P70 작업지시의 것, 7.20절 `QR202701080002`). 공정에 매지 않은 활동은 부른 작업지시.
- 같은 작업지시·활동·대상(이음이 겹치거나, 대상 구분이 같은 작업지시·품목)의 열린 요청(요청·접수·통지중·검사중)이 있으면 409 `duplicate`(규칙 ③).
- 희망 일시가 통지 기한보다 가까우면 경고 "외부 입회 통지 기한 부족 — 검사원과 일정 조정"(막지 않음, 규칙 ②).
- 저장하면 `QR` 번호(`next_no('QI_REQ', 오늘)`), 활동의 `미도래` 실행 행 → `요청`(`req_seq`), `QI-REQ-NEW`(검사원 그룹, 검사실 작업반 POP 띠).
- 접수하면 외부 주체(공인검사원·발주처) 중 구분이 H·W·SW인 실행 행마다 `qi_notice`(입회결과 `대기`, 통지 기한 = 희망 일시 − `qi.notice_lead_h`(H)·
  `qi.notice_lead_w`(W·SW), 상대 = 그 프로젝트의 그 주체 입회자가 하나면 기본)를 만든다. 기한이 이미 지난 행은 `QI-NOTICE-DUE`(접수자, 품질책임자).
  `QI-REQ-ACCEPTED`(요청한 작업반).
- [통지 기록](QI.NOTICE): 통지방법★·상대★·통지 일시★ → 실행 행 `통지`, 요청 `통지중`. 통지문은 시스템 초안(`notice_draft`)을 고친 것. 기한이 지나도 넣을 수 있다.
  [입회 확정](QI.NOTICE): 약속 시각★ → 실행 행 `입회확정`(통지 기록이 먼저, 409 `not_notified`).
  [입회 없이 진행]·[면제 기록]은 `point_services.point_waive`·`point_exempt`.

## 외부 입회의 대리 기록 (7.4절, 5.8·5.13절)

`witness_save`: 연결할 자체 검사 기록★, 주체★(공인검사원·발주처), 입회자★(명부 또는 이름·소속 글), 입회방식★(입회·서류확인), 입회 일시★, 항목판정,
의견·조건, 서명본★(첨부 파일 1개 이상), 대리 기록자 = 로그인한 사람. 기능 `QI.WITNESS.PROXY`.

- 입회 사실은 그 실행 행의 `qi_notice`에 남긴다(입회자·입회결과(입회·서류확인)·결과 일시·서명본·기록자). 통지가 없으면(R 포인트 서류확인 등) 그 요청으로
  만든다. **요청이 없는 포인트는 409 `no_request`**(정함 — 통지 행이 요청에 매여 있다. 05-04 [신규 요청]으로 요청을 먼저 만든다).
- 입회확인 **검사 기록**(`qi_insp`, 검사방식 `입회확인`, 연결 검사번호 = 자체 기록)을 만들고 확정하는 것은 검사 기록 에이전트의 몫이다.
  그 에이전트가 `register_witness_confirm(fn)`으로 훅을 등록하면 `witness_save`·`witness_delete`·`witness_correct`가 부른다.
  훅이 없으면 입회 기록(통지 행)만 남기고 경고를 돌려준다(포인트는 `입회확정`에 머문다).
- [확정]은 연결한 자체 기록이 `확정`된 뒤에만(409 `self_not_confirmed`, 5.8절 규칙 ②).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.errors import Conflict, Errors, FieldError, Forbidden, Invalid, NotFound

from ..md.models import MdCrew, MdItem, MdPlant, MdProc
from ..sy.services import env_int, next_no, user_of_worker
from ..wo.models import WoPlan, WoWorkorder
from . import point_services as ps
from .cert_services import witness_candidates
from .common import (
    EXTERNAL, PARTY_COLS, REQ_OPEN, RUN_DONE, Actor, cd, claim, files_in, group_users, need, nm, notify, now, put_files,
    quality_crews, row, sess, to_dt, worker_name,
)
from .models import QiInsp, QiItp, QiItpAct, QiItpPointRun, QiNotice, QiReq, QiReqTarget, QiWitness

log = logging.getLogger("mes.qi")

REQ_FUNC, ACCEPT_FUNC, NOTICE_FUNC, PROXY_FUNC = "QI.REQ", "QI.REQ.ACCEPT", "QI.NOTICE", "QI.WITNESS.PROXY"
TARGET_KINDS = ("작업지시", "이음", "품목")
NOTICE_KINDS = ("H", "W", "SW")
WITNESS_WAYS = ("입회", "서류확인")

__all__ = [
    "req_form", "req_create", "req_accept", "req_reject", "req_cancel", "req_mark_inspecting", "req_mark_done", "req_row", "req_targets",
    "notices_of_req", "notice_record", "notice_appoint", "notice_draft", "witness_form", "witness_save", "witness_delete",
    "witness_correct", "register_witness_confirm", "witness_insp_of", "requestable_acts",
]


# ================================================================ 도우미


def _wo(wo_seq: Any, s: Session) -> WoWorkorder:
    w = s.get(WoWorkorder, int(wo_seq)) if wo_seq not in (None, "") else None
    if w is None:
        raise NotFound("없는 작업지시입니다.", code="not_found")
    return w


def _itp_of_wo(w: WoWorkorder, s: Session) -> QiItp | None:
    from .itp_services import itp_effective, itp_of_plan

    itp = itp_of_plan(w.plan_seq, s)
    return itp if itp_effective(itp, s) else None


def _lead(kind_name: str | None, s: Session) -> int:
    if kind_name == "H":
        return env_int("qi.notice_lead_h", 48, session=s)
    return env_int("qi.notice_lead_w", 24, session=s)


def _act_points(a: QiItpAct, s: Session) -> list[dict]:
    return [{"insp_party_name": p, "insp_party": cd("6032", p, s), "point_kind": getattr(a, c), "point_kind_name": nm(getattr(a, c), s)}
            for c, p in PARTY_COLS.items() if getattr(a, c)]


def _requestable(a: QiItpAct, s: Session) -> bool:
    for p in _act_points(a, s):
        if p["insp_party_name"] == "자체" or p["point_kind_name"] in NOTICE_KINDS:
            return True
    return False


def _ext_lead(a: QiItpAct, s: Session) -> int:
    leads = [_lead(p["point_kind_name"], s) for p in _act_points(a, s) if p["insp_party_name"] in EXTERNAL and p["point_kind_name"] in NOTICE_KINDS]
    return max(leads) if leads else 0


def requestable_acts(w: WoWorkorder, s: Session) -> list[dict]:
    """P05-02 위 칸: 이 작업지시와 다음 공정 작업지시의 활동 중 요청할 수 있는 것. `{act_seq, sort_no, act_name, act_kind_name, wo_seq(요청이 걸릴
    작업지시), wo_no, proc_cd, insp_item_seq, points[], lead_h}`."""
    itp = _itp_of_wo(w, s)
    if itp is None:
        return []
    exps = ps.expected_runs(itp, s)
    nxt = None
    for e in exps:  # 다음 공정 작업지시: 이 작업지시보다 순서가 큰 정규 작업지시 중 가장 앞
        if e.wo_seq and e.wo_seq != w.wo_seq:
            o = s.get(WoWorkorder, e.wo_seq)
            if o is not None and o.step_no is not None and w.step_no is not None and o.step_no > w.step_no and o.orig_wo_seq is None:
                if nxt is None or o.step_no < nxt.step_no:
                    nxt = o
    out, seen = [], set()
    for e in exps:
        if e.act.act_seq in seen or not _requestable(e.act, s):
            continue
        if e.wo_seq not in (w.wo_seq, None, nxt.wo_seq if nxt else -1):
            continue
        seen.add(e.act.act_seq)
        p = s.get(MdProc, e.act.proc_seq) if e.act.proc_seq else None
        target = e.wo_seq or w.wo_seq
        out.append({"act_seq": e.act.act_seq, "sort_no": e.act.sort_no, "act_name": e.act.act_name, "act_kind_name": nm(e.act.act_kind, s),
                    "wo_seq": target, "wo_no": s.get(WoWorkorder, target).erp_wo_no, "proc_cd": p.proc_cd if p else None,
                    "insp_item_seq": e.act.insp_item_seq, "points": _act_points(e.act, s), "lead_h": _ext_lead(e.act, s),
                    "next_proc": bool(nxt and e.wo_seq == nxt.wo_seq)})
    out.sort(key=lambda d: d["sort_no"])
    return out


def _joint_targets(wo_seq: int, insp_item_seq: int | None, s: Session) -> tuple[list[dict], str | None]:
    from ..wd import services as wd_s

    try:
        rows = wd_s.joint_nde_targets(wo_seq, insp_item_seq, session=s)
    except NotImplementedError:
        return [], "이음 검사 대상(04 joint_nde_targets) 미구현"
    return [{"joint_seq": r["joint_seq"], "joint_no": r["joint_no"], "repair_rev": r["repair_rev"], "stage": r.get("stage"),
             "stage_name": r.get("stage_name")} for r in rows], None


def req_targets(req_seq: int, s: Session) -> list[QiReqTarget]:
    return list(s.scalars(select(QiReqTarget).where(QiReqTarget.req_seq == req_seq).order_by(QiReqTarget.joint_no, QiReqTarget.repair_rev)))


def _target_text(rq: QiReq, s: Session) -> str:
    if rq.target_kind != "이음":
        return rq.target_kind
    ts_ = req_targets(rq.req_seq, s)
    if not ts_:
        return "이음"
    revs = {t.repair_rev for t in ts_}
    rev = f" R{ts_[0].repair_rev}" if len(revs) == 1 else ""
    if len(ts_) <= 3:
        return ", ".join(t.joint_no for t in ts_) + rev
    return f"{ts_[0].joint_no} ~ {ts_[-1].joint_no} ({len(ts_)}){rev}"


def _req(req_seq: Any, s: Session) -> QiReq:
    rq = s.get(QiReq, int(req_seq)) if req_seq not in (None, "") else None
    if rq is None:
        raise NotFound("없는 검사 요청입니다.", code="not_found")
    return rq


def _runs_of_req(rq: QiReq, s: Session) -> list[QiItpPointRun]:
    a = s.get(QiItpAct, rq.act_seq)
    out = []
    for p in _act_points(a, s):
        r = ps.ensure_run(a.act_seq, p["insp_party"], rq.wo_seq if a.proc_seq is not None else None, session=s)
        if r is not None:
            out.append(r)
    return out


def _req_target(rq: QiReq, s: Session) -> dict:
    return {"plant_seq": rq.plant_seq, "ref_table": "qi_req", "ref_seq": rq.req_seq,
            "sec_grade": s.get(WoWorkorder, rq.wo_seq).sec_grade if s.get(WoWorkorder, rq.wo_seq) else None}


def req_row(rq: QiReq, s: Session) -> dict:
    """요청 한 줄(05-04 위 시트, POP 목록). 통지 기한(`due_at`)은 통지하지 않은 통지 행 중 가장 이른 것."""
    w = s.get(WoWorkorder, rq.wo_seq)
    a = s.get(QiItpAct, rq.act_seq)
    p = s.get(MdProc, w.proc_seq) if w else None
    item = s.get(MdItem, w.item_seq) if w else None
    pending = [n.due_at for n in s.scalars(select(QiNotice).where(QiNotice.req_seq == rq.req_seq, QiNotice.notice_at.is_(None),
                                                                  QiNotice.outcome == cd("5508", "대기", s)))]
    due = min(pending) if pending else None
    d = row(rq)
    d.update(status_name=nm(rq.status, s), wo_no=w.erp_wo_no if w else None, proc_cd=p.proc_cd if p else None,
             proc_name=p.proc_name if p else None, item_name=item.item_name if item else None, act_no=a.sort_no if a else None,
             act_name=a.act_name if a else None, target_text=_target_text(rq, s), requested_by_name=worker_name(rq.requested_by, s),
             accepted_by_name=worker_name(rq.accepted_by, s), due_at=due, overdue=bool(due and due < now()),
             pjt_no=w.pjt_no if w else None, unit_no=w.unit_no if w else None)
    return d


# ================================================================ 요청


def req_form(wo_seq: int, *, call_seq: int | None = None, session: Session | None = None) -> dict:
    """P05-02를 열 때의 값(정함): 작업지시 머리, 요청할 수 있는 활동, 활동마다의 이음 후보, 희망 일시 기본값, 관리자호출의 메모 기본값."""
    s = sess(session)
    w = _wo(wo_seq, s)
    item = s.get(MdItem, w.item_seq)
    p = s.get(MdProc, w.proc_seq)
    acts = requestable_acts(w, s)
    warns: list[str] = []
    for a in acts:
        a["joints"], wmsg = _joint_targets(a["wo_seq"], a["insp_item_seq"], s) if a["insp_item_seq"] else ([], None)
        if wmsg and wmsg not in warns:
            warns.append(wmsg)
        a["want_at_default"] = (now() + timedelta(hours=a["lead_h"])).replace(second=0)
    note = None
    if call_seq:
        from ..pp.models import PpCall

        c = s.get(PpCall, call_seq)
        if c is not None:
            note = " ".join(x for x in (nm(c.call_reason, s), c.memo) if x) or None
    return {"wo": {"wo_seq": w.wo_seq, "erp_wo_no": w.erp_wo_no, "proc_cd": p.proc_cd if p else None, "proc_name": p.proc_name if p else None,
                   "item_no": item.item_no if item else None, "item_name": item.item_name if item else None},
            "itp_ok": _itp_of_wo(w, s) is not None, "acts": acts, "target_kinds": list(TARGET_KINDS), "call_seq": call_seq,
            "note_default": note, "now": now(), "warnings": warns}


def _dup(wo_seq: int, act_seq: int, kind: str, joints: set[int], s: Session) -> QiReq | None:
    open_ = [cd("5506", n, s) for n in REQ_OPEN]
    for rq in s.scalars(select(QiReq).where(QiReq.wo_seq == wo_seq, QiReq.act_seq == act_seq, QiReq.status.in_(open_))):
        if rq.target_kind != kind:
            continue
        if kind != "이음":
            return rq
        if joints & {t.joint_seq for t in req_targets(rq.req_seq, s)}:
            return rq
    return None


def req_create(data: dict, *, actor: Actor | None = None, session: Session | None = None) -> dict:
    """[요청](P05-02·05-04 [신규 요청], 7.3절). `data`: `wo_seq`★(패널의 작업지시), `act_seq`★, `target_kind`(작업지시·이음·품목, 기본 작업지시),
    `joints`([{joint_seq, joint_no?, repair_rev?, stage?}], 이음이면 1개 이상), `want_at`★, `note`, `call_seq`, `attach_group_seq` 또는 `files`
    ([{name, data_b64}] 사진). 기능 `QI.REQ`(작업자·반장은 자기 작업반의 작업지시 — POP은 단말 작업반, 관리 화면은 자기가 반장인 작업반과 배분 작업반을 대조. 접수 기능이 있는 사람은 조건 없음).
    반환 `{req_seq, req_no, status_name, wo_seq, warnings[]}`."""
    s = sess(session)
    need(actor, REQ_FUNC, s, "검사를 요청할")
    w0 = _wo(data.get("wo_seq"), s)
    errs = Errors()
    itp = _itp_of_wo(w0, s)
    if itp is None:
        raise Conflict("ITP가 확정되지 않아 검사를 요청할 수 없습니다.", code="itp_not_confirmed")
    acts = {a["act_seq"]: a for a in requestable_acts(w0, s)}
    try:
        act_seq = int(data.get("act_seq") or 0)
    except (TypeError, ValueError):
        act_seq = 0
    if act_seq not in acts:
        errs.add("head", None, "act_seq", "요청할 수 있는 ITP 활동을 고르십시오(이 공정·다음 공정의 자체 포인트 또는 외부 H·W·SW).")
    kind = (data.get("target_kind") or "작업지시").strip()
    if kind not in TARGET_KINDS:
        errs.add("head", None, "target_kind", "대상 구분은 작업지시·이음·품목 중 하나입니다.")
    want = to_dt(data.get("want_at"), "희망 일시", field="want_at")
    if want is None:
        errs.add("head", None, "want_at", "희망 일시는 필수 항목입니다.")
    joints = [j for j in (data.get("joints") or []) if j and j.get("joint_seq")]
    if kind == "이음" and not joints:
        errs.add("joints", None, "joint_seq", "대상 이음을 하나 이상 고르십시오.")
    note = (data.get("note") or "").strip()
    if len(note) > 500:
        errs.add("head", None, "note", "메모는 500자까지입니다.")
    errs.raise_if_any()
    a = acts[act_seq]
    w = s.get(WoWorkorder, a["wo_seq"])
    if actor is not None and actor.who is not None and not actor.can(ACCEPT_FUNC, s):
        # 8.2절 행 조건: `WORKER`·`FOREMAN`은 자기 작업반의 작업지시. POP은 단말의 작업반, 관리 화면은 자기가 반장인 작업반(검사원 등
        # 접수 기능이 있는 그룹은 조건이 없다). 패널의 작업지시나 요청이 걸릴 작업지시 중 하나가 자기 작업반이면 된다.
        mine = {actor.crew_seq} if actor.channel == "POP" else set(
            s.scalars(select(MdCrew.crew_seq).where(MdCrew.leader_worker_seq == actor.worker_seq))) if actor.worker_seq else set()
        mine.discard(None)
        if not mine & {w0.crew_seq, w.crew_seq}:
            raise Forbidden("다른 작업반의 작업지시는 요청할 수 없습니다.", code="other_crew")
    jset = {int(j["joint_seq"]) for j in joints}
    dup = _dup(w.wo_seq, act_seq, kind, jset, s)
    if dup is not None:
        raise Conflict(f"같은 대상의 열린 요청이 있습니다({dup.req_no}, {nm(dup.status, s)}).", code="duplicate", req_no=dup.req_no)
    warnings = []
    if a["lead_h"] and want < now() + timedelta(hours=a["lead_h"]):
        warnings.append("외부 입회 통지 기한 부족 — 검사원과 일정 조정")
    t = now()
    rq = QiReq(req_no=next_no("QI_REQ", t.date(), session=s) or f"QR{t:%Y%m%d%H%M%S}", plant_seq=w.plant_seq, wo_seq=w.wo_seq, act_seq=act_seq,
               target_kind=kind, want_at=want, status=cd("5506", "요청", s), requested_by=actor.worker_or_zero if actor else 0,
               requested_at=t, term_seq=actor.term_seq if actor else None, call_seq=int(data["call_seq"]) if data.get("call_seq") else None,
               note=note or None)
    s.add(rq)
    s.flush()
    g = data.get("attach_group_seq")
    g = put_files(data.get("files"), group=int(g) if g else None, grade=w.sec_grade, table="qi_req", seq=rq.req_seq, s=s)
    if g:
        claim(g, "qi_req", rq.req_seq, s)
        rq.attach_group_seq = g
    for j in joints:
        _add_joint(rq, j, s)
    open_ = {cd("5506", n, s) for n in REQ_OPEN}
    for r in _runs_of_req(rq, s):
        old = s.get(QiReq, r.req_seq) if r.req_seq else None
        if nm(r.status, s) == "미도래":
            ps._set(r, "요청", s)
            r.req_seq = rq.req_seq
        elif nm(r.status, s) not in RUN_DONE and (old is None or old.status not in open_):
            r.req_seq = rq.req_seq
    s.flush()
    recips = group_users("INSPECTOR", w.plant_seq, s) + [("C", c) for c in quality_crews(w.plant_seq, s)]
    notify("QI-REQ-NEW", recips, _req_target(rq, s), {"req_no": rq.req_no, "wo_no": w.erp_wo_no, "act_name": a["act_name"],
                                                    "want_at": f"{want:%m-%d %H:%M}"}, f"REQ:{rq.req_no}", s=s)
    return {"req_seq": rq.req_seq, "req_no": rq.req_no, "status_name": "요청", "wo_seq": w.wo_seq, "warnings": warnings}


def _add_joint(rq: QiReq, j: dict, s: Session) -> None:
    js = int(j["joint_seq"])
    no, rev, stage = j.get("joint_no"), j.get("repair_rev"), j.get("stage")
    if not no or rev is None:
        from ..wd import services as wd_s

        info = wd_s.joint_get(js, session=s)
        if info is None:
            raise Invalid("없는 이음입니다.", [FieldError("joints", None, "joint_seq", "없는 이음입니다.")], code="bad_value")
        no, rev = no or info["joint_no"], rev if rev is not None else info.get("repair_rev", 0)
    if not stage:
        stage = cd("4508", "용접뒤", s)
    elif not (len(str(stage)) == 7 and str(stage).isdigit()):
        stage = cd("4508", str(stage), s)
    if s.get(QiReqTarget, (rq.req_seq, js)) is None:
        s.add(QiReqTarget(req_seq=rq.req_seq, joint_seq=js, joint_no=str(no)[:30], repair_rev=int(rev or 0), stage=stage))
        s.flush()


def _crew_of_req(rq: QiReq, s: Session) -> int | None:
    if rq.term_seq:
        from ..sy.models import SyPopTerminal

        t = s.get(SyPopTerminal, rq.term_seq)
        if t is not None:
            return t.crew_seq
    w = s.get(WoWorkorder, rq.wo_seq)
    return w.crew_seq if w else None


def notice_draft(n: QiNotice, s: Session) -> str:
    """통지문 초안(5.12절 [통지 기록]): 프로젝트·호기·품명·활동·포인트·희망 시각·장소·연락처. 담당이 고쳐 메일·서면에 붙인다."""
    rq = s.get(QiReq, n.req_seq)
    w = s.get(WoWorkorder, rq.wo_seq) if rq else None
    plan = s.get(WoPlan, w.plan_seq) if w else None
    a = s.get(QiItpAct, rq.act_seq) if rq else None
    item = s.get(MdItem, w.item_seq) if w else None
    plant = s.get(MdPlant, rq.plant_seq) if rq else None
    wit = s.get(QiWitness, n.witness_seq) if n.witness_seq else None
    contact = worker_name(rq.accepted_by, s) if rq else None
    lines = [f"[입회 통지] {rq.req_no if rq else ''}",
             f"수신: {wit.witness_name if wit else nm(n.insp_party, s)}",
             f"프로젝트: {(plan.pjt_no if plan else '') or ''} {(plan.pjt_name if plan else '') or ''}".rstrip(),
             f"호기·품명: {(plan.unit_name if plan else '') or ''} / {(item.item_name if item else '') or ''}",
             f"작업지시: {w.erp_wo_no if w else ''}",
             f"활동: {a.sort_no if a else ''} {a.act_name if a else ''} — {nm(n.insp_party, s)} {nm(n.point_kind, s)}",
             f"희망 일시: {rq.want_at:%Y-%m-%d %H:%M}" if rq else "",
             f"장소: {plant.plant_name if plant else ''}",
             f"연락처: {contact or ''}"]
    return "\n".join(x for x in lines if x)


def req_accept(req_seq: int, *, actor: Actor | None = None, session: Session | None = None) -> dict:
    """[접수](QI.REQ.ACCEPT, 7.3절 "접수"). `요청`만(409 `bad_state`). 외부 H·W·SW 실행 행마다 통지 행을 만들고 기한이 지난 것은 `QI-NOTICE-DUE`.
    반환 `{req_seq, req_no, status_name, notices: [notice_seq…], overdue: n}`."""
    s = sess(session)
    need(actor, ACCEPT_FUNC, s, "검사 요청을 접수할")
    rq = _req(req_seq, s)
    if nm(rq.status, s) != "요청":
        raise Conflict(f"'요청' 상태만 접수할 수 있습니다(지금 {nm(rq.status, s)}).", code="bad_state")
    t = now()
    rq.status, rq.accepted_by, rq.accepted_at = cd("5506", "접수", s), (actor.worker_or_zero if actor else 0), t
    s.flush()
    w = s.get(WoWorkorder, rq.wo_seq)
    made, overdue = [], []
    for r in _runs_of_req(rq, s):
        pname, kname = nm(r.insp_party, s), nm(r.point_kind, s)
        if pname not in EXTERNAL or kname not in NOTICE_KINDS:
            continue
        if s.scalars(select(QiNotice).where(QiNotice.req_seq == rq.req_seq, QiNotice.run_seq == r.run_seq)).first() is not None:
            continue
        cands = witness_candidates(pname, w.pjt_no if w else None, session=s)
        n = QiNotice(req_seq=rq.req_seq, run_seq=r.run_seq, insp_party=r.insp_party, point_kind=r.point_kind,
                     witness_seq=cands[0].witness_seq if len(cands) == 1 else None, due_at=rq.want_at - timedelta(hours=_lead(kname, s)),
                     outcome=cd("5508", "대기", s), recorded_by=actor.worker_or_zero if actor else 0)
        s.add(n)
        s.flush()
        if nm(r.status, s) not in RUN_DONE:
            r.notice_seq = n.notice_seq
        made.append(n.notice_seq)
        if n.due_at < t:
            overdue.append(n)
    s.flush()
    for n in overdue:
        _notice_due_alert(n, rq, s, accepted_user=actor.user_seq if actor else None)
    a = s.get(QiItpAct, rq.act_seq)
    acc = (actor.user_seq if actor else None)
    notify("QI-REQ-ACCEPTED", [("C", c) for c in [_crew_of_req(rq, s)] if c], _req_target(rq, s),
           {"req_no": rq.req_no, "accepted_by": worker_name(rq.accepted_by, s) or (str(acc) if acc else "")}, f"REQACC:{rq.req_no}", s=s)
    return {"req_seq": rq.req_seq, "req_no": rq.req_no, "status_name": "접수", "notices": made, "overdue": len(overdue),
            "act_name": a.act_name if a else None}


def _notice_due_alert(n: QiNotice, rq: QiReq, s: Session, *, accepted_user: int | None = None) -> None:
    acc = accepted_user or (user_of_worker(rq.accepted_by, session=s) if rq.accepted_by else None)
    recips = ([("U", acc)] if acc else []) + group_users("QAMGR", rq.plant_seq, s)
    notify("QI-NOTICE-DUE", recips, _req_target(rq, s), {"req_no": rq.req_no, "party": nm(n.insp_party, s), "point_kind": nm(n.point_kind, s),
                                                        "due_at": f"{n.due_at:%m-%d %H:%M}"}, f"NOTICE:{n.notice_seq}", s=s)


def _back_to_first(rq: QiReq, s: Session) -> None:
    for r in s.scalars(select(QiItpPointRun).where(QiItpPointRun.req_seq == rq.req_seq)):
        if nm(r.status, s) in ("요청", "통지", "입회확정"):
            ps._set(r, "미도래", s)
            r.notice_seq = None
        if nm(r.status, s) not in RUN_DONE:
            r.req_seq = None
    s.flush()


def req_reject(req_seq: int, reason: str, *, actor: Actor | None = None, session: Session | None = None) -> dict:
    """[반려](QI.REQ.ACCEPT, 사유★): 요청·접수·통지중 → 반려. 실행 행은 `미도래`로, 대기 중인 통지는 `불참`이 아니라 지운다(통지하지 않은 것만).
    `QI-REQ-ACCEPTED`(요청한 작업반)."""
    s = sess(session)
    need(actor, ACCEPT_FUNC, s, "검사 요청을 반려할")
    rq = _req(req_seq, s)
    if nm(rq.status, s) not in ("요청", "접수", "통지중"):
        raise Conflict(f"검사 전 요청만 반려할 수 있습니다(지금 {nm(rq.status, s)}).", code="bad_state")
    if not (reason or "").strip():
        raise Invalid("반려 사유를 넣으십시오.", [FieldError("params", None, "reason", "필수 항목입니다.")], code="need_reason")
    rq.status, rq.reject_reason = cd("5506", "반려", s), reason.strip()[:200]
    # 지워도 되는 통지: 이 요청으로 만든, 아직 보내지 않았고(notice_at 없음) 입회·서류확인 기록도 없는(결과 대기, 서명본·결과 일시 없음) 것뿐.
    # 입회 사실·서명본이 남은 통지는 그대로 둔다(대리 기록이 끊기지 않게).
    for n in s.scalars(select(QiNotice).where(QiNotice.req_seq == rq.req_seq, QiNotice.notice_at.is_(None), QiNotice.outcome == cd("5508", "대기", s),
                                              QiNotice.outcome_at.is_(None), QiNotice.attach_group_seq.is_(None),
                                              QiNotice.appoint_at.is_(None))):
        s.delete(n)
    s.flush()
    _back_to_first(rq, s)
    notify("QI-REQ-ACCEPTED", [("C", c) for c in [_crew_of_req(rq, s)] if c], _req_target(rq, s),
           {"req_no": rq.req_no, "accepted_by": f"반려 — {reason.strip()}"}, f"REQREJ:{rq.req_no}", s=s)
    return {"req_seq": rq.req_seq, "req_no": rq.req_no, "status_name": "반려"}


def req_cancel(req_seq: int, *, actor: Actor | None = None, session: Session | None = None) -> dict:
    """[취소](QI.REQ, 7.3절 "접수 전 요청자 [취소]"): `요청`만(409 `bad_state`). 요청자 본인이거나 접수 기능(검사원)이 있어야 한다(403)."""
    s = sess(session)
    need(actor, REQ_FUNC, s, "검사 요청을 취소할")
    rq = _req(req_seq, s)
    if nm(rq.status, s) != "요청":
        raise Conflict(f"접수 전 요청만 취소할 수 있습니다(지금 {nm(rq.status, s)}).", code="bad_state")
    if actor is not None and actor.who is not None and actor.worker_seq != rq.requested_by and not actor.can(ACCEPT_FUNC, s):
        raise Forbidden("요청한 사람만 취소할 수 있습니다.", code="not_requester")
    rq.status = cd("5506", "취소", s)
    s.flush()
    _back_to_first(rq, s)
    return {"req_seq": rq.req_seq, "req_no": rq.req_no, "status_name": "취소"}


def req_mark_inspecting(req_seq: int | None, *, session: Session | None = None) -> None:
    """첫 검사 기록을 작성할 때(4.3절 "(첫 기록 작성) 검사중"). 접수·통지중이면 `검사중`. **검사 기록 에이전트가 부른다.**"""
    s = sess(session)
    rq = s.get(QiReq, req_seq) if req_seq else None
    if rq is not None and nm(rq.status, s) in ("요청", "접수", "통지중"):
        rq.status = cd("5506", "검사중", s)
        s.flush()


def req_mark_done(req_seq: int | None, *, session: Session | None = None) -> None:
    """요청의 대상을 모두 검사한 기록이 확정됐을 때(예: 이음 묶음의 요청, 7.20절 `QR202701080002`) 요청을 `완료`로. 실행 행이 다른 요청으로 이어지는
    경우(같은 활동의 2차 요청)를 위해 둔다. **검사 기록 에이전트가 부른다.**"""
    s = sess(session)
    rq = s.get(QiReq, req_seq) if req_seq else None
    if rq is not None and nm(rq.status, s) in REQ_OPEN:
        rq.status = cd("5506", "완료", s)
        s.flush()


# ================================================================ 통지


def notices_of_req(req_seq: int, *, session: Session | None = None) -> list[dict]:
    """05-04 아래 시트: 고른 요청의 외부 포인트마다(통지 행이 없는 R 포인트도 `notice_seq` None으로) 주체·구분·입회자·통지 기한·통지·응답·입회결과·사유·기록자."""
    s = sess(session)
    rq = _req(req_seq, s)
    out = []
    a = s.get(QiItpAct, rq.act_seq)
    runs = {r.run_seq: r for r in _runs_of_req(rq, s)}
    seen_runs = set()
    for n in s.scalars(select(QiNotice).where(QiNotice.req_seq == rq.req_seq).order_by(QiNotice.notice_seq)):
        seen_runs.add(n.run_seq)
        r = s.get(QiItpPointRun, n.run_seq)
        wit = s.get(QiWitness, n.witness_seq) if n.witness_seq else None
        d = row(n)
        d.update(insp_party_name=nm(n.insp_party, s), point_kind_name=nm(n.point_kind, s), method_name=nm(n.method, s),
                 outcome_name=nm(n.outcome, s), witness_name=wit.witness_name if wit else None, recorded_by_name=worker_name(n.recorded_by, s),
                 run_status_name=nm(r.status, s) if r else None, waive_reason=r.waive_reason if r else None,
                 waive_attach_group_seq=r.waive_attach_group_seq if r else None, req_no=rq.req_no, act_name=a.act_name if a else None,
                 overdue=bool(n.notice_at is None and n.due_at < now()))
        out.append(d)
    for rs, r in runs.items():
        if rs in seen_runs or nm(r.insp_party, s) not in EXTERNAL:
            continue
        out.append({"notice_seq": None, "req_seq": rq.req_seq, "run_seq": r.run_seq, "insp_party": r.insp_party,
                    "insp_party_name": nm(r.insp_party, s), "point_kind": r.point_kind, "point_kind_name": nm(r.point_kind, s),
                    "run_status_name": nm(r.status, s), "waive_reason": r.waive_reason, "req_no": rq.req_no,
                    "act_name": a.act_name if a else None, "overdue": False})
    return out


def _notice(notice_seq: Any, s: Session) -> QiNotice:
    n = s.get(QiNotice, int(notice_seq)) if notice_seq not in (None, "") else None
    if n is None:
        raise NotFound("없는 통지입니다. 다시 조회하십시오.", code="not_found")
    return n


def notice_record(notice_seq: int, data: dict, *, actor: Actor | None = None, session: Session | None = None) -> dict:
    """[통지 기록](QI.NOTICE, 7.3절 "통지"): `method`★(5507 이름·코드), `witness_seq`★(명부, 그 주체), `notice_at`★, `appoint_want_at`(약속 희망 시각 —
    통지문에만), `notice_text`(없으면 초안), `attach_group_seq`(보낸 메일·서면 사본). 실행 행 `통지`, 요청 `통지중`."""
    s = sess(session)
    need(actor, NOTICE_FUNC, s, "통지를 기록할")
    n = _notice(notice_seq, s)
    rq = s.get(QiReq, n.req_seq)
    if nm(rq.status, s) not in ("접수", "통지중", "검사중"):
        raise Conflict(f"접수한 요청만 통지를 기록할 수 있습니다(요청 {nm(rq.status, s)}).", code="bad_state")
    errs = Errors()
    m = data.get("method")
    mcd = m if (m and len(str(m)) == 7 and str(m).isdigit()) else (cd("5507", str(m), s) if m else None)
    if not mcd or not nm(mcd, s):
        errs.add("params", None, "method", "통지방법을 고르십시오.")
    wit = s.get(QiWitness, int(data["witness_seq"])) if data.get("witness_seq") else None
    if wit is None:
        errs.add("params", None, "witness_seq", "상대(외부입회자)를 고르십시오.")
    elif wit.insp_party != n.insp_party:
        errs.add("params", None, "witness_seq", f"상대가 {nm(n.insp_party, s)}가 아닙니다.")
    at = to_dt(data.get("notice_at"), "통지 일시", field="notice_at", block="params")
    if at is None:
        errs.add("params", None, "notice_at", "통지 일시는 필수 항목입니다.")
    errs.raise_if_any()
    n.method, n.witness_seq, n.notice_at = mcd, wit.witness_seq, at
    n.recorded_by = actor.worker_or_zero if actor else n.recorded_by
    n.notice_text = (data.get("notice_text") or "").strip() or notice_draft(n, s)
    g = data.get("attach_group_seq")
    if g:
        claim(int(g), "qi_notice", n.notice_seq, s)
        n.attach_group_seq = int(g)
    r = s.get(QiItpPointRun, n.run_seq)
    if r is not None and nm(r.status, s) in ("미도래", "요청"):
        ps._set(r, "통지", s)
        r.notice_seq = n.notice_seq
    if nm(rq.status, s) == "접수":
        rq.status = cd("5506", "통지중", s)
    s.flush()
    return {**row(n), "late": at > n.due_at}


def notice_appoint(notice_seq: int, appoint_at: Any, *, actor: Actor | None = None, session: Session | None = None) -> dict:
    """[입회 확정](QI.NOTICE, 7.3절 "응답"): 입회자가 준 약속 시각★. 통지 기록이 먼저(409 `not_notified`). 실행 행 `입회확정`."""
    s = sess(session)
    need(actor, NOTICE_FUNC, s, "입회를 확정할")
    n = _notice(notice_seq, s)
    if n.notice_at is None:
        raise Conflict("통지 기록을 먼저 넣으십시오.", code="not_notified")
    at = to_dt(appoint_at, "약속 시각", field="appoint_at", block="params")
    if at is None:
        raise Invalid("약속 시각은 필수 항목입니다.", [FieldError("params", None, "appoint_at", "필수 항목입니다.")], code="need_date")
    n.appoint_at = at
    r = s.get(QiItpPointRun, n.run_seq)
    if r is not None and nm(r.status, s) in ("미도래", "요청", "통지"):
        ps._set(r, "입회확정", s)
    s.flush()
    return row(n)


# ================================================================ 대리 기록 (7.4절)

WitnessHook = Callable[..., dict]
WITNESS_HOOK: dict[str, WitnessHook] = {}


def register_witness_confirm(fn: WitnessHook) -> None:
    """입회확인 검사 기록을 만드는 훅을 등록한다(검사 기록 에이전트가 부른다). 다시 부르면 바꾼다.

    서명: `fn(payload: dict, *, session) -> dict`. `payload` 키:

    | 키 | 뜻 |
    |---|---|
    | `action` | `save`(작성 저장) · `confirm`(저장하고 확정) · `correct`(확정 기록 정정 시작) · `delete`(작성 중 기록 지우기) |
    | `insp_seq` | 이미 있는 입회확인 기록(없으면 None — 만든다) |
    | `link_insp_seq` | 연결 자체 기록(C4) |
    | `run_seq`, `notice_seq`, `req_seq` | 외부 주체의 실행 행, 입회 통지 행, 검사 요청 |
    | `insp_party` | 6032 코드값(공인검사원·발주처) |
    | `witness_kind` | ERP 6033 코드값(포인트구분의 추가 열 — R·H·W·SW, A면 None) |
    | `witness_seq`, `witness_name`, `witness_org` | 입회자(명부 밖이면 `witness_seq` None과 이름·소속 글) |
    | `witness_way` | 5508 코드값(`입회`·`서류확인`) |
    | `witness_at` | 입회 일시(datetime) |
    | `items` | `[{insp_item_seq, item_judge(6034 코드값), note}]` — 입회자 확인 판정 |
    | `opinion`, `condition` | 의견, 조건(글) |
    | `attach_group_seq` | 서명본 묶음(파일 1개 이상 확인됨) |
    | `proxy_by` | 대리 기록자 사용자 키(관리 화면) 또는 None, `proxy_worker_seq`(작업자 키), `term_seq`, `channel`(`관리화면`·`POP`) |
    | `proxy_who` | `correct`만: 부른 사람의 권한 판정 값(`Actor.who`). 훅이 7.5절 정정 규칙(본인·기한 안이면 입력 기능, 아니면 `QI.CORRECT`)을 이 사람으로 건다. None이면 시스템 호출 |

    반환 dict: `{insp_seq, insp_no, status}`(status = 5509 이름). `confirm`에서 확정했으면 훅 안에서 `point_complete`를 불러도 되고, 부르지 않았으면
    이 처리가 `point_complete(run_seq=…, insp_seq=…)`를 부른다. 거절은 `plant_common.errors` 예외로 낸다(이 트랜잭션 전체가 되돌아간다)."""
    WITNESS_HOOK["fn"] = fn


def witness_insp_of(run_seq: int | None, s: Session) -> QiInsp | None:
    """그 외부 실행 행의 입회확인 검사 기록(취소 제외, 가장 최근)."""
    if not run_seq:
        return None
    return s.scalars(select(QiInsp).where(QiInsp.run_seq == run_seq, QiInsp.mode == cd("5511", "입회확인", s),
                                          QiInsp.status != cd("5509", "취소", s)).order_by(QiInsp.insp_seq.desc())).first()


def witness_form(wo_seq: int, act_seq: int | None = None, *, session: Session | None = None) -> dict:
    """P05-08을 열 때의 값(정함): 활동마다 연결할 수 있는 자체 기록(작성 중 포함, 취소 제외)과 항목, 외부 포인트(주체·구분·진행), 입회자 후보, 이미 남긴 입회 기록."""
    from .services import insp_get

    s = sess(session)
    w = _wo(wo_seq, s)
    itp = _itp_of_wo(w, s)
    out = {"wo_seq": w.wo_seq, "erp_wo_no": w.erp_wo_no, "itp_ok": itp is not None, "acts": [], "ways": list(WITNESS_WAYS)}
    if itp is None:
        return out
    self_cd, cancel = cd("6032", "자체", s), cd("5509", "취소", s)
    witness_mode = cd("5511", "입회확인", s)
    for p in ps.insp_points_impl(w.wo_seq, s):
        if p.get("rework_only") or (act_seq and p["act_seq"] != act_seq):
            continue
        ext = [x for x in p["points"] if x["insp_party_name"] in EXTERNAL]
        if not ext:
            continue
        recs = []
        for i in s.scalars(select(QiInsp).where(QiInsp.wo_seq == w.wo_seq, QiInsp.act_seq == p["act_seq"], QiInsp.insp_party == self_cd,
                                                QiInsp.mode != witness_mode, QiInsp.status != cancel).order_by(QiInsp.insp_seq)):
            g = insp_get(i.insp_seq, session=s)
            recs.append({"insp_seq": i.insp_seq, "insp_no": i.insp_no, "status_name": nm(i.status, s), "insp_date": i.insp_date,
                         "judge_name": nm(i.judge, s), "items": [{k: it[k] for k in ("insp_item_seq", "insp_item_cd", "insp_item_name",
                                                                                     "result_value", "item_judge", "item_judge_name")}
                                                                for it in g["items"]]})
        cands = {}
        for party in EXTERNAL:
            cands[party] = [{"witness_seq": x.witness_seq, "witness_name": x.witness_name, "cert_text": x.cert_text}
                            for x in witness_candidates(party, w.pjt_no, session=s)]
        done = []
        for x in ext:
            if x["run_seq"]:
                for n in s.scalars(select(QiNotice).where(QiNotice.run_seq == x["run_seq"],
                                                          QiNotice.outcome.in_([cd("5508", k, s) for k in WITNESS_WAYS]))):
                    wi = witness_insp_of(n.run_seq, s)
                    done.append({"notice_seq": n.notice_seq, "insp_party_name": x["insp_party_name"], "outcome_name": nm(n.outcome, s),
                                 "outcome_at": n.outcome_at, "witness_seq": n.witness_seq, "insp_no": wi.insp_no if wi else None,
                                 "insp_status_name": nm(wi.status, s) if wi else None})
        out["acts"].append({"act_seq": p["act_seq"], "sort_no": p["sort_no"], "act_name": p["act_name"], "points": ext,
                            "self_records": recs, "candidates": cands, "records": done})
    return out


def _party(v: Any, s: Session) -> str | None:
    if v in (None, ""):
        return None
    name = nm(v, s) if (len(str(v)) == 7 and str(v).isdigit()) else str(v).strip()
    return name if name in EXTERNAL else None


def _erp_witness_kind(kind_cd: str | None, s: Session) -> str | None:
    """포인트구분(5502) → ERP 입회구분(6033). A는 ERP에 없다(3.1절)."""
    name = nm(kind_cd, s)
    return cd("6033", name, s) if name in ("H", "W", "SW", "R") else None


def witness_save(data: dict, *, actor: Actor | None = None, session: Session | None = None) -> dict:
    """[저장]·[확정](P05-08, 05-05) — 머리말 "외부 입회의 대리 기록". `data`: `link_insp_seq`★, `insp_party`★, `witness_seq` 또는 `witness_name`(+`witness_org`),
    `witness_way`★, `witness_at`★, `items`, `opinion`, `condition`, `attach_group_seq` 또는 `files`([{name, data_b64}]), `confirm`(bool), `notice_seq`(고칠 때).
    반환 `{notice_seq, run_seq, run_status_name, insp_seq, insp_no, insp_status, confirmed, warnings[]}`."""
    s = sess(session)
    need(actor, PROXY_FUNC, s, "외부 입회를 대리 기록할")
    errs = Errors()
    me = s.get(QiInsp, int(data["link_insp_seq"])) if data.get("link_insp_seq") else None
    if me is None:
        raise Invalid("연결할 자체 검사 기록을 고르십시오.", [FieldError("head", None, "link_insp_seq", "필수 항목입니다.")], code="need_link")
    if nm(me.insp_party, s) != "자체" or nm(me.mode, s) == "입회확인":
        raise Invalid("연결 검사번호는 자체 검사 기록이어야 합니다(C4).", [FieldError("head", None, "link_insp_seq", "자체 기록이 아닙니다.")],
                      code="bad_link")
    if nm(me.status, s) == "취소":
        raise Conflict("취소된 검사 기록에는 입회를 연결할 수 없습니다.", code="bad_state")
    if not me.act_seq:
        raise Invalid("ITP 활동이 없는 검사 기록입니다.", [FieldError("head", None, "link_insp_seq", "활동이 없습니다.")], code="no_activity")
    confirm = bool(data.get("confirm"))
    if confirm and nm(me.status, s) != "확정":
        raise Conflict("연결한 자체 기록이 확정된 뒤에 확정할 수 있습니다(5.8절 규칙 ②).", code="self_not_confirmed")
    a = s.get(QiItpAct, me.act_seq)
    pname = _party(data.get("insp_party"), s)
    if pname is None:
        errs.add("head", None, "insp_party", "주체는 공인검사원·발주처 중 하나입니다.")
    elif not getattr(a, {v: k for k, v in PARTY_COLS.items()}[pname]):
        errs.add("head", None, "insp_party", f"이 활동에는 {pname} 포인트가 없습니다.")
    wit = None
    if data.get("witness_seq"):
        wit = s.get(QiWitness, int(data["witness_seq"]))
        if wit is None or not wit.use_yn:
            errs.add("head", None, "witness_seq", "명부에 없거나 사용하지 않는 입회자입니다.")
        elif pname and nm(wit.insp_party, s) != pname:
            errs.add("head", None, "witness_seq", f"입회자가 {pname}가 아닙니다.")
    elif not (data.get("witness_name") or "").strip():
        errs.add("head", None, "witness_seq", "입회자를 고르거나 이름·소속을 넣으십시오.")
    way = data.get("witness_way")
    wname = nm(way, s) if (way and len(str(way)) == 7 and str(way).isdigit()) else (str(way).strip() if way else None)
    if wname not in WITNESS_WAYS:
        errs.add("head", None, "witness_way", "입회방식은 입회·서류확인 중 하나입니다.")
    at = to_dt(data.get("witness_at"), "입회 일시", field="witness_at")
    if at is None:
        errs.add("head", None, "witness_at", "입회 일시는 필수 항목입니다.")
    errs.raise_if_any()
    g = data.get("attach_group_seq")
    g = put_files(data.get("files"), group=int(g) if g else None, grade=me.sec_grade, table="qi_notice", seq=None, s=s)
    if not files_in(g, s):
        raise Invalid("입회자가 서명한 서명본을 첨부하십시오(7.4절).", [FieldError("head", None, "attach_group_seq", "서명본이 필요합니다.")],
                      code="need_signed_copy")
    party = cd("6032", pname, s)
    run = ps.ensure_run(a.act_seq, party, me.wo_seq if a.proc_seq is not None else None, session=s)
    if run is None:
        raise Conflict("이 활동·주체의 포인트 실행이 없습니다(ITP가 유효한지 확인).", code="no_run")
    n = _notice(data["notice_seq"], s) if data.get("notice_seq") else None
    if n is None:
        req_seq = run.req_seq or me.req_seq
        n = s.scalars(select(QiNotice).where(QiNotice.run_seq == run.run_seq, *( [QiNotice.req_seq == req_seq] if req_seq else []))
                      .order_by(QiNotice.notice_seq.desc())).first()
        if n is None:
            if not req_seq:
                raise Conflict("검사 요청이 없는 포인트입니다. 05-04에서 요청을 먼저 만드십시오.", code="no_request")
            rq = s.get(QiReq, req_seq)
            n = QiNotice(req_seq=req_seq, run_seq=run.run_seq, insp_party=party, point_kind=run.point_kind, witness_seq=None,
                         due_at=(rq.want_at - timedelta(hours=_lead(nm(run.point_kind, s), s))) if rq else at, outcome=cd("5508", "대기", s),
                         recorded_by=actor.worker_or_zero if actor else 0)
            s.add(n)
            s.flush()
    elif n.run_seq != run.run_seq:
        raise Conflict("다른 포인트의 입회 기록입니다.", code="bad_state")
    claim(g, "qi_notice", n.notice_seq, s)
    free = None if wit else f"{data.get('witness_name', '').strip()} ({(data.get('witness_org') or '').strip()})".strip()
    n.witness_seq = wit.witness_seq if wit else None
    n.outcome, n.outcome_at, n.attach_group_seq = cd("5508", wname, s), at, g
    n.outcome_reason = f"명부 밖 입회자: {free}"[:200] if free else None
    n.recorded_by = actor.worker_or_zero if actor else n.recorded_by
    if nm(run.status, s) in ("미도래", "요청", "통지"):
        ps._set(run, "입회확정", s)
    run.notice_seq = n.notice_seq
    s.flush()
    warnings: list[str] = []
    out = {"notice_seq": n.notice_seq, "run_seq": run.run_seq, "insp_seq": None, "insp_no": None, "insp_status": None, "confirmed": False}
    hook = WITNESS_HOOK.get("fn")
    if hook is None:
        warnings.append("입회 기록을 남겼습니다. 입회확인 검사 기록은 검사 기록 처리(05 검사 기록 에이전트)가 생기면 만듭니다 — 포인트는 '입회확정'에 머뭅니다.")
    else:
        cur = witness_insp_of(run.run_seq, s)
        items = [{"insp_item_seq": int(i["insp_item_seq"]), "item_judge": i.get("item_judge"), "note": i.get("note")}
                 for i in (data.get("items") or []) if i.get("insp_item_seq")]
        res = hook({"action": "confirm" if confirm else "save", "insp_seq": cur.insp_seq if cur else None, "link_insp_seq": me.insp_seq,
                    "run_seq": run.run_seq, "notice_seq": n.notice_seq, "req_seq": n.req_seq, "insp_party": party,
                    "witness_kind": _erp_witness_kind(run.point_kind, s), "witness_seq": n.witness_seq,
                    "witness_name": wit.witness_name if wit else (data.get("witness_name") or "").strip(),
                    "witness_org": (data.get("witness_org") or "").strip() or None, "witness_way": n.outcome, "witness_at": at, "items": items,
                    "opinion": (data.get("opinion") or "").strip() or None, "condition": (data.get("condition") or "").strip() or None,
                    "attach_group_seq": g, "proxy_by": actor.user_seq if actor else None, "proxy_worker_seq": actor.worker_seq if actor else None,
                    "term_seq": actor.term_seq if actor else None, "channel": actor.channel if actor else "배치"}, session=s) or {}
        out.update(insp_seq=res.get("insp_seq"), insp_no=res.get("insp_no"), insp_status=res.get("status"))
        if confirm and res.get("status") == "확정":
            out["confirmed"] = True
            if nm(run.status, s) != "완료":
                ps.point_complete(run_seq=run.run_seq, insp_seq=res.get("insp_seq"), done_at=now(), session=s)
    s.flush()
    out["run_status_name"] = nm(run.status, s)
    out["warnings"] = warnings
    return out


def witness_delete(notice_seq: int, *, actor: Actor | None = None, session: Session | None = None) -> dict:
    """[삭제](05-05, 작성만): 확정된 입회확인 기록이 있으면 409 `confirmed`. 훅이 있으면 작성 중 기록을 지우게 하고, 통지 행의 입회 결과를 되돌린다
    (통지하지 않고 입회 기록으로 만든 행은 지운다). 실행 행 `입회확정` → `통지`(통지했으면)·`요청`(요청이 있으면)."""
    s = sess(session)
    need(actor, PROXY_FUNC, s, "입회 기록을 지울")
    n = _notice(notice_seq, s)
    if nm(n.outcome, s) not in WITNESS_WAYS:
        raise Conflict("입회 기록이 아닙니다.", code="bad_state")
    wi = witness_insp_of(n.run_seq, s)
    if wi is not None:
        if nm(wi.status, s) != "작성":
            raise Conflict(f"입회확인 기록 {wi.insp_no}이(가) {nm(wi.status, s)}입니다. 작성 중일 때만 지울 수 있습니다.", code="confirmed")
        hook = WITNESS_HOOK.get("fn")
        if hook is not None:
            hook({"action": "delete", "insp_seq": wi.insp_seq, "run_seq": n.run_seq, "notice_seq": n.notice_seq}, session=s)
    r = s.get(QiItpPointRun, n.run_seq)
    if n.notice_at is None:
        if r is not None and r.notice_seq == n.notice_seq:
            r.notice_seq = None
        s.delete(n)
        back = "요청" if r is not None and r.req_seq else "미도래"
    else:
        n.outcome, n.outcome_at = cd("5508", "대기", s), None
        back = "통지"
    if r is not None and nm(r.status, s) == "입회확정":
        ps._set(r, back, s)
    s.flush()
    return {"notice_seq": notice_seq, "run_status_name": nm(r.status, s) if r else None}


def witness_correct(notice_seq: int, *, actor: Actor | None = None, session: Session | None = None) -> dict:
    """[정정](05-05): 확정된 입회확인 기록의 정정 시작. 기록의 정정은 검사 기록 에이전트의 훅(`action` = `correct`)이 한다. 훅이 없으면 409
    `witness_hook_missing`. 기한·권한(`qi.correct_days`, `QI.CORRECT`)은 훅이 부른 사람(`proxy_who`)으로 본다(7.5절)."""
    s = sess(session)
    need(actor, PROXY_FUNC, s, "입회 기록을 정정할")
    n = _notice(notice_seq, s)
    wi = witness_insp_of(n.run_seq, s)
    hook = WITNESS_HOOK.get("fn")
    if wi is None or hook is None:
        raise Conflict("정정할 입회확인 검사 기록이 없습니다(검사 기록 처리 구현 전이면 입회 기록만 있습니다).", code="witness_hook_missing")
    if nm(wi.status, s) != "확정":
        raise Conflict(f"확정된 기록만 정정합니다(지금 {nm(wi.status, s)}).", code="bad_state")
    res = hook({"action": "correct", "insp_seq": wi.insp_seq, "run_seq": n.run_seq, "notice_seq": n.notice_seq,
                "proxy_by": actor.user_seq if actor else None, "proxy_who": actor.who if actor else None,
                "proxy_worker_seq": actor.worker_seq if actor else None, "term_seq": actor.term_seq if actor else None,
                "channel": actor.channel if actor else "배치"}, session=s) or {}
    return {"notice_seq": n.notice_seq, "insp_seq": wi.insp_seq, "insp_no": wi.insp_no, "insp_status": res.get("status")}


# ================================================================ 05-15 영향 조사의 재검사 요청 (cl `register_oot_followup`)


def _oot_retest(s: Session, oot, item) -> int | None:
    """교정 이탈·만료 사용 영향 조사의 조치 `재검사`: 그 검사 기록의 작업지시·활동으로 검사 요청을 만든다. 같은 대상의 열린 요청이 있으면 그 키.
    활동이 없는 기록(순회·ITP 밖)이면 None(사람이 잇는다)."""
    if not item.insp_seq:
        return None
    i = s.get(QiInsp, item.insp_seq)
    if i is None or not i.act_seq:
        return None
    dup = _dup(i.wo_seq, i.act_seq, "작업지시", set(), s)
    if dup is not None:
        return dup.req_seq
    w = s.get(WoWorkorder, i.wo_seq)
    a = s.get(QiItpAct, i.act_seq)
    if w is None or a is None:
        return None
    t = now()
    rq = QiReq(req_no=next_no("QI_REQ", t.date(), session=s) or f"QR{t:%Y%m%d%H%M%S}", plant_seq=w.plant_seq, wo_seq=w.wo_seq, act_seq=a.act_seq,
               target_kind="작업지시", want_at=t, status=cd("5506", "요청", s), requested_by=0, requested_at=t,
               note=f"교정 이탈·만료 사용 재검사 — {i.insp_no}"[:500])
    s.add(rq)
    s.flush()
    for r in _runs_of_req(rq, s):
        if nm(r.status, s) == "미도래":
            ps._set(r, "요청", s)
            r.req_seq = rq.req_seq
    s.flush()
    notify("QI-REQ-NEW", group_users("INSPECTOR", w.plant_seq, s), _req_target(rq, s),
           {"req_no": rq.req_no, "wo_no": w.erp_wo_no, "act_name": a.act_name, "want_at": f"{t:%m-%d %H:%M}"}, f"REQ:{rq.req_no}", s=s)
    return rq.req_seq


try:
    from ..cl.calib_services import register_oot_followup

    register_oot_followup("재검사", _oot_retest)
except ImportError:  # pragma: no cover
    log.warning("05-15 재검사 후속 처리를 등록하지 못했습니다")
