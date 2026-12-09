"""04 게이트 만들기와 맞추기 (설계서 04 4.2절 게이트 상태, 7.1절 게이트 만들기, 7.4절 게이트 지연 이슈의 종료).

`services.gate_sync`가 이 파일의 `sync`를 부른다. 다른 게이트 파일(`gate_check.py`·`gate_review.py`·`gate_daily.py`·`gate_view.py`)이 같이 쓰는
작은 도우미(상태 이름, 이력 한 줄, 승인자·점검자, 점수 계산)도 여기에 둔다. 모두 부른 쪽 트랜잭션 안에서 일하고 커밋하지 않는다.

상태 전이는 4.2절 표를 따른다: 심사 요청이 들어가도 상태는 `진행` 그대로이고 `in_review`(심사중)만 켠다. 앞 게이트가 모두 끝나야(통과·조건부통과·스킵)
다음 게이트가 `진행`이 된다.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import NotFound

from ..pj.models import PjProject, WbStage, WbTask
from . import qutil as q
from .models import GrCheck, GrCheckTmpl, GrCondition, GrGate, GrGateHist, GrReview

AREAS = ("일정", "품질", "원가", "산출물", "이슈·리스크")  # 4004 순서 = 카드의 점 5개 순서
RESULT_LETTER = {"Pass": "P", "Partial": "A", "Fail": "F", "미점검": "N"}
_WORST = {"F": 4, "A": 3, "N": 2, "P": 1}  # 영역 결과: 나쁜 순서 Fail > Partial > 미점검 > Pass (7.1절)
LIVE = ("대기", "진행", "반려")  # 끝나지 않은 게이트(4.2절). 반려는 차례가 온 채로 보완 중


def st(s: Session, name: str) -> str:
    return code("4001", name, session=s)


def ended_cds(s: Session) -> set[str]:
    return {st(s, n) for n in q.ENDED_GATE_NAMES}


def live_cds(s: Session) -> set[str]:
    return {st(s, n) for n in LIVE}


def get(s: Session, gate_seq: int | None) -> GrGate:
    g = s.get(GrGate, int(gate_seq)) if gate_seq is not None else None
    if g is None:
        raise NotFound("게이트를 찾을 수 없습니다.")
    return g


def gates_of(s: Session, pjt_seq: int, *, with_void: bool = False) -> list[GrGate]:
    """프로젝트의 게이트, 판정 순서대로(무효는 뺀다)."""
    w = [GrGate.pjt_seq == pjt_seq]
    if not with_void:
        w.append(GrGate.is_void == False)  # noqa: E712
    return list(s.scalars(select(GrGate).where(*w).order_by(GrGate.gate_no, GrGate.gate_seq)))


def approver_of(s: Session, g: GrGate, p: PjProject | None = None) -> int | None:
    """승인자: 지정이 없으면 프로젝트 PMO를 그때그때 읽는다(7.1절 3)."""
    if g.approver_user_seq:
        return g.approver_user_seq
    p = p or s.get(PjProject, g.pjt_seq)
    return p.pmo_user_seq if p is not None else None


def checker_of(s: Session, g: GrGate, p: PjProject | None = None) -> int | None:
    """점검자: 비우면 승인자."""
    return g.checker_user_seq or approver_of(s, g, p)


def plan_to_of(s: Session, g: GrGate) -> date | None:
    """계획일 = 게이트 작업의 계획완료일(02 `wb_task.plan_to`)."""
    if g.gate_task_seq is None:
        return None
    return s.scalar(select(WbTask.plan_to).where(WbTask.task_seq == g.gate_task_seq))


def hist(s: Session, g: GrGate, action: str, frm: str | None = None, to: str | None = None, opinion: str | None = None,
         by: int | None = None, review_no: int | None = None) -> GrGateHist:
    """게이트 처리 이력 한 줄(8.4절). 배치면 `by`를 비운다."""
    h = GrGateHist(gate_seq=g.gate_seq, review_no=g.cur_review_no if review_no is None else review_no, action=action, from_status_cd=frm,
                   to_status_cd=to, opinion=(opinion or None) and opinion[:2000], acted_by=by, acted_at=clock.now())
    s.add(h)
    s.flush()
    return h


def active_review_no(s: Session, g: GrGate) -> int:
    """점검 결과가 놓인 차수: 심사중이면 현재 차수의 사본, 통과·조건부통과면 그 판정 차수, 나머지(대기·진행·반려·스킵)는 준비 중(0)."""
    if g.in_review:
        return g.cur_review_no
    if g.cur_review_no and g.status_cd in (st(s, "통과"), st(s, "조건부통과")):
        return g.cur_review_no
    return 0


def stage_tasks(s: Session, g: GrGate) -> list[WbTask]:
    """그 게이트의 STAGE 행 아래 모든 작업(자손). STAGE 행 자신은 넣지 않는다."""
    if g.stage_task_seq is None:
        return []
    out: list[WbTask] = []
    frontier = {g.stage_task_seq}
    seen = set(frontier)
    while frontier:
        kids = [t for t in s.scalars(select(WbTask).where(WbTask.parent_seq.in_(frontier)).order_by(WbTask.sort_no, WbTask.task_seq))
                if t.task_seq not in seen]
        out += kids
        frontier = {t.task_seq for t in kids}
        seen |= frontier
    return out


# ---------------------------------------------------------------- 점수 계산 (7.1절)


def recalc(s: Session, g: GrGate) -> None:
    """점 5개(`area_result`)와 건수(`cnt_*`)를 다시 계산해 저장한다(5.2절 규칙 3). 현재 차수(요청 전이면 준비 중 항목) 기준."""
    rows = list(s.scalars(select(GrCheck).where(GrCheck.gate_seq == g.gate_seq, GrCheck.review_no == active_review_no(s, g))))
    names = {c: code_name(c, session=s) for c in {r.result_cd for r in rows if r.result_cd}}
    cnt = {"P": 0, "A": 0, "F": 0, "N": 0}
    area_rank: dict[str, str] = {}
    area_cds = {n: code("4004", n, session=s) for n in AREAS}
    for r in rows:
        letter = RESULT_LETTER.get(names.get(r.result_cd) or "미점검", "N")
        cnt[letter] += 1
        cur = area_rank.get(r.area_cd)
        if cur is None or _WORST[letter] > _WORST[cur]:
            area_rank[r.area_cd] = letter
    g.cnt_pass, g.cnt_partial, g.cnt_fail, g.cnt_none = cnt["P"], cnt["A"], cnt["F"], cnt["N"]
    g.area_result = "".join(area_rank.get(area_cds[n], "N") for n in AREAS)  # 항목이 없는 영역은 미점검(회색 점)
    s.flush()


def progress(g: GrGate) -> int:
    """점검 진행률 = (Pass + Partial + Fail) ÷ 전체 × 100, 소수 버림(7.1절)."""
    total = g.cnt_pass + g.cnt_partial + g.cnt_fail + g.cnt_none
    return 0 if total == 0 else (g.cnt_pass + g.cnt_partial + g.cnt_fail) * 100 // total


# ---------------------------------------------------------------- 대기·진행 정하기 (4.2절)


def reorder(s: Session, pjt_seq: int, *, new_seqs: set[int] | None = None, changed: list[dict] | None = None) -> list[dict]:
    """끝나지 않은 게이트의 대기·진행을 다시 정한다: 앞 게이트(무효 제외)가 없거나 모두 끝났으면 `진행`, 아니면 `대기`.
    반려·심사중인 게이트는 그대로 둔다. 새로 만든 게이트(`new_seqs`)는 바뀐 것으로 세지 않는다. 바뀐 게이트의 목록을 돌려준다(`changed`에도 쌓는다)."""
    changed = changed if changed is not None else []
    new_seqs = new_seqs or set()
    wait, going, ended = st(s, "대기"), st(s, "진행"), ended_cds(s)
    prev_all_ended = True
    for g in gates_of(s, pjt_seq):
        if g.status_cd in (wait, going) and not g.in_review:
            want = going if prev_all_ended else wait
            if g.status_cd != want:
                frm, g.status_cd = g.status_cd, want
                s.flush()
                if want == going:
                    hist(s, g, "OPEN", frm, want)  # 대기 → 진행 (4.2절). 진행 → 대기는 이력 동작 목록에 없어 이력을 남기지 않는다
                if g.gate_seq not in new_seqs:
                    changed.append({"gate_seq": g.gate_seq, "gate_code": g.gate_code, "from_status_cd": frm, "to_status_cd": want})
            elif g.gate_seq in new_seqs and want == going:
                hist(s, g, "OPEN", wait, going)
        if g.status_cd not in ended:
            prev_all_ended = False
    return changed


def close_delay_issue(s: Session, g: GrGate, reason: str, by: int | None = None) -> None:
    """게이트가 끝나거나 무효가 되면(또는 지연이 풀리면) 게이트 지연 이슈를 종료 처리한다(7.4절)."""
    from . import issue as iss

    if g.delay_issue_seq is None:
        return
    iss.close(s, src_cd="GR_DELAY", src_key=str(g.gate_seq), reason=reason, acted_by=by)


# ---------------------------------------------------------------- 게이트 맞추기 (7.1절)


def _copy_templates(s: Session, g: GrGate) -> int:
    """`gr_check_tmpl`의 사용 중인 항목을 `gr_check`(차수 0)로 복사한다. 기준을 고쳐도 이미 만든 게이트는 바뀌지 않는다(3.3절)."""
    kind = code("4005", "체크리스트", session=s)
    n = 0
    for t in s.scalars(select(GrCheckTmpl).where(GrCheckTmpl.stage_seq == g.stage_seq, GrCheckTmpl.is_used == True)  # noqa: E712
                       .order_by(GrCheckTmpl.sort_no, GrCheckTmpl.tmpl_seq)):
        s.add(GrCheck(gate_seq=g.gate_seq, review_no=0, kind_cd=kind, sort_no=1000 + t.sort_no, tmpl_seq=t.tmpl_seq, area_cd=t.area_cd,
                      item_name=t.item_name, criteria=t.criteria, ref_src=t.ref_src, is_required=bool(t.is_required), is_user_added=False))
        n += 1
    s.flush()
    return n


def _pick_gate_task(tasks: list[WbTask], key_flag: str) -> WbTask | None:
    """게이트 작업 = STAGE 아래 작업종류 `Key`인 작업 중 계획완료일이 가장 늦은 것. 같으면 작업순서가 뒤인 것(7.1절 2)."""
    keys = [t for t in tasks if t.task_flag_cd == key_flag]
    if not keys:
        return None
    return max(keys, key=lambda t: (t.plan_to or date.min, t.disp_id or 0, t.task_seq))


def sync(s: Session, *, pjt_seq: int) -> dict[str, Any]:
    """게이트 맞추기 처리의 본문(`services.gate_sync`). 입력·출력은 그 독스트링이 정답이다.

    ① STAGE 행마다 게이트를 만든다(없을 때만, 점검 기준을 차수 0으로 복사). ② 게이트 작업이 바뀌면 `gate_task_seq`를 고친다. ③ 끝나지 않은 게이트의
    대기·진행을 다시 정한다. ④ WBS에서 사라진 STAGE의 게이트는 차수가 0이면 `is_void`로 둔다(차수가 있으면 02가 지우지 못하므로 그대로 둔다).
    """
    out: dict[str, Any] = {"created": 0, "updated": 0, "voided": 0, "status_changed": [], "warnings": []}
    p = s.get(PjProject, pjt_seq)
    if p is None:
        return out
    tasks = list(s.scalars(select(WbTask).where(WbTask.pjt_seq == pjt_seq)))
    stage_type, key_flag = code("2004", "STAGE", session=s), code("2005", "Key", session=s)
    kids: dict[int, list[WbTask]] = {}
    for t in tasks:
        if t.parent_seq is not None:
            kids.setdefault(t.parent_seq, []).append(t)

    def below(root: WbTask) -> list[WbTask]:
        res, stack = [], list(kids.get(root.task_seq, []))
        while stack:
            t = stack.pop()
            res.append(t)
            stack.extend(kids.get(t.task_seq, []))
        return res

    stage_rows: dict[int, WbTask] = {}
    for t in sorted(tasks, key=lambda x: (x.sort_no or 0, x.task_seq)):
        if t.task_type_cd == stage_type and t.stage_seq is not None:
            stage_rows.setdefault(t.stage_seq, t)
    stages = {w.stage_seq: w for w in s.scalars(select(WbStage).where(WbStage.stage_seq.in_(set(stage_rows) or {-1})))}
    gates = {g.stage_seq: g for g in gates_of(s, pjt_seq)}
    new_seqs: set[int] = set()
    wait = st(s, "대기")

    for stage_seq, row in sorted(stage_rows.items(), key=lambda kv: (stages[kv[0]].stage_order if kv[0] in stages else 99, kv[0])):
        ws = stages.get(stage_seq)
        if ws is None:
            continue
        gate_task = _pick_gate_task(below(row), key_flag)
        g = gates.get(stage_seq)
        if gate_task is None:
            out["warnings"].append(f"STAGE ({ws.stage_name})에 게이트 작업(Key)이 없습니다")
            if g is not None and g.gate_task_seq is not None:
                g.gate_task_seq = None  # 게이트 작업이 사라졌다. 게이트는 그대로 둔다(저장은 막지 않는다)
                out["updated"] += 1
            continue
        if g is None:
            g = GrGate(pjt_seq=pjt_seq, stage_seq=stage_seq, gate_no=ws.stage_order, gate_code=ws.gate_code, gate_name=ws.gate_name,
                       stage_task_seq=row.task_seq, gate_task_seq=gate_task.task_seq, status_cd=wait, in_review=False, cur_review_no=0,
                       approver_user_seq=None, checker_user_seq=None, area_result="NNNNN")
            s.add(g)
            s.flush()
            _copy_templates(s, g)
            recalc(s, g)
            hist(s, g, "CREATE", None, wait, review_no=0)
            new_seqs.add(g.gate_seq)
            out["created"] += 1
            continue
        changed = False
        for attr, val in (("stage_task_seq", row.task_seq), ("gate_task_seq", gate_task.task_seq), ("gate_no", ws.stage_order),
                          ("gate_code", ws.gate_code), ("gate_name", ws.gate_name)):
            if getattr(g, attr) != val:
                setattr(g, attr, val)  # 차수가 있는 게이트도 계획일만 달라진다(7.1절 3)
                changed = True
        if changed:
            out["updated"] += 1

    for stage_seq, g in gates.items():
        if stage_seq not in stage_rows and g.cur_review_no == 0:
            g.is_void = True  # WBS에서 STAGE가 빠졌다. 행은 남기고 화면에서만 뺀다(7.1절 4)
            s.flush()
            hist(s, g, "VOID", g.status_cd, g.status_cd, "WBS에서 STAGE가 빠짐", review_no=0)
            close_delay_issue(s, g, "게이트가 무효가 되었습니다.")
            out["voided"] += 1

    reorder(s, pjt_seq, new_seqs=new_seqs, changed=out["status_changed"])
    s.flush()
    return out
