"""조달 경고 (설계서 05 7.5절, 4.4절 경고 상태): 계산·열고 닫기, 확인(05-08 `경고 확인`), MF-02 대상 추출.

경고 4종(코드 5007)과 심한 정도(1 주의, 2 경고)는 7.5절 표 그대로다. 기준일은 오늘, D는 현재 납품예정일이다.
- 납품 지연: ERP 지연 일수 > 0 → 값 = 지연 일수 (2)
- 제작 영향: 소요 작업이 연결되어 있고 완료가 아니며 D > 소요 작업 계획시작일 → D − 계획시작일 (2)
- 작업 계획 초과: 조달 작업이 연결되어 있고 완료가 아니며 D > 조달 작업 계획완료일 → D − 계획완료일 (1)
- 미발주: 진행 단계가 요청 전·요청·품의, 조달 작업이 연결되어 있고 조달 작업 계획완료일 − 기준일 ≤ `MF_NOPO_WARN_DAYS` → 남은 일수 (1)
입고수량이 필요수량에 이르렀거나 `ERP에서 없어짐`인 행은 계산하지 않고 열린 경고를 닫는다. D가 없으면 제작 영향·작업 계획 초과는 계산하지 않는다.

행의 경고 상태(`mf_mat.alert_level`): 열린 경고가 없으면 0, 모두 확인됐으면 9(확인함), 아니면 열린 경고 중 가장 큰 심한 정도(1·2).
확인은 그 시점의 값(`ack_days`)을 남기고, 값이 그보다 나빠지면 확인이 풀린다(`ack_days`를 비운다. 확인자·메모는 기록으로 남는다).
"나빠진다"는 미발주만 남은 일수가 줄어드는 쪽이고 나머지는 일수가 늘어나는 쪽이다.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Conflict, Invalid, NotFound

from ..sy.services import config, dept_of
from .common import TaskIndex, cd
from .models import MfMat, MfMatAlert, MfMatLink, MfUnit

SEVERITY = {"납품 지연": 2, "제작 영향": 2, "작업 계획 초과": 1, "미발주": 1}
NOPO_STAGES = ("요청 전", "요청", "품의")
WORSEN_NOTIFY_DAYS = 7  # 알린 값보다 이 일수를 넘게 나빠지면 다시 알린다(7.8절 MF-02)


def worse_by(kind: str, cur: int | None, ref: int | None) -> int:
    """`ref`보다 `cur`이 얼마나 나쁜가(양수가 나쁨). 미발주는 남은 일수가 줄수록 나쁘다."""
    if cur is None or ref is None:
        return 0
    return (ref - cur) if kind == "미발주" else (cur - ref)


def is_acked(a: MfMatAlert) -> bool:
    return a.ack_at is not None and a.ack_days is not None


def unit_label(u: MfUnit | None) -> str:
    if u is None:
        return "호기 공통"
    return f"{u.unit_order}호기" if u.unit_order else u.erp_unit_no


# ---------------------------------------------------------------- 닫기

def close_alerts(s: Session, mat_seqs: list[int], day: date) -> int:
    """그 자재들의 열린 경고를 닫고 경고 상태를 정상으로 둔다(없어진 행·입고 완료)."""
    if not mat_seqs:
        return 0
    n = 0
    for a in s.scalars(select(MfMatAlert).where(MfMatAlert.mat_seq.in_(mat_seqs), MfMatAlert.closed_at.is_(None))):
        a.closed_at = day
        n += 1
    for m in s.scalars(select(MfMat).where(MfMat.mat_seq.in_(mat_seqs))):
        m.alert_level = 0
    s.flush()
    return n


# ---------------------------------------------------------------- 계산 (7.5절)

def _want(s: Session, m: MfMat, link: MfMatLink | None, idx: TaskIndex, base: date, done_cd: str, nopo_days: int) -> dict[str, int]:
    """이 자재의 지금 경고: {경고 종류 이름: 일수}."""
    if m.is_gone or (m.need_qty is not None and (m.in_qty or 0) >= m.need_qty):
        return {}
    out: dict[str, int] = {}
    d = m.cur_due_date
    if (m.erp_delay_days or 0) > 0:
        out["납품 지연"] = int(m.erp_delay_days)
    proc = idx.get(link.proc_task_key) if link else None
    use = idx.get(link.use_task_key) if link else None
    if d is not None and use is not None and use.status_cd != done_cd and use.plan_from is not None and d > use.plan_from:
        out["제작 영향"] = (d - use.plan_from).days
    if d is not None and proc is not None and proc.status_cd != done_cd and proc.plan_to is not None and d > proc.plan_to:
        out["작업 계획 초과"] = (d - proc.plan_to).days
    if proc is not None and proc.plan_to is not None and m.stage_cd:
        stage = code_name(m.stage_cd, session=s)
        if stage in NOPO_STAGES and (proc.plan_to - base).days <= nopo_days:
            out["미발주"] = (proc.plan_to - base).days
    return out


def compute(s: Session, *, pjt_seq: int, base_date: date | None = None, mat_seqs: list[int] | None = None) -> dict:
    """프로젝트의 자재(또는 `mat_seqs`만) 경고를 계산해 열고 닫고 `alert_level`을 맞춘다. 알림은 넣지 않는다(MF-02는 09:00 추출기가 뽑는다).
    출력 `{"mats": 본 자재 수, "opened": 새로 연 경고, "closed": 닫은 경고, "updated": 값이 바뀐 경고}`."""
    base = base_date or clock.today()
    q = select(MfMat).where(MfMat.pjt_seq == pjt_seq)
    if mat_seqs is not None:
        q = q.where(MfMat.mat_seq.in_(mat_seqs or [-1]))
    mats = list(s.scalars(q))
    if not mats:
        return {"mats": 0, "opened": 0, "closed": 0, "updated": 0}
    ids = [m.mat_seq for m in mats]
    links = {x.mat_seq: x for x in s.scalars(select(MfMatLink).where(MfMatLink.mat_seq.in_(ids)))}
    idx = TaskIndex(s, [pjt_seq])
    done_cd = cd(s, "3010", "완료")
    nopo_days = int(config("MF_NOPO_WARN_DAYS", 30, session=s))
    kind_cd = {n: cd(s, "5007", n) for n in SEVERITY}
    kind_name = {v: k for k, v in kind_cd.items()}
    alerts: dict[tuple[int, str], list[MfMatAlert]] = {}
    for a in s.scalars(select(MfMatAlert).where(MfMatAlert.mat_seq.in_(ids))):
        alerts.setdefault((a.mat_seq, a.alert_kind_cd), []).append(a)
    opened = closed = updated = 0
    for m in mats:
        want = _want(s, m, links.get(m.mat_seq), idx, base, done_cd, nopo_days)
        open_now: list[MfMatAlert] = []
        for name, days in want.items():
            rows = alerts.get((m.mat_seq, kind_cd[name]), [])
            cur = next((a for a in rows if a.closed_at is None), None)
            if cur is None:
                again = next((a for a in rows if a.opened_at == base), None)  # 같은 날 닫았다 다시 잡히면 그 줄을 다시 연다(고유 키)
                if again is not None:
                    again.closed_at = None
                    cur = again
                else:
                    cur = MfMatAlert(mat_seq=m.mat_seq, alert_kind_cd=kind_cd[name], opened_at=base, cur_days=days, max_days=days)
                    s.add(cur)
                    alerts.setdefault((m.mat_seq, kind_cd[name]), []).append(cur)
                    opened += 1
            if cur.cur_days != days:
                updated += 1
            cur.cur_days = days
            cur.max_days = days if cur.max_days is None else max(cur.max_days, days)
            if cur.ack_days is not None and worse_by(name, days, cur.ack_days) > 0:
                cur.ack_days = None  # 확인한 때보다 나빠지면 확인이 풀린다
            open_now.append(cur)
        for (mseq, kcd), rows in alerts.items():
            if mseq != m.mat_seq:
                continue
            for a in rows:
                if a.closed_at is None and kind_name[kcd] not in want:
                    a.closed_at = base
                    closed += 1
        if not open_now:
            m.alert_level = 0
        elif all(is_acked(a) for a in open_now):
            m.alert_level = 9
        else:
            m.alert_level = max(SEVERITY[kind_name[a.alert_kind_cd]] for a in open_now)
    s.flush()
    return {"mats": len(mats), "opened": opened, "closed": closed, "updated": updated}


def recompute_mat(s: Session, mat_seq: int) -> None:
    """연결을 바꾼 때 그날 배치를 기다리지 않고 그 줄의 경고를 바로 다시 계산한다(5.8절 규칙 ①)."""
    m = s.get(MfMat, mat_seq)
    if m is not None:
        compute(s, pjt_seq=m.pjt_seq, base_date=clock.today(), mat_seqs=[mat_seq])


# ---------------------------------------------------------------- 확인 (05-07·05-08 `경고 확인`)

def ack(s: Session, *, mat_seq: int, memo: str | None, user_seq: int, alert_seqs: list[int] | None = None) -> dict:
    """열린 경고를 확인한다(메모 필수). `alert_seqs`를 주면 그 경고만, 아니면 그 자재의 열린 경고 모두. 권한은 부른 화면이 `can_link_mat`으로 본다."""
    text = (memo or "").strip()
    if not text:
        raise Invalid("확인 메모를 입력하십시오.")
    m = s.get(MfMat, mat_seq)
    if m is None:
        raise NotFound("자재를 찾을 수 없습니다.")
    q = select(MfMatAlert).where(MfMatAlert.mat_seq == mat_seq, MfMatAlert.closed_at.is_(None))
    if alert_seqs:
        q = q.where(MfMatAlert.alert_seq.in_(alert_seqs))
    rows = list(s.scalars(q))
    if not rows:
        raise Conflict("확인할 열린 경고가 없습니다.")
    now = clock.now()
    dept = dept_of(user_seq, session=s)
    for a in rows:
        a.ack_by, a.ack_at, a.ack_dept_seq, a.ack_memo, a.ack_days = user_seq, now, dept, text[:300], a.cur_days
    s.flush()
    compute(s, pjt_seq=m.pjt_seq, base_date=clock.today(), mat_seqs=[mat_seq])
    return {"mat_seq": mat_seq, "acked": len(rows), "alert_level": s.get(MfMat, mat_seq).alert_level}


# ---------------------------------------------------------------- MF-02 대상 추출 (7.8절, 09:00 NT.DAILY)

def extract_mat_alert(s: Session, *, base_date: date) -> list[tuple]:
    """새로 열린 경고(아직 알리지 않음) 또는 알린 값보다 7일 넘게 나빠진 경고를 PM과 연결된 조달·소요 작업 담당자에게. 확인된 경고는 알리지 않는다.
    알린 값(`notified_at`·`notified_days`)을 여기서 남긴다(예외로 추출이 되돌려지면 함께 되돌려진다). 같은 자재의 경고는 `merge_key`로 한 줄에 합친다."""
    from ..pj.models import PjProject, WbTaskAssign

    going = cd(s, "2002", "진행")
    q =(select(MfMatAlert, MfMat, PjProject).join(MfMat, MfMat.mat_seq == MfMatAlert.mat_seq).join(PjProject, PjProject.pjt_seq == MfMat.pjt_seq)
         .where(MfMatAlert.closed_at.is_(None), MfMat.is_gone.is_(False), PjProject.mgmt_status_cd == going).order_by(MfMatAlert.alert_seq))
    pairs = list(s.execute(q).all())
    if not pairs:
        return []
    idxs: dict[int, TaskIndex] = {}
    units = {u.unit_seq: u for u in s.scalars(select(MfUnit).where(MfUnit.unit_seq.in_({m.unit_seq for _, m, _ in pairs if m.unit_seq} or [-1])))}
    links = {x.mat_seq: x for x in s.scalars(select(MfMatLink).where(MfMatLink.mat_seq.in_({m.mat_seq for _, m, _ in pairs})))}
    now = clock.now()
    out: list[tuple] = []
    for a, m, p in pairs:
        name = code_name(a.alert_kind_cd, session=s)
        new = a.notified_at is None
        worse = a.notified_days is not None and worse_by(name, a.cur_days, a.notified_days) > WORSEN_NOTIFY_DAYS
        if is_acked(a) or not (new or worse):
            continue
        idx = idxs.setdefault(p.pjt_seq, TaskIndex(s, [p.pjt_seq]))
        link = links.get(m.mat_seq)
        task_keys = [k for k in ((link.proc_task_key, link.use_task_key) if link else ()) if k]
        seqs = [idx.by_key[k].task_seq for k in task_keys if k in idx.by_key]
        who = [p.pm_user_seq] + (list(s.scalars(select(WbTaskAssign.user_seq).where(WbTaskAssign.task_seq.in_(seqs)))) if seqs else [])
        recipients = list(dict.fromkeys(u for u in who if u))
        a.notified_at, a.notified_days = now, a.cur_days
        text = f"미발주: 조달 작업 계획완료까지 {a.cur_days}일" if name == "미발주" else f"{name} {a.cur_days}일"
        target = {"pjt_seq": p.pjt_seq, "ref_table": "mf_mat", "ref_seq": m.mat_seq, "task_key": task_keys[0] if task_keys else None}
        params = {"pjt_no": p.erp_pjt_no, "pjt_name": p.pjt_name, "item_name": m.item_name or m.item_no or "", "unit_text": unit_label(units.get(m.unit_seq)),
                  "alert_text": text, "pjt_seq": p.pjt_seq, "mat_seq": m.mat_seq}
        out.append((recipients, target, params, f"{a.alert_seq}:{a.cur_days}", None, f"MAT:{m.mat_seq}"))
    s.flush()
    return out
