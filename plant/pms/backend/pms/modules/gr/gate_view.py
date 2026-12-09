"""04 게이트 화면(04-01·04-02·04-04)이 쓰는 행 만들기와 `gate_summary`(06이 부르는 현황 집계)의 본문.

지연·임박 표시는 7.4절 식이다: 지연 = 오늘 > 계획일(상태 대기·진행·반려), 임박 = 0 ≤ 계획일 − 오늘 ≤ 설정 `gr.due_soon_days`.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name

from ..pj.models import PjProject, WbTask
from ..sy.models import SyUser
from ..sy.services import config
from . import gate as G
from . import gate_check as C
from . import qutil as q
from .models import GrCheck, GrCondition, GrGate, GrReview, IsIssue

STATUS_ORDER = ("대기", "진행", "심사중", "통과", "조건부통과", "반려", "스킵")


def status_text(s: Session, g: GrGate) -> str:
    """상태 글: `진행`이고 심사 요청 중이면 `심사중`을 덧붙인다(4.2절)."""
    n = code_name(g.status_cd, session=s) or ""
    return f"{n} · 심사중" if g.in_review else n


def area_text(s: Session, g: GrGate) -> str:
    names = {"P": "Pass", "A": "Partial", "F": "Fail", "N": "미점검"}
    return " · ".join(f"{a} {names[c]}" for a, c in zip(G.AREAS, g.area_result or "NNNNN"))


def delay_or_soon(s: Session, g: GrGate, plan: date | None, today: date, soon: int) -> tuple[int, int | None]:
    """`(지연 일수, 임박이면 남은 일수)`. 끝난 게이트·무효는 둘 다 없다."""
    if plan is None or g.is_void or g.status_cd not in G.live_cds(s):
        return 0, None
    d = (today - plan).days
    if d > 0:
        return d, None
    return 0, (-d if -d <= soon else None)


def _user_names(s: Session, ids) -> dict[int, str]:
    ids = {i for i in ids if i}
    return {u.user_seq: u.user_name for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_(ids or {-1})))}


def blocker_counts(s: Session, seqs: list[int]) -> dict[int, int]:
    from . import services as svc

    return svc._blocker_counts(s, seqs)


def cond_counts(s: Session, seqs: list[int]) -> dict[int, tuple[int, int, int]]:
    """게이트별 `(조건 수, 확인된 조건 수, 확인 안 된 조건 수)`."""
    ok = code("4006", "확인", session=s)
    out: dict[int, list[int]] = {}
    for gs, st in s.execute(select(GrCondition.gate_seq, GrCondition.status_cd).where(GrCondition.gate_seq.in_(seqs or [-1]))).all():
        row = out.setdefault(gs, [0, 0, 0])
        row[0] += 1
        row[1 if st == ok else 2] += 1
    return {k: (v[0], v[1], v[2]) for k, v in out.items()}


def deliv_missing_counts(s: Session, gates: list[GrGate]) -> dict[int, int]:
    """게이트별 필수 산출물 미등록 수(점검 대상 작업 + 게이트 작업). 끝난 게이트는 0으로 둔다."""
    per: dict[int, list[int]] = {}
    for g in gates:
        if g.status_cd in G.live_cds(s) and not g.is_void:
            per[g.gate_seq] = [t.task_seq for t in C.target_tasks(s, g)] + ([g.gate_task_seq] if g.gate_task_seq else [])
    dc = C._deliv(s, sorted({t for v in per.values() for t in v}))
    return {gs: sum(1 for t in ids if (dc.get(t) or {}).get("is_required") and not (dc.get(t) or {}).get("registered")) for gs, ids in per.items()}


def gate_rows(s: Session, gates: list[GrGate], *, with_deliv: bool = False) -> list[dict]:
    """카드·목록 행의 공통 칸. 04-01은 STAGE 순서, 04-04는 호출한 쪽이 정렬한다."""
    today, soon = clock.today(), int(config("gr.due_soon_days", 7, session=s))
    plan = {t.task_seq: t for t in s.scalars(select(WbTask).where(WbTask.task_seq.in_({x for g in gates for x in (g.gate_task_seq, g.stage_task_seq) if x} or {-1})))}
    projects = {p.pjt_seq: p for p in s.scalars(select(PjProject).where(PjProject.pjt_seq.in_({g.pjt_seq for g in gates} or {-1})))}
    names = _user_names(s, [x for g in gates for x in (projects[g.pjt_seq].pm_user_seq, G.approver_of(s, g, projects[g.pjt_seq]))])
    blk = blocker_counts(s, [g.gate_seq for g in gates])
    cc = cond_counts(s, [g.gate_seq for g in gates])
    dm = deliv_missing_counts(s, gates) if with_deliv else {}
    reports = {g.gate_seq: g.report_doc_seq for g in gates}
    out = []
    for g in gates:
        p = projects[g.pjt_seq]
        gt = plan.get(g.gate_task_seq)
        plan_to = gt.plan_to if gt is not None else None
        late, left = delay_or_soon(s, g, plan_to, today, soon)
        total, conf, unconf = cc.get(g.gate_seq, (0, 0, 0))
        st = plan.get(g.stage_task_seq)
        shows_decided = g.status_cd in {G.st(s, n) for n in ("통과", "조건부통과", "스킵", "반려")} and g.decided_on is not None
        out.append({
            "gate_seq": g.gate_seq, "pjt_seq": g.pjt_seq, "pjt_name": p.pjt_name, "pjt_no": p.erp_pjt_no, "gate_no": g.gate_no,
            "gate_label": q.gate_label(g), "status_cd": g.status_cd, "status_text": status_text(s, g), "in_review": bool(g.in_review),
            "cur_review_no": g.cur_review_no, "plan_to": plan_to, "decided_on": g.decided_on, "card_date": g.decided_on if shows_decided else plan_to,
            "stage_rate": float(st.done_rate) if st is not None and st.done_rate is not None else None,
            "area_result": g.area_result, "area_text": area_text(s, g), "has_report": reports.get(g.gate_seq) is not None,
            "delay_days": late, "days_left": left,
            "delay_text": f"지연 {late}일" if late else (f"D-{left}" if left is not None else ""),
            "pm_name": names.get(p.pm_user_seq), "approver_name": names.get(G.approver_of(s, g, p)),
            "progress": G.progress(g), "check_text": f"{g.cnt_pass}/{g.cnt_partial}/{g.cnt_fail}/{g.cnt_none}",
            "cnt_pass": g.cnt_pass, "cnt_partial": g.cnt_partial, "cnt_fail": g.cnt_fail, "cnt_none": g.cnt_none,
            "blocker_count": blk.get(g.gate_seq, 0), "cond_text": f"조건 {conf}/{total} 이행" if total else "",
            "unconfirmed_cond_count": unconf if g.status_cd == G.st(s, "조건부통과") else 0,
            "deliv_missing_count": dm.get(g.gate_seq, 0),
        })
    return out


# ---------------------------------------------------------------- gate_summary (06이 부른다)


def summary(s: Session, *, as_of: date | None = None, pjt_seqs: list[int] | None = None, period_from: date | None = None,
            period_to: date | None = None) -> dict[str, Any]:
    """게이트 현황 집계(`services.gate_summary`). 출력은 그 독스트링이 정답이다."""
    today = as_of or clock.today()
    soon = int(config("gr.due_soon_days", 7, session=s))
    p_from, p_to = period_from or date(today.year, 1, 1), period_to or date(today.year, 12, 31)
    q_ = select(GrGate).where(GrGate.is_void == False)  # noqa: E712
    if pjt_seqs is not None:
        q_ = q_.where(GrGate.pjt_seq.in_(list(pjt_seqs) or [-1]))
    gates = list(s.scalars(q_.order_by(GrGate.pjt_seq, GrGate.gate_no, GrGate.gate_seq)))
    names = {n: code("4001", n, session=s) for n in ("대기", "진행", "통과", "조건부통과", "반려", "스킵")}
    cnt = {n: sum(1 for g in gates if g.status_cd == cd) for n, cd in names.items()}
    status_counts = []
    for n in STATUS_ORDER:
        if n == "심사중":  # 진행의 일부(4.2절)
            status_counts.append({"code_cd": None, "name": n, "count": sum(1 for g in gates if g.in_review)})
        else:
            status_counts.append({"code_cd": names[n], "name": n, "count": cnt[n]})
    plan = {t.task_seq: t.plan_to for t in s.scalars(select(WbTask).where(WbTask.task_seq.in_({g.gate_task_seq for g in gates if g.gate_task_seq} or {-1})))}
    pn = {p.pjt_seq: p.pjt_name for p in s.scalars(select(PjProject).where(PjProject.pjt_seq.in_({g.pjt_seq for g in gates} or {-1})))}
    listed, delay_count = [], 0
    for g in gates:
        late, left = delay_or_soon(s, g, plan.get(g.gate_task_seq), today, soon)
        if late:
            delay_count += 1
        if late or left is not None:
            listed.append({"gate_seq": g.gate_seq, "gate_label": q.gate_label(g), "pjt_seq": g.pjt_seq, "pjt_name": pn.get(g.pjt_seq),
                           "status_name": status_text(s, g), "plan_to": plan.get(g.gate_task_seq), "delay_days": late})
    listed.sort(key=lambda r: (-r["delay_days"], r["plan_to"] or date.max, r["gate_seq"]))
    current: dict[int, GrGate] = {}
    ended = G.ended_cds(s)
    for g in gates:
        cur = current.get(g.pjt_seq)
        if g.status_cd not in ended:
            if cur is None or cur.status_cd in ended or (cur.status_cd == names["대기"] and g.status_cd != names["대기"]):
                current[g.pjt_seq] = g
        elif cur is None or cur.status_cd in ended:
            current[g.pjt_seq] = g  # 모두 끝났으면 마지막 게이트
    rv = list(s.scalars(select(GrReview).where(GrReview.gate_seq.in_([g.gate_seq for g in gates] or [-1]), GrReview.decided_on >= p_from,
                                                GrReview.decided_on <= p_to)))
    ok = {code("4002", n, session=s) for n in ("통과", "조건부통과")}
    rej = code("4002", "반려", session=s)
    return {
        "status_counts": status_counts, "delay_count": delay_count, "due_soon_or_delayed": listed,
        "current_gates": [{"pjt_seq": k, "gate_code": g.gate_code, "gate_name": g.gate_name, "status_cd": g.status_cd} for k, g in sorted(current.items())],
        "passed_count": sum(1 for r in rv if r.status_cd in ok), "rejected_count": sum(1 for r in rv if r.status_cd == rej),
        "check_counts": {"pass": sum(g.cnt_pass for g in gates), "partial": sum(g.cnt_partial for g in gates), "fail": sum(g.cnt_fail for g in gates),
                         "none": sum(g.cnt_none for g in gates)},
    }
