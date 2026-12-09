"""04 게이트 점검 항목과 점검 결과 (설계서 04 3.3·3.4절, 5.2절 규칙 1~3, 7.1절 점검 결과·제안값·영역 결과).

- 점검 대상 작업 행: 그 STAGE 아래 말단 작업 중 작업종류 `주요`·`Key`인 작업(게이트 작업 자신은 뺀다). 판정 전이고 `심사중`이 아닌 게이트를 열 때마다
  02의 작업 목록과 다시 맞춘다(`sync_task_rows`). 입력한 결과·의견은 작업 키(`task_seq`)로 남는다.
- 참고값(`ref_src`): 05·06·이 문서의 이슈·리스크·산출물에서 읽는다. 다른 모듈 처리는 함수 안에서 늦게 부르고, 실패하면 `—`다.
- 제안값(`suggest_cd`)은 결과가 아니다. 점검자가 결과를 넣어야 결과가 된다.
- 점검 결과를 고칠 수 있는 사람: 대기·진행·반려는 PM과 점검자, `심사중`은 승인자와 점검자. 끝난 게이트는 고칠 수 없다(5.2절 규칙 1).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid

from ..pj.models import PjProject, WbTask, WbTaskAssign
from . import gate as G
from . import qutil as q
from .models import GrCheck, GrGate, IsIssue, RkRisk

TASK_FLAGS = ("주요", "Key")  # 점검 대상 작업의 작업종류(3.4절)
REF_SRC = ("NONE", "PROC", "NCR", "COST", "ISSUE", "RISK", "DELIV")


def _names(s: Session, cds) -> dict[str, str]:
    return {c: code_name(c, session=s) for c in set(cds) if c}


def target_tasks(s: Session, g: GrGate) -> list[WbTask]:
    """점검 대상 작업(3.4절): STAGE 아래 말단 중 `주요`·`Key`, 게이트 작업은 뺀다. 작업순서(disp_id) 순서."""
    flags = {code("2005", n, session=s) for n in TASK_FLAGS}
    rows = [t for t in G.stage_tasks(s, g) if t.is_leaf and t.task_flag_cd in flags and t.task_seq != g.gate_task_seq]
    return sorted(rows, key=lambda t: (t.disp_id or 0, t.task_seq))


def editable(s: Session, g: GrGate) -> bool:
    """점검 항목을 고칠 수 있는 상태: 무효 아님, 판정 전(대기·진행·반려)이고 `심사중`이 아님(5.2절 규칙 2)."""
    return (not g.is_void) and (not g.in_review) and g.status_cd in G.live_cds(s)


# ---------------------------------------------------------------- 점검 대상 작업 행 맞추기 (7.1절)


def sync_task_rows(s: Session, g: GrGate) -> dict[str, int]:
    """차수 0의 작업 행을 점검 대상 작업과 맞춘다: 새 작업은 행을 더하고, 사라진 작업의 행은 지운다. 판정 전·심사중 아님일 때만 한다."""
    out = {"added": 0, "removed": 0}
    if not editable(s, g):
        return out
    kind = code("4005", "점검 대상 작업", session=s)
    area = code("4004", "산출물", session=s)
    targets = {t.task_seq: t for t in target_tasks(s, g)}
    rows = list(s.scalars(select(GrCheck).where(GrCheck.gate_seq == g.gate_seq, GrCheck.review_no == 0, GrCheck.kind_cd == kind)))
    have = {r.task_seq: r for r in rows}
    for r in rows:
        if r.task_seq not in targets:
            s.delete(r)
            out["removed"] += 1
    for seq, t in targets.items():
        name = (t.task_name or "")[:200]
        crit = None
        r = have.get(seq)
        if r is None:
            s.add(GrCheck(gate_seq=g.gate_seq, review_no=0, kind_cd=kind, sort_no=t.disp_id or 0, task_seq=seq, area_cd=area, item_name=name,
                          is_required=True, is_user_added=False, criteria=crit))
            out["added"] += 1
        else:
            r.item_name, r.sort_no = name, t.disp_id or 0
    s.flush()
    return out


# ---------------------------------------------------------------- 작업 행의 상태·산출물·제안값 (7.1절 표)


def _task_status_names(s: Session, tasks: list[WbTask]) -> dict[int, str]:
    """03 `wk_task_state.status_cd`의 이름(완료·지연·진행중·시작전). 판정 줄이 없으면 완료율로 짐작한다."""
    out: dict[int, str] = {}
    try:
        from ..wk.models import WkTaskState

        for st in s.scalars(select(WkTaskState).where(WkTaskState.task_seq.in_([t.task_seq for t in tasks] or [-1]))):
            out[st.task_seq] = code_name(st.status_cd, session=s) or "시작전"
    except Exception:  # noqa: BLE001  03 표가 없는 환경
        pass
    for t in tasks:
        if t.task_seq not in out:
            rate = float(t.done_rate or 0)
            out[t.task_seq] = "완료" if rate >= 100 else ("진행중" if rate > 0 else "시작전")
    return out


def _deliv(s: Session, task_seqs: list[int]) -> dict[int, dict]:
    """04 `deliv_required_check`. 없는 키는 필수 아님으로 본다."""
    if not task_seqs:
        return {}
    from . import services as svc

    try:
        return svc.deliv_required_check(s, task_seqs=list(task_seqs)) or {}
    except Exception:  # noqa: BLE001
        return {}


def _blockers(s: Session, tasks: list[WbTask]) -> dict[str, dict]:
    """05 `task_blockers`(task_key → {ncrs, mats, block_100}). 05가 없으면 빈 딕셔너리."""
    if not tasks:
        return {}
    try:
        from ..mf import services as mf

        return mf.task_blockers(s, task_keys=[t.task_key for t in tasks]) or {}
    except Exception:  # noqa: BLE001
        return {}


def suggest_for_task(status: str, req: dict | None, has_ncr: bool) -> str:
    """작업 행의 제안값(7.1절 표). 미결 NCR이 걸려 있으면 상태와 상관없이 Fail."""
    if has_ncr:
        return "Fail"
    required = bool(req and req.get("is_required"))
    ok = (not required) or bool(req and req.get("registered"))
    if status == "완료":
        return "Pass" if ok else "Fail"
    if status in ("진행중", "지연"):
        return "Partial" if ok else "Fail"
    return "Fail"


def task_info(s: Session, g: GrGate, task_seqs: list[int]) -> dict[int, dict]:
    """작업 행 화면 값: 호기·계획·담당자·실적·상태·지정 산출물·등록 여부·점검 기준 글·제안값."""
    tasks = {t.task_seq: t for t in s.scalars(select(WbTask).where(WbTask.task_seq.in_(task_seqs or [-1])))}
    lst = list(tasks.values())
    status = _task_status_names(s, lst)
    dc = _deliv(s, list(tasks))
    bl = _blockers(s, lst)
    assign = {}
    for a in s.scalars(select(WbTaskAssign).where(WbTaskAssign.task_seq.in_(task_seqs or [-1])).order_by(WbTaskAssign.is_main.desc(), WbTaskAssign.user_seq)):
        assign.setdefault(a.task_seq, a.user_seq)
    kinds = {}
    kind_ids = {t.deliv_kind_seq for t in lst if t.deliv_kind_seq}
    if kind_ids:
        from .models import DvKind

        kinds = {k.kind_seq: k.kind_name for k in s.scalars(select(DvKind).where(DvKind.kind_seq.in_(kind_ids)))}
    out = {}
    for seq, t in tasks.items():
        req = dc.get(seq)
        ncrs = (bl.get(t.task_key) or {}).get("ncrs") or []
        crit = kinds.get(t.deliv_kind_seq) or "미지정"
        if ncrs:
            crit += "; " + ", ".join(f"NCR ({n.get('ncr_no')})" for n in ncrs)
        out[seq] = {
            "task": t, "status": status[seq], "assignee_seq": assign.get(seq), "deliv_kind": kinds.get(t.deliv_kind_seq) or "미지정",
            "registered": bool(req and req.get("registered")), "required": bool(req and req.get("is_required")), "criteria": crit,
            "suggest": suggest_for_task(status[seq], req, bool(ncrs)), "ncr_nos": [n.get("ncr_no") for n in ncrs],
        }
    return out


# ---------------------------------------------------------------- 참고값 (3.3절 `ref_src`, 5.2절 체크리스트 표)


def ref_value(s: Session, g: GrGate, src: str | None, user_seq: int | None) -> tuple[str | None, str | None]:
    """체크리스트 행의 `(참고값 글, 제안 결과 이름)`. 제안은 `NCR`(0건 Pass, 1건 이상 Fail)과 `ISSUE`(0건 Pass)만 한다(7.1절)."""
    if not src or src == "NONE":
        return None, None
    try:
        if src == "DELIV":
            tasks = [t.task_seq for t in target_tasks(s, g)] + ([g.gate_task_seq] if g.gate_task_seq else [])
            dc = _deliv(s, tasks)
            need = [v for v in dc.values() if v.get("is_required")]
            return f"필수 {len(need)}건 중 등록 {sum(1 for v in need if v.get('registered'))}건", None
        if src == "PROC":
            from ..mf import services as mf

            m = mf.mat_summary(s, pjt_seq=g.pjt_seq)
            return (f"연결 자재 {m['linked_cnt']}행 중 입고 {m['in_done_cnt']}, 경고 {m['alert_cnt']}건(최대 제작 영향 {m['max_impact_days']}일)", None)
        if src == "NCR":
            from ..mf import services as mf

            ncrs = mf.list_ncr(s, pjt_seq=g.pjt_seq, status="open", stage_seq=g.stage_seq) or []
            if not ncrs:
                return "미결 0건", "Pass"
            return f"미결 {len(ncrs)}건: " + ", ".join(str(n.get("ncr_no")) for n in ncrs[:5]), "Fail"
        if src == "COST":
            from ..rp import services as rp

            c = rp.ct_pjt_summary(s, pjt_seq=g.pjt_seq, viewer_user_seq=user_seq or 0)
            if c.get("forbidden"):
                return "—", None
            f = lambda v: "—" if v is None else f"{v}%"  # noqa: E731
            return f"품의 집행률 {f(c.get('appro_rate'))}, 원가 집행률 {f(c.get('cost_rate'))}", None
        if src == "ISSUE":
            n = open_issue_count(s, g)
            return f"미결 {n}건", ("Pass" if n == 0 else None)
        if src == "RISK":
            n = s.scalar(select(func.count()).select_from(RkRisk).where(RkRisk.pjt_seq == g.pjt_seq)) or 0
            return f"리스크 {n}건 등록", None
    except Exception:  # noqa: BLE001  상대 모듈이 없거나 실패해도 점검 화면은 열려야 한다
        return "—", None
    return None, None


def open_issue_count(s: Session, g: GrGate) -> int:
    """그 STAGE 작업에 걸린 미결 이슈(종료·취소 아님) 수. STAGE 행·게이트 작업 포함."""
    ids = [t.task_seq for t in G.stage_tasks(s, g)] + [x for x in (g.stage_task_seq, g.gate_task_seq) if x]
    closed = {code("4011", n, session=s) for n in ("종료", "취소")}
    return s.scalar(select(func.count()).select_from(IsIssue).where(IsIssue.pjt_seq == g.pjt_seq, IsIssue.task_seq.in_(ids or [-1]),
                                                                     IsIssue.status_cd.not_in(closed))) or 0


def refresh(s: Session, g: GrGate, user_seq: int | None) -> None:
    """고칠 수 있는 게이트를 열 때: 작업 행을 맞추고 참고값·제안값을 다시 읽어 저장한다(요청 때의 값은 차수 사본에 따로 남는다)."""
    if not editable(s, g):
        return
    sync_task_rows(s, g)
    rows = list(s.scalars(select(GrCheck).where(GrCheck.gate_seq == g.gate_seq, GrCheck.review_no == 0).order_by(GrCheck.sort_no, GrCheck.check_seq)))
    info = task_info(s, g, [r.task_seq for r in rows if r.task_seq])
    kind_task = code("4005", "점검 대상 작업", session=s)
    cache: dict[str, tuple[str | None, str | None]] = {}
    for r in rows:
        if r.kind_cd == kind_task:
            i = info.get(r.task_seq)
            if i is not None:
                r.suggest_cd = code("4003", i["suggest"], session=s)
                r.criteria = i["criteria"][:500]
            continue
        src = r.ref_src or "NONE"
        if src not in cache:
            cache[src] = ref_value(s, g, src, user_seq)
        text, sug = cache[src]
        r.ref_value = (text or None) and text[:500]
        r.suggest_cd = code("4003", sug, session=s) if sug else None
    s.flush()
    G.recalc(s, g)


# ---------------------------------------------------------------- 점검 결과 입력 (5.2절 규칙 1)


def check_right(s: Session, g: GrGate, user_seq: int) -> str:
    """점검 결과·항목을 고칠 수 있는 사람인지 정한다. 반환 `pm`/`checker`/`approver`, 아니면 `Forbidden`, 끝난 게이트는 `Conflict`."""
    if g.is_void:
        raise Conflict("무효가 된 게이트입니다.")
    if g.status_cd in G.ended_cds(s):
        raise Conflict("끝난 게이트(통과·조건부통과·스킵)의 점검 결과는 고칠 수 없습니다.")
    p = s.get(PjProject, g.pjt_seq)
    checker, approver = G.checker_of(s, g, p), G.approver_of(s, g, p)
    if g.in_review:
        if user_seq == checker:
            return "checker"
        if user_seq == approver:
            return "approver"
        raise Forbidden("심사 중에는 승인자와 점검자만 점검 결과를 고칠 수 있습니다.")
    if p is not None and user_seq == p.pm_user_seq:
        return "pm"
    if user_seq == checker:
        return "checker"
    raise Forbidden("PM과 점검자만 점검 결과를 고칠 수 있습니다.")


def _result_cd(s: Session, v: Any) -> str | None:
    if v is None or str(v).strip() == "":
        return None
    cd = q.cd(s, "4003", str(v).strip())
    return None if code_name(cd, session=s) == "미점검" else cd  # 미점검은 결과가 없는 것과 같다


def save_results(s: Session, *, gate_seq: int, user_seq: int, rows: list[dict] | None = None, overall_opinion: str | None = ..., checker_user_seq: Any = ...,
                 added: list[dict] | None = None, removed: list[int] | None = None) -> dict[str, int]:
    """점검 결과·의견 저장. `rows` = `[{check_seq, result_cd, opinion}]`(차수 0, 심사중이면 현재 차수의 사본), `added` = `[{area_cd, item_name, criteria}]`
    (PM이 더하는 항목), `removed` = 지울 `check_seq`(필수 아닌 항목, 판정 전·심사중 아님·PM만). 저장 뒤 영역 결과·건수를 다시 계산한다(5.2절 규칙 3)."""
    g = G.get(s, gate_seq)
    who = check_right(s, g, user_seq)
    p = s.get(PjProject, g.pjt_seq)
    now = clock.now()
    n = {"saved": 0, "added": 0, "removed": 0}
    review = G.active_review_no(s, g)
    for r in rows or []:
        c = s.get(GrCheck, int(r.get("check_seq") or 0))
        if c is None or c.gate_seq != g.gate_seq or c.review_no != review:
            raise Invalid("점검 항목을 찾을 수 없습니다. 다시 조회하십시오.")
        changed = False
        if "result_cd" in r:
            new = _result_cd(s, r["result_cd"])
            if new != c.result_cd:
                c.result_cd = new
                c.checked_by, c.checked_at = (user_seq, now) if new else (None, None)
                changed = True
        if "opinion" in r and (r["opinion"] or None) != (c.opinion or None):
            c.opinion = (r["opinion"] or None) and str(r["opinion"])[:1000]
            changed = True
        n["saved"] += int(changed)
    if added or removed:
        if who != "pm" or g.in_review:
            raise Forbidden("항목 더하기·빼기는 판정 전이고 심사 중이 아닐 때 PM만 할 수 있습니다.")
    for a in added or []:
        name = (a.get("item_name") or "").strip()
        if not name:
            raise Invalid("점검 항목 이름을 넣으십시오.")
        area = q.cd(s, "4004", a.get("area_cd"))
        if area is None:
            raise Invalid("평가 영역을 고르십시오.")
        top = s.scalar(select(func.max(GrCheck.sort_no)).where(GrCheck.gate_seq == g.gate_seq, GrCheck.review_no == 0)) or 0
        s.add(GrCheck(gate_seq=g.gate_seq, review_no=0, kind_cd=code("4005", "체크리스트", session=s), sort_no=max(top, 1000) + 1, area_cd=area,
                      item_name=name[:200], criteria=(a.get("criteria") or None) and str(a["criteria"])[:500], ref_src="NONE", is_required=False,
                      is_user_added=True))
        n["added"] += 1
    for seq in removed or []:
        c = s.get(GrCheck, int(seq))
        if c is None or c.gate_seq != g.gate_seq or c.review_no != 0:
            raise Invalid("지울 항목을 찾을 수 없습니다.")
        if c.kind_cd == code("4005", "점검 대상 작업", session=s):
            raise Conflict("점검 대상 작업 행은 지울 수 없습니다(작업 목록과 맞춰집니다).")
        if c.is_required:
            raise Conflict("필수 항목은 뺄 수 없습니다.")
        s.delete(c)
        n["removed"] += 1
    if overall_opinion is not ...:
        g.overall_opinion = (overall_opinion or None) and str(overall_opinion)[:2000]
    if checker_user_seq is not ...:
        if who != "pm":
            raise Forbidden("점검자는 PM이 정합니다.")
        if checker_user_seq is not None and p is not None and checker_user_seq == p.pm_user_seq:
            raise Invalid("PM은 점검자가 될 수 없습니다.")
        g.checker_user_seq = checker_user_seq
    s.flush()
    G.recalc(s, g)
    return n


def missing_required(s: Session, g: GrGate, review_no: int = 0) -> list[GrCheck]:
    """필수 항목 가운데 결과가 없는 것(작업 행 포함)."""
    return list(s.scalars(select(GrCheck).where(GrCheck.gate_seq == g.gate_seq, GrCheck.review_no == review_no, GrCheck.is_required == True,  # noqa: E712
                                                 GrCheck.result_cd.is_(None)).order_by(GrCheck.sort_no, GrCheck.check_seq)))


def counts(s: Session, g: GrGate, review_no: int) -> dict[str, int]:
    """그 차수 행의 Pass·Partial·Fail·미점검 건수."""
    rows = list(s.scalars(select(GrCheck.result_cd).where(GrCheck.gate_seq == g.gate_seq, GrCheck.review_no == review_no)))
    names = _names(s, rows)
    c = {"pass": 0, "partial": 0, "fail": 0, "none": 0}
    for r in rows:
        c[{"Pass": "pass", "Partial": "partial", "Fail": "fail"}.get(names.get(r) or "", "none")] += 1
    return c


def today() -> date:
    return clock.today()
