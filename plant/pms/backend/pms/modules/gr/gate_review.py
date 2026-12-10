"""04 게이트 심사 요청·회수·판정·스킵, 조건과 조건 이행, 심사 보고서 (설계서 04 4.2절 전이, 5.3절, 7.2·7.3절, 8.3절).

모두 부른 쪽 트랜잭션 안에서 일하고 커밋하지 않는다. 권한은 두 겹이다: 프로젝트 동작 권한(`GR_REQUEST`·`GR_APPROVE`·`GR_CHECK`)은 화면이
`require_project`로 보고, 이 파일은 행 단위 조건(그 게이트의 승인자·PM·조건 담당)을 서버에서 지킨다.

## 상태 전이 (4.2절)

| 처리 | 전 → 후 | 누가 |
|---|---|---|
| `request_review` 심사 요청·재심사 요청 | 진행·반려 → 진행(`심사중`, 차수 n 요청) | PM |
| `withdraw` 회수 | 진행(`심사중`) → 진행(직전이 반려면 반려) | PM |
| `decide` 통과 / 조건부통과 / 반려 | 진행(`심사중`) → 통과 / 조건부통과 / 반려 | 요청 때 고정된 승인자 |
| `skip` 스킵 | 진행·반려(`심사중` 아님) → 스킵 | 그 게이트의 승인자 |

통과·조건부통과·스킵이면 같은 트랜잭션에서 03 `wk_apply_actual`(출처 `게이트`)로 게이트 작업을 100%로 만들고(거부되면 판정도 저장하지 않는다), 게이트 지연 이슈를
종료하고, 다음 게이트가 대기면 진행으로 바꾼다. 알림 `GR-01`(심사 요청)·`GR-02`(결과)는 처리 안에서 넣는다.
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from ..pj.models import PjProject, PjTeam, WbTask
from ..sy.services import dept_of, grade_level, nt_put
from . import gate as G
from . import gate_check as C
from . import qutil as q
from .models import DvDoc, DvKind, GrCheck, GrCondition, GrGate, GrReview, IsIssue

DECISIONS = ("통과", "조건부통과", "반려")


def _pm_row(s: Session, g: GrGate) -> PjProject:
    return q.project(s, g.pjt_seq)


def _label(g: GrGate) -> str:
    return q.gate_label(g)


def current_review(s: Session, g: GrGate) -> GrReview | None:
    if not g.cur_review_no:
        return None
    return s.scalars(select(GrReview).where(GrReview.gate_seq == g.gate_seq, GrReview.review_no == g.cur_review_no)).first()


def team_members(s: Session, pjt_seq: int) -> list[int]:
    """프로젝트 팀원(활성이고 참여 기간 안)."""
    today = clock.today()
    return [t.user_seq for t in s.scalars(select(PjTeam).where(PjTeam.pjt_seq == pjt_seq, PjTeam.is_active == True))  # noqa: E712
            if (t.join_from is None or t.join_from <= today) and (t.join_to is None or t.join_to >= today)]


def _notify(s: Session, rule: str, g: GrGate, recipients: list[int | None], *, dedup: str, extra: dict) -> None:
    rec = [r for r in dict.fromkeys(recipients) if r]
    if not rec:
        return
    p = _pm_row(s, g)
    params = {**q.pjt_params(p), "gate_label": _label(g), "review_no": g.cur_review_no, "gate_seq": g.gate_seq, **extra}
    nt_put(rule, rec, {"pjt_seq": g.pjt_seq, "ref_table": "gr_gate", "ref_seq": g.gate_seq}, params, dedup, session=s)


# ---------------------------------------------------------------- 심사 보고서 (4.5절)


def report_info(s: Session, g: GrGate) -> dict | None:
    """게이트 작업에 걸린 심사 보고서의 현재 파일(파일명·버전·등록자·등록일). 없으면 None."""
    if g.report_doc_seq is None:
        return None
    doc = s.get(DvDoc, g.report_doc_seq)
    if doc is None or doc.is_deleted:
        return None
    from . import services as svc

    files = svc.file_list(s, owner_kind="산출물", owner_key=doc.doc_seq)
    if not files:
        return None
    f = files[0]
    return {"doc_seq": doc.doc_seq, "file_seq": f["file_seq"], "file_name": f["file_name"], "ver_no": f["ver_no"], "file_ver_seq": f["file_ver_seq"],
            "uploaded_by": f["uploaded_by"], "uploaded_by_name": f["uploaded_by_name"], "uploaded_at": f["uploaded_at"]}


def _report_doc(s: Session, g: GrGate, user_seq: int | None) -> DvDoc:
    """심사 보고서 글. 없으면 만든다: 게이트 작업의 지정 산출물 종류, 없으면 `게이트 심사 보고서` 종류(4.5절)."""
    doc = s.get(DvDoc, g.report_doc_seq) if g.report_doc_seq else None
    if doc is not None and not doc.is_deleted:
        return doc
    p = _pm_row(s, g)
    gt = s.get(WbTask, g.gate_task_seq) if g.gate_task_seq else None
    kind = s.get(DvKind, gt.deliv_kind_seq) if gt is not None and gt.deliv_kind_seq else None
    if kind is None:
        kind = s.scalars(select(DvKind).where(DvKind.kind_name == "게이트 심사 보고서")).first()
    if kind is None:
        raise Conflict("심사 보고서 산출물 종류(게이트 심사 보고서)가 없습니다.")
    grade = kind.def_sec_grade if grade_level(kind.def_sec_grade, session=s) > grade_level(p.sec_grade_cd, session=s) else p.sec_grade_cd
    doc = DvDoc(pjt_seq=g.pjt_seq, task_seq=g.gate_task_seq, kind_seq=kind.kind_seq, is_required=True, title=f"{_label(g)} 심사 보고서", file_cnt=0,
                act_dept_seq=dept_of(user_seq, clock.today(), session=s) if user_seq else None, gate_seq=g.gate_seq, sec_grade=grade,
                data_origin=kind.def_data_origin, is_deleted=False)
    s.add(doc)
    s.flush()
    g.report_doc_seq = doc.doc_seq
    s.flush()
    return doc


def upload_report(s: Session, *, gate_seq: int, user_seq: int, file_name: str, data: bytes) -> dict:
    """[올리기]: 게이트 작업의 산출물 글에 파일(처음이면 글을 만들고, 있으면 새 버전)을 넣는다. 심사중에는 잠긴다(`file_put`이 막는다). PM·점검자·승인자."""
    from . import services as svc

    g = G.get(s, gate_seq)
    p = _pm_row(s, g)
    if user_seq not in {p.pm_user_seq, G.checker_of(s, g, p), G.approver_of(s, g, p)}:
        raise Forbidden("심사 보고서는 PM·점검자·승인자만 올릴 수 있습니다.")
    if g.is_void:
        raise Conflict("무효가 된 게이트입니다.")
    if g.in_review:
        raise Conflict("심사 중에는 심사 보고서를 올릴 수 없습니다.")
    doc = _report_doc(s, g, user_seq)
    cur = report_info(s, g)
    r = svc.file_put(s, owner_kind="산출물", owner_key=doc.doc_seq, file_name=file_name, data=data, pjt_seq=g.pjt_seq, user_seq=user_seq,
                     file_seq=cur["file_seq"] if cur else None)
    G.hist(s, g, "REPORT", g.status_cd, g.status_cd, f"{r['file_name']} v{r['ver_no']}", by=user_seq)
    return r


# ---------------------------------------------------------------- 통과 조건 (7.2절)


def _unresolved_blockers(s: Session, g: GrGate) -> list[IsIssue]:
    from . import services as svc

    clear = svc._clear_status_cds(s)
    return list(s.scalars(select(IsIssue).where(IsIssue.blocker_gate_seq == g.gate_seq, IsIssue.is_gr_blocker == True,  # noqa: E712
                                                IsIssue.status_cd.not_in(clear)).order_by(IsIssue.issue_no)))


def deliv_missing(s: Session, g: GrGate) -> list[dict]:
    """필수 산출물 미등록(점검 대상 작업과 게이트 작업, 7.9절): `[{task_seq, task_label, kind_name}]`."""
    tasks = C.target_tasks(s, g)
    ids = [t.task_seq for t in tasks] + ([g.gate_task_seq] if g.gate_task_seq else [])
    dc = C._deliv(s, ids)
    by = {t.task_seq: t for t in tasks}
    if g.gate_task_seq and g.gate_task_seq not in by:
        gt = s.get(WbTask, g.gate_task_seq)
        if gt is not None:
            by[gt.task_seq] = gt
    out = []
    for seq in ids:
        v = dc.get(seq) or {}
        if v.get("is_required") and not v.get("registered"):
            out.append({"task_seq": seq, "task_label": q.task_label(by.get(seq)), "kind_name": v.get("kind_name") or "미지정"})
    return out


def pass_blocks(s: Session, g: GrGate, review_no: int) -> dict[int, str]:
    """통과 조건 6가지(7.2절) 중 걸린 것: `{번호: 문장}`. 비어 있으면 통과할 수 있다. 조건부통과는 1·5만 막고 반려는 막지 않는다."""
    out: dict[int, str] = {}
    n = len(_unresolved_blockers(s, g))
    if n:
        out[1] = f"GR 블로커 미해소 {n}건"
    miss = deliv_missing(s, g)
    if miss:
        out[2] = f"필수 산출물 미등록 {len(miss)}건"
    cnt = C.counts(s, g, review_no)
    if cnt["fail"]:
        out[3] = f"Fail 항목 {cnt['fail']}건"
    nm = len(C.missing_required(s, g, review_no))
    if nm:
        out[4] = f"필수 항목 미점검 {nm}건"
    prev = [x for x in G.gates_of(s, g.pjt_seq) if x.gate_no < g.gate_no]
    ended = G.ended_cds(s)
    open_prev = [x for x in prev if x.status_cd not in ended]
    if open_prev:
        out[5] = "앞 게이트가 끝나지 않음: " + ", ".join(x.gate_code for x in open_prev)
    if prev:
        over = s.scalar(select(func.count()).select_from(GrCondition).where(
            GrCondition.gate_seq.in_([x.gate_seq for x in prev]), GrCondition.status_cd == code("4006", "기한경과", session=s))) or 0
        if over:
            out[6] = f"앞 게이트의 기한경과 조건 {over}건"
    return out


# ---------------------------------------------------------------- 심사 요청·회수 (4.2절, 5.3절)


def request_warnings(s: Session, g: GrGate) -> list[str]:
    """요청 창의 경고: 필수 산출물 미등록·GR 블로커 미해소·Fail·심사 보고서 없음. 막지 않고 알린다."""
    out = []
    miss = deliv_missing(s, g)
    if miss:
        out.append(f"필수 산출물 미등록 {len(miss)}건")
    b = _unresolved_blockers(s, g)
    if b:
        out.append(f"GR 블로커 미해소 {len(b)}건")
    cnt = C.counts(s, g, 0)
    if cnt["fail"]:
        out.append(f"Fail {cnt['fail']}건")
    if report_info(s, g) is None:
        out.append("심사 보고서 없음")
    return out


def request_review(s: Session, *, gate_seq: int, user_seq: int, opinion: str | None) -> dict:
    """심사 요청·재심사 요청. 차례가 온 게이트(진행·반려)이고 `심사중`이 아니어야 하고, 필수 체크리스트 항목에 미점검이 없어야 한다."""
    g = G.get(s, gate_seq)
    p = _pm_row(s, g)
    if user_seq != p.pm_user_seq:
        raise Forbidden("심사 요청은 PM만 할 수 있습니다.")
    if g.is_void:
        raise Conflict("무효가 된 게이트입니다.")
    if g.in_review:
        raise Conflict("이미 심사가 요청되어 판정을 기다리고 있습니다.")
    if g.status_cd not in (G.st(s, "진행"), G.st(s, "반려")):
        raise Conflict("차례가 온 게이트(진행·반려)만 심사를 요청할 수 있습니다.")
    if not (opinion or "").strip():
        raise Invalid("요청 의견을 넣으십시오.")
    approver = G.approver_of(s, g, p)
    if approver is None:
        raise Invalid("승인자를 정할 수 없습니다. 프로젝트 기본정보에 PMO를 지정하십시오.")
    C.refresh(s, g, user_seq)
    kind = code("4005", "체크리스트", session=s)
    miss = [r for r in C.missing_required(s, g, 0) if r.kind_cd == kind]
    if miss:
        raise Invalid("필수 점검 항목에 미점검이 있습니다: " + ", ".join(r.item_name for r in miss[:5]) + (" 외" if len(miss) > 5 else ""))
    warns = request_warnings(s, g)
    cnt = C.counts(s, g, 0)
    report = report_info(s, g)
    n = g.cur_review_no + 1
    now = clock.now()
    rv = GrReview(gate_seq=g.gate_seq, review_no=n, status_cd=code("4002", "요청", session=s), req_at=now, req_by=user_seq,
                  act_dept_seq=dept_of(user_seq, now.date(), session=s), req_opinion=opinion.strip()[:2000],
                  report_file_ver_seq=report["file_ver_seq"] if report else None, approver_user_seq=approver, snap_pass=cnt["pass"],
                  snap_partial=cnt["partial"], snap_fail=cnt["fail"], snap_none=cnt["none"], warn_text=("; ".join(warns) or None) and "; ".join(warns)[:1000])
    s.add(rv)
    s.flush()
    for r in s.scalars(select(GrCheck).where(GrCheck.gate_seq == g.gate_seq, GrCheck.review_no == 0).order_by(GrCheck.sort_no, GrCheck.check_seq)):
        s.add(GrCheck(gate_seq=g.gate_seq, review_no=n, kind_cd=r.kind_cd, sort_no=r.sort_no, task_seq=r.task_seq, tmpl_seq=r.tmpl_seq, area_cd=r.area_cd,
                      item_name=r.item_name, criteria=r.criteria, ref_src=r.ref_src, ref_value=r.ref_value, is_required=r.is_required,
                      suggest_cd=r.suggest_cd, result_cd=r.result_cd, opinion=r.opinion, checked_by=r.checked_by, checked_at=r.checked_at,
                      is_user_added=r.is_user_added))
    frm = g.status_cd
    g.status_cd, g.in_review, g.cur_review_no = G.st(s, "진행"), True, n
    s.flush()
    G.hist(s, g, "REQUEST", frm, g.status_cd, opinion.strip(), by=user_seq, review_no=n)
    G.recalc(s, g)
    _notify(s, "GR-01", g, [approver, G.checker_of(s, g, p)], dedup=f"{g.gate_seq}:{n}", extra={"result": "요청"})
    return {"gate_seq": g.gate_seq, "review_no": n, "review_seq": rv.review_seq, "warnings": warns}


def _drop_drafts(s: Session, g: GrGate) -> None:
    """판정 전에 승인자가 써 둔 조건(초안)을 지운다. 회수·통과·반려 때."""
    for c in s.scalars(select(GrCondition).where(GrCondition.gate_seq == g.gate_seq, GrCondition.review_no == g.cur_review_no)):
        if g.in_review:
            s.delete(c)
    s.flush()


def withdraw(s: Session, *, gate_seq: int, user_seq: int) -> dict:
    """회수(PM, 판정 전): 차수 상태 `회수`. 상태는 직전 판정이 반려면 반려, 아니면 진행으로 돌아간다."""
    g = G.get(s, gate_seq)
    p = _pm_row(s, g)
    if user_seq != p.pm_user_seq:
        raise Forbidden("회수는 PM만 할 수 있습니다.")
    if not g.in_review:
        raise Conflict("판정을 기다리는 심사 요청이 없습니다.")
    rv = current_review(s, g)
    _drop_drafts(s, g)
    rv.status_cd = code("4002", "회수", session=s)
    prev = s.scalars(select(GrReview).where(GrReview.gate_seq == g.gate_seq, GrReview.review_no < g.cur_review_no,
                                            GrReview.status_cd != code("4002", "회수", session=s)).order_by(GrReview.review_no.desc())).first()
    frm = g.status_cd
    g.in_review = False
    g.status_cd = G.st(s, "반려") if prev is not None and prev.status_cd == code("4002", "반려", session=s) else G.st(s, "진행")
    s.flush()
    G.hist(s, g, "WITHDRAW", frm, g.status_cd, by=user_seq)
    G.recalc(s, g)
    return {"gate_seq": g.gate_seq, "review_no": rv.review_no, "status_cd": g.status_cd}


# ---------------------------------------------------------------- 판정·스킵 (7.2절)


def _next_open(s: Session, g: GrGate) -> GrGate | None:
    """다음 게이트(조건 기한경과 이슈의 GR 블로커 대상): 판정 순서에서 뒤의, 끝나지 않은 첫 게이트."""
    ended = G.ended_cds(s)
    return next((x for x in G.gates_of(s, g.pjt_seq) if x.gate_no > g.gate_no and x.status_cd not in ended), None)


def _apply_actual(s: Session, g: GrGate, *, act_from: date | None, act_to: date, actor: int) -> None:
    """03 `wk_apply_actual`(출처 `게이트`): 게이트 작업을 100%로 만든다. 거부되면 `Conflict`라 판정도 저장되지 않는다."""
    if g.gate_task_seq is None:
        raise Conflict("게이트 작업(Key)이 없어 판정을 저장할 수 없습니다.")
    t = s.get(WbTask, g.gate_task_seq)
    from ..wk import services as wk

    start = min(act_from, act_to) if act_from else act_to
    r = wk.wk_apply_actual(s, task_key=t.task_key, act_from=start, act_to=act_to, rate=100, source="게이트", actor_seq=actor, gate_seq=g.gate_seq)
    if not r.get("ok", True):
        raise Conflict(r.get("reason") or "게이트 작업의 실적을 반영하지 못했습니다.")


def _after_end(s: Session, g: GrGate, result_text: str, by: int, *, to_name: str) -> None:
    """통과·조건부통과·스킵 뒤: 게이트 지연 이슈 종료, 다음 게이트 진행, 결과 알림."""
    G.close_delay_issue(s, g, f"게이트 {to_name}", by)
    G.reorder(s, g.pjt_seq)
    p = _pm_row(s, g)
    review_text = f"{g.cur_review_no}차 심사" if to_name != "스킵" and g.cur_review_no else "심사"
    _notify(s, "GR-02", g, [p.pm_user_seq, *team_members(s, g.pjt_seq)], dedup=f"{g.gate_seq}:{g.cur_review_no if to_name != '스킵' else 0}",
            extra={"result": result_text, "review_text": review_text})


def drafts(s: Session, g: GrGate) -> list[GrCondition]:
    """심사 중에 승인자가 써 둔 조건(판정 전 초안)."""
    if not g.in_review:
        return []
    return list(s.scalars(select(GrCondition).where(GrCondition.gate_seq == g.gate_seq, GrCondition.review_no == g.cur_review_no)
                          .order_by(GrCondition.sort_no, GrCondition.cond_seq)))


def decide(s: Session, *, gate_seq: int, user_seq: int, decision: str, decided_on: date | None = None, opinion: str | None = None,
           conditions: list[dict] | None = None) -> dict:
    """판정(Gate 승인): 통과·조건부통과·반려. 요청 때 고정된 승인자만. 통과 조건(7.2절)을 서버가 다시 판정한다.
    조건부통과의 조건은 심사 중에 저장해 둔 조건 초안과 `conditions`(`[{cond_text, owner_user_seq, due_date}]`)를 합한 것이다."""
    g = G.get(s, gate_seq)
    if g.is_void:
        raise Conflict("무효가 된 게이트입니다.")
    if not g.in_review:
        raise Conflict("판정을 기다리는 심사 요청이 없습니다.")
    rv = current_review(s, g)
    if user_seq != rv.approver_user_seq:
        raise Forbidden("이 심사의 승인자만 판정할 수 있습니다.")
    dec = str(decision or "").strip()
    if dec not in DECISIONS:
        raise Invalid("판정은 통과·조건부통과·반려 중 하나입니다.")
    today = clock.today()
    on = decided_on or today
    if on > today or on < today - timedelta(days=7):
        raise Invalid("판정일은 오늘 이전 7일까지 고를 수 있습니다.")
    text = (opinion or "").strip()
    if dec in ("조건부통과", "반려") and not text:
        raise Invalid("조건부통과·반려는 종합 의견을 넣어야 합니다.")
    blocks = pass_blocks(s, g, g.cur_review_no)
    if dec == "통과" and blocks:
        raise Conflict("통과 조건을 만족하지 못했습니다: " + "; ".join(blocks[k] for k in sorted(blocks)))
    if dec == "조건부통과" and any(k in blocks for k in (1, 5)):
        raise Conflict("조건부통과도 할 수 없습니다: " + "; ".join(blocks[k] for k in (1, 5) if k in blocks))
    conds: list[dict] = []
    if dec == "조건부통과":
        for c in drafts(s, g):
            conds.append({"cond_text": c.cond_text, "owner_user_seq": c.owner_user_seq, "due_date": c.due_date})
        conds += list(conditions or [])
        if not conds:
            raise Invalid("조건부통과는 조건이 1건 이상 있어야 합니다. 조건 탭에서 조건을 저장한 뒤 판정하십시오.")
        members = set(team_members(s, g.pjt_seq))
        for i, c in enumerate(conds, start=1):
            if not (c.get("cond_text") or "").strip():
                raise Invalid(f"조건 {i}: 조건 내용을 넣으십시오.")
            if c.get("owner_user_seq") not in members:
                raise Invalid(f"조건 {i}: 담당은 프로젝트 팀원이어야 합니다.")
            if not c.get("due_date"):
                raise Invalid(f"조건 {i}: 기한을 넣으십시오.")
    # 03이 거부하면 판정도 저장하지 않는다. 03 호출을 가장 먼저 한다.
    if dec != "반려":
        first = s.scalars(select(GrReview).where(GrReview.gate_seq == g.gate_seq, GrReview.review_no == 1)).first()
        _apply_actual(s, g, act_from=first.req_at.date() if first and first.req_at else on, act_to=on, actor=user_seq)
    now = clock.now()
    rv.status_cd, rv.decided_on, rv.decided_at, rv.decision_opinion = code("4002", dec, session=s), on, now, text or None
    frm = g.status_cd
    action = {"통과": "PASS", "조건부통과": "COND_PASS", "반려": "REJECT"}[dec]
    pending_drafts = drafts(s, g)
    if dec == "조건부통과":
        for c in pending_drafts:
            s.delete(c)  # 초안은 아래에서 정식 조건으로 다시 만든다(순번을 1부터 맞춘다)
        s.flush()
        for i, c in enumerate(conds, start=1):
            s.add(GrCondition(gate_seq=g.gate_seq, review_no=rv.review_no, sort_no=i, cond_text=c["cond_text"].strip()[:1000],
                              owner_user_seq=c["owner_user_seq"], due_date=c["due_date"], status_cd=code("4006", "미이행", session=s)))
    else:
        for c in pending_drafts:
            s.delete(c)
    g.status_cd, g.in_review = G.st(s, dec), False
    g.decided_on, g.decided_by = on, user_seq
    if text:
        g.overall_opinion = text[:2000]
    s.flush()
    G.hist(s, g, action, frm, g.status_cd, text or None, by=user_seq)
    G.recalc(s, g)
    if dec == "반려":
        _notify(s, "GR-02", g, [_pm_row(s, g).pm_user_seq, *team_members(s, g.pjt_seq)], dedup=f"{g.gate_seq}:{g.cur_review_no}",
                extra={"result": f"반려(사유: {text})", "review_text": f"{g.cur_review_no}차 심사"})
    else:
        _after_end(s, g, dec, user_seq, to_name=dec)
    return {"gate_seq": g.gate_seq, "review_no": rv.review_no, "status_cd": g.status_cd, "conditions": len(conds) if dec == "조건부통과" else 0}


def skip(s: Session, *, gate_seq: int, user_seq: int, reason: str | None) -> dict:
    """스킵(승인자, 사유 필수): 차례가 온 게이트(진행·반려, `심사중` 아님). 차수는 만들지 않는다. 게이트 작업 실적의 시작일·완료일은 판정일(오늘)이다."""
    g = G.get(s, gate_seq)
    p = _pm_row(s, g)
    if g.is_void:
        raise Conflict("무효가 된 게이트입니다.")
    if user_seq != G.approver_of(s, g, p):
        raise Forbidden("그 게이트의 승인자만 스킵할 수 있습니다.")
    if g.in_review:
        raise Conflict("심사 중인 게이트는 스킵할 수 없습니다. 판정하거나 PM이 회수해야 합니다.")
    if g.status_cd not in (G.st(s, "진행"), G.st(s, "반려")):
        raise Conflict("차례가 온 게이트(진행·반려)만 스킵할 수 있습니다.")
    if not (reason or "").strip():
        raise Invalid("스킵 사유를 넣으십시오.")
    today = clock.today()
    _apply_actual(s, g, act_from=today, act_to=today, actor=user_seq)
    frm = g.status_cd
    g.status_cd, g.decided_on, g.decided_by = G.st(s, "스킵"), today, user_seq
    s.flush()
    G.hist(s, g, "SKIP", frm, g.status_cd, reason.strip(), by=user_seq)
    G.recalc(s, g)
    _after_end(s, g, f"스킵(사유: {reason.strip()})", user_seq, to_name="스킵")
    return {"gate_seq": g.gate_seq, "status_cd": g.status_cd}


# ---------------------------------------------------------------- 조건 초안 (심사 중, 5.3절의 조건 표)


def save_conditions(s: Session, *, gate_seq: int, user_seq: int, rows: list[dict]) -> dict[str, int]:
    """심사 중에 승인자가 조건 초안을 저장한다(`rows` = `_state` A·U·D). 판정이 조건부통과일 때만 정식 조건이 된다."""
    g = G.get(s, gate_seq)
    if not g.in_review:
        raise Conflict("조건은 심사 중에만 저장할 수 있습니다. 판정 뒤에는 이행 보고·확인만 합니다.")
    rv = current_review(s, g)
    if user_seq != rv.approver_user_seq:
        raise Forbidden("조건은 이 심사의 승인자만 저장할 수 있습니다.")
    members = set(team_members(s, g.pjt_seq))
    out = {"added": 0, "updated": 0, "removed": 0}
    top = s.scalar(select(func.max(GrCondition.sort_no)).where(GrCondition.gate_seq == g.gate_seq, GrCondition.review_no == g.cur_review_no)) or 0
    for r in rows:
        state = r.get("_state")
        if state == "D":
            c = s.get(GrCondition, int(r.get("cond_seq") or 0))
            if c is not None and c.gate_seq == g.gate_seq and c.review_no == g.cur_review_no:
                s.delete(c)
                out["removed"] += 1
            continue
        if state not in ("A", "U"):
            continue
        text = (r.get("cond_text") or "").strip()
        if not text:
            raise Invalid("조건 내용을 넣으십시오.")
        if r.get("owner_user_seq") not in members:
            raise Invalid("담당은 프로젝트 팀원이어야 합니다.")
        if not r.get("due_date"):
            raise Invalid("기한을 넣으십시오.")
        if state == "A" or not r.get("cond_seq"):
            top += 1
            s.add(GrCondition(gate_seq=g.gate_seq, review_no=g.cur_review_no, sort_no=top, cond_text=text[:1000], owner_user_seq=r["owner_user_seq"],
                              due_date=r["due_date"], status_cd=code("4006", "미이행", session=s)))
            out["added"] += 1
        else:
            c = s.get(GrCondition, int(r["cond_seq"]))
            if c is None or c.gate_seq != g.gate_seq or c.review_no != g.cur_review_no:
                raise Invalid("조건을 찾을 수 없습니다. 다시 조회하십시오.")
            c.cond_text, c.owner_user_seq, c.due_date = text[:1000], r["owner_user_seq"], r["due_date"]
            out["updated"] += 1
    s.flush()
    return out


def prefill_conditions(s: Session, *, gate_seq: int, user_seq: int) -> int:
    """필수 산출물 미등록이 있으면 `산출물 등록: (작업명) (종류)` 조건 초안을 미리 채운다(5.3절). 담당은 작업 담당자(없으면 PM), 기한은 승인자가 넣는다."""
    g = G.get(s, gate_seq)
    if not g.in_review:
        raise Conflict("조건은 심사 중에만 저장할 수 있습니다.")
    rv = current_review(s, g)
    if user_seq != rv.approver_user_seq:
        raise Forbidden("조건은 이 심사의 승인자만 저장할 수 있습니다.")
    have = {c.cond_text for c in drafts(s, g)}
    p = _pm_row(s, g)
    top = s.scalar(select(func.max(GrCondition.sort_no)).where(GrCondition.gate_seq == g.gate_seq, GrCondition.review_no == g.cur_review_no)) or 0
    n = 0
    for m in deliv_missing(s, g):
        text = f"산출물 등록: {m['task_label']} ({m['kind_name']})"[:1000]
        if text in have:
            continue
        top += 1
        owner = q.main_assignee(s, m["task_seq"]) or p.pm_user_seq
        s.add(GrCondition(gate_seq=g.gate_seq, review_no=g.cur_review_no, sort_no=top, cond_text=text, owner_user_seq=owner, due_date=None,
                          status_cd=code("4006", "미이행", session=s)))
        n += 1
    s.flush()
    return n


# ---------------------------------------------------------------- 조건 이행 (7.3절, 8.3절)


def _cond(s: Session, cond_seq: int) -> tuple[GrCondition, GrGate]:
    c = s.get(GrCondition, int(cond_seq)) if cond_seq is not None else None
    if c is None:
        raise NotFound("조건을 찾을 수 없습니다.")
    g = G.get(s, c.gate_seq)
    if g.status_cd != G.st(s, "조건부통과"):
        raise Conflict("조건부통과 게이트의 조건만 처리할 수 있습니다.")
    return c, g


def cond_report(s: Session, *, cond_seq: int, user_seq: int, done_text: str | None) -> dict:
    """이행 보고(조건 담당 본인만, 이행 내용 필수): 미이행·기한경과 → 이행보고. 기한경과에서도 보고할 수 있다."""
    c, g = _cond(s, cond_seq)
    if user_seq != c.owner_user_seq:
        raise Forbidden("이행 보고는 조건 담당 본인만 할 수 있습니다.")
    if c.status_cd not in (code("4006", "미이행", session=s), code("4006", "기한경과", session=s)):
        raise Conflict("미이행이거나 기한경과인 조건만 이행 보고할 수 있습니다.")
    if not (done_text or "").strip():
        raise Invalid("이행 내용을 넣으십시오.")
    c.done_text, c.done_on = done_text.strip()[:2000], clock.today()
    c.status_cd = code("4006", "이행보고", session=s)
    s.flush()
    G.hist(s, g, "COND_DONE", g.status_cd, g.status_cd, f"조건 {c.sort_no}: {c.done_text}", by=user_seq, review_no=c.review_no)
    return {"cond_seq": c.cond_seq, "status_cd": c.status_cd}


def _can_confirm(s: Session, g: GrGate, user_seq: int) -> None:
    p = _pm_row(s, g)
    if user_seq not in {p.pm_user_seq, G.approver_of(s, g, p)}:
        raise Forbidden("조건 확인·되돌림은 PM 또는 그 게이트의 승인자만 할 수 있습니다.")


def cond_confirm(s: Session, *, cond_seq: int, user_seq: int) -> dict:
    """확인(PM 또는 승인자): 이행 보고가 있는 조건 → 확인. 연결된 기한경과 이슈를 종료 처리한다(7.3절)."""
    c, g = _cond(s, cond_seq)
    _can_confirm(s, g, user_seq)
    if c.done_on is None or c.status_cd not in (code("4006", "이행보고", session=s), code("4006", "기한경과", session=s)):
        raise Conflict("이행 보고가 있는 조건만 확인할 수 있습니다.")
    c.status_cd, c.confirmed_by, c.confirmed_on = code("4006", "확인", session=s), user_seq, clock.today()
    s.flush()
    G.hist(s, g, "COND_CONFIRM", g.status_cd, g.status_cd, f"조건 {c.sort_no}", by=user_seq, review_no=c.review_no)
    from . import issue as iss

    iss.close(s, src_cd="GR_COND", src_key=str(c.cond_seq), reason="조건 이행 확인", acted_by=user_seq)
    return {"cond_seq": c.cond_seq, "status_cd": c.status_cd}


def cond_return(s: Session, *, cond_seq: int, user_seq: int, opinion: str | None) -> dict:
    """되돌림(PM 또는 승인자, 의견 필수): 이행보고 → 미이행."""
    c, g = _cond(s, cond_seq)
    _can_confirm(s, g, user_seq)
    if c.done_on is None or c.status_cd not in (code("4006", "이행보고", session=s), code("4006", "기한경과", session=s)):
        raise Conflict("이행 보고가 있는 조건만 되돌릴 수 있습니다.")
    if not (opinion or "").strip():
        raise Invalid("되돌리는 의견을 넣으십시오.")
    c.status_cd, c.done_on = code("4006", "미이행", session=s), None
    s.flush()
    G.hist(s, g, "COND_RETURN", g.status_cd, g.status_cd, f"조건 {c.sort_no}: {opinion.strip()}", by=user_seq, review_no=c.review_no)
    return {"cond_seq": c.cond_seq, "status_cd": c.status_cd}

