"""04 이슈 처리 (설계서 04 4.3절 상태, 7.5절 GR 블로커, 7.7절 자동 이슈의 원천과 중복 방지, 7.8절 지연일수, 5.8절 04-09의 버튼).

`services.py`의 `issue_create`·`issue_update`·`issue_close`·`issue_reopen`은 이 파일의 `create`·`update`·`close`·`reopen`을 부른다(다른 모듈이 부르는 처리).
04-09 화면과 04 안의 배치는 아래의 사람 처리(`register`·`edit`·`act`·`remove`)를 부른다. 모두 부른 쪽 트랜잭션 안에서 일하고 커밋하지 않는다.

## 상태 전이 (4.3절)

| 처리 | 전 → 후 | 누가 |
|---|---|---|
| `start` 조치 시작 | 오픈 → 진행 | 조치자, PM |
| `done` 조치완료 | 오픈·진행 → 조치완료 (조치내용·조치완료일 필수) | 조치자, PM |
| `close_issue` 종료 | 조치완료 → 종료 (PM은 오픈·진행에서도) | 제기자, PM |
| `redo` 재조치 요청 | 조치완료 → 진행 (의견 필수) | 제기자, PM |
| `cancel` 취소 | 오픈·진행 → 취소 (사유 필수, 자동 이슈는 안 됨) | 제기자, PM |
| `hold` / `release` | 오픈·진행 → 홀드(`prev_status_cd`에 기억, 사유 필수) / 홀드 → 직전 상태 | PM |
| `close`(자동 종료) | 오픈·진행 → 종료. 조치완료·홀드는 `SRC_CLEAR`만 | 원천 문서(03·05·04 안) |
| `reopen`(원천 다시 열기) | 종료 → 오픈, 취소면 새 이슈 | 원천 문서(05) |

상태를 바꿀 때마다 `is_hist`에 한 줄을 남기고, 리스크에서 전환한 이슈면 같은 트랜잭션에서 리스크 상태를 맞춘다(7.6절, `risk.py`).
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from ..pj.models import WbTask
from ..sy.services import config, dept_of, grade_level, nt_put, system_user
from . import qutil as q
from .models import GrGate, IsHist, IsIssue, RkRisk

# 사람이 고칠 수 있는 칸(5.8절). 이름은 `is_issue` 칸과 같다.
REG_FIELDS = ("type_cd", "title", "content", "task_seq", "unit_seq")  # 자동 이슈는 못 고친다(5.8절 규칙 1)
ADJ_FIELDS = ("severity_cd", "sec_grade", "data_origin")
PROC_FIELDS = ("action_user_seq", "want_date", "action_plan", "action_done_on", "action_text")
BLOCKER_FIELDS = ("is_gr_blocker", "blocker_gate_seq")
FIELD_LABEL = {
    "type_cd": "이슈 구분", "title": "제목", "content": "이슈 내용", "task_seq": "작업", "unit_seq": "호기", "severity_cd": "심각도",
    "sec_grade": "등급", "data_origin": "출처", "action_user_seq": "조치자", "want_date": "조치희망일", "action_plan": "조치계획 및 진행",
    "action_done_on": "조치완료일", "action_text": "조치내용", "is_gr_blocker": "GR 블로커", "blocker_gate_seq": "대상 게이트",
    "delay_days": "지연일수",
}
_PREFIX = re.compile(r"^\s*\[([^\]]+)\]\s*")
_DELAY_LINE = re.compile(r"(?:\n|^)\d{4}-\d{2}-\d{2} 지연 \d+일\s*$")


# ---------------------------------------------------------------- 도우미


def _st(s: Session, name: str) -> str:
    return code("4011", name, session=s)


def _closed_cds(s: Session) -> set[str]:
    return {_st(s, "종료"), _st(s, "취소")}


def _ended_gate_cds(s: Session) -> set[str]:
    return {code("4001", n, session=s) for n in q.ENDED_GATE_NAMES}


def _sev_rank(s: Session, sev_cd: str | None) -> int:
    return {"H": 3, "M": 2, "L": 1}.get(q.ext_of(s, sev_cd) or "", 0)


def _sev_by_rank(s: Session, rank: int) -> str:
    return code("4013", {3: "긴급", 2: "중요", 1: "일반"}[rank], session=s)


def is_auto(s: Session, issue: IsIssue) -> bool:
    """자동 이슈(원천이 작업 지연·게이트 지연·조건 기한경과·NCR). 화면에서 취소·구분/제목/내용 수정이 안 된다(4.3절, 5.8절 규칙 1)."""
    return q.ext_of(s, issue.src_cd) in q.AUTO_SRC


def _hist(s: Session, issue: IsIssue, action: str, frm: str | None = None, to: str | None = None, note: str | None = None,
          by: int | None = None) -> IsHist:
    """이력 한 줄. `by`가 없으면 시스템(비움)이다."""
    h = IsHist(issue_seq=issue.issue_seq, action=action, from_status_cd=frm, to_status_cd=to, note=(note or None) and note[:2000],
               acted_by=by, acted_at=clock.now())
    s.add(h)
    s.flush()
    return h


def _strip_prefix(s: Session, title: str | None) -> str:
    """앞의 `[구분]` 머리말을 뗀다(7.7절). 대괄호 안이 4012의 이름일 때만 뗀다(`[2호기] …`는 제목의 일부다)."""
    t = (title or "").strip()
    m = _PREFIX.match(t)
    if m:
        names = {c.code_name for c in s.scalars(select(q.SyCode).where(q.SyCode.major_cd == "4012"))}
        if m.group(1).strip() in names:
            t = t[m.end():].strip()
    return t[:200]


def _ncr_no(s: Session, pjt_seq: int, src_key: str | None) -> str | None:
    """원천이 NCR일 때 `ncr_seq`(src_key) → 부적합번호. 05 표를 읽는다(없으면 None)."""
    if not src_key or not str(src_key).isdigit():
        return None
    try:
        from ..mf.models import MfNcr

        return s.scalar(select(MfNcr.ncr_no).where(MfNcr.ncr_seq == int(src_key)))
    except Exception:  # 05 표가 없거나 아직 만들어지지 않은 환경
        return None


def merge_key_of(s: Session, issue: IsIssue) -> str | None:
    """원천이 NCR이면 `NCR:{부적합번호}`(7.12절·구현 안내 7절)."""
    if q.ext_of(s, issue.src_cd) != "NCR":
        return None
    return f"NCR:{_ncr_no(s, issue.pjt_seq, issue.src_key) or issue.src_key}"


def _approver_of(s: Session, g: GrGate, p) -> int | None:
    """그 게이트의 승인자(비우면 프로젝트 PMO를 그때그때 읽는다, 7.1절)."""
    return g.approver_user_seq or p.pmo_user_seq


def _notify(s: Session, rule: str, issue: IsIssue, recipients: list[int | None], *, dedup: str, extra: dict | None = None,
            importance: str | None = None, merge_key: str | None = None) -> None:
    rec = [r for r in dict.fromkeys(recipients) if r]
    if not rec:
        return
    p = q.project(s, issue.pjt_seq)
    params = {**q.pjt_params(p), "issue_label": q.issue_label(issue.issue_no), "title": issue.title,
              "want_date": q.today_str(issue.want_date), "issue_seq": issue.issue_seq, **(extra or {})}
    mk = (merge_key or merge_key_of(s, issue)) if rule in ("IS-01", "IS-02", "IS-05") else None  # NCR 이슈만 `NCR:번호`(7.12절)
    nt_put(rule, rec, {"pjt_seq": issue.pjt_seq, "ref_table": "is_issue", "ref_seq": issue.issue_seq}, params, dedup, importance,
           mk if q.ext_of(s, issue.src_cd) == "NCR" else None, session=s)


def _notify_blocker(s: Session, issue: IsIssue, gate: GrGate, merge_key: str | None = None) -> None:
    p = q.project(s, issue.pjt_seq)
    _notify(s, "IS-05", issue, [p.pm_user_seq, _approver_of(s, gate, p)], dedup=f"{issue.issue_seq}:{gate.gate_seq}",
            extra={"gate_label": q.gate_label(gate)}, merge_key=merge_key)


def _notify_severity(s: Session, issue: IsIssue, merge_key: str | None = None) -> None:
    p = q.project(s, issue.pjt_seq)
    _notify(s, "IS-02", issue, [p.pm_user_seq], dedup=str(issue.issue_seq), merge_key=merge_key)


# ---------------------------------------------------------------- 7.5 GR 블로커의 대상 게이트


def open_gates(s: Session, pjt_seq: int) -> list[GrGate]:
    """끝나지 않은(대기·진행·반려) 무효 아닌 게이트, 판정 순서대로. 04-09에서 작업 없는 이슈의 대상 게이트를 고를 때 쓴다."""
    ended = _ended_gate_cds(s)
    return [g for g in s.scalars(select(GrGate).where(GrGate.pjt_seq == pjt_seq, GrGate.is_void == False)  # noqa: E712
                                 .order_by(GrGate.gate_no, GrGate.gate_seq)) if g.status_cd not in ended]


def pick_gate(s: Session, *, pjt_seq: int, task: WbTask | None, is_ncr: bool = False, given: int | None = None) -> tuple[GrGate | None, str | None]:
    """GR 블로커가 막을 게이트(7.5절). `(게이트, 경고)` — 정할 수 없으면 `(None, 경고 문장)`.

    ① 부른 쪽이 넘긴 게이트(`given`)가 이 프로젝트의 무효 아닌 게이트면 그것(조건 기한경과가 "다음 게이트"를 직접 넘긴다).
    ② 작업의 STAGE의 게이트. 이미 끝났으면 그 뒤의 끝나지 않은 첫 게이트.
    ③ NCR은 STAGE의 게이트가 없거나 끝났으면 GR5, GR5도 끝났으면 그 뒤의 끝나지 않은 첫 게이트(작업이 없는 NCR도 GR5).
    """
    ended = _ended_gate_cds(s)
    gates = list(s.scalars(select(GrGate).where(GrGate.pjt_seq == pjt_seq, GrGate.is_void == False)  # noqa: E712
                           .order_by(GrGate.gate_no, GrGate.gate_seq)))
    if given is not None:
        g = next((x for x in gates if x.gate_seq == given), None)
        if g is not None:
            return g, None

    def first_open_after(no: int) -> GrGate | None:
        return next((x for x in gates if x.gate_no > no and x.status_cd not in ended), None)

    stage = q.stage_of(s, task) if task is not None else None
    g = next((x for x in gates if x.stage_seq == stage), None) if stage is not None else None
    if g is not None and g.status_cd not in ended:
        return g, None
    if is_ncr:
        g5 = next((x for x in gates if x.gate_code == "GR5"), None)
        if g5 is not None and g5.status_cd not in ended:
            return g5, None
        nxt = first_open_after(g5.gate_no if g5 is not None else 0)
        if nxt is not None:
            return nxt, None
        return None, "끝나지 않은 게이트가 없어 GR 블로커를 켜지 못했습니다."
    if g is None:
        if task is None:
            return None, "작업이 없어 대상 게이트를 정할 수 없습니다. 대상 게이트를 지정하십시오."
        return None, "작업이 속한 STAGE의 게이트를 찾을 수 없어 GR 블로커를 켜지 못했습니다."
    nxt = first_open_after(g.gate_no)
    if nxt is None:
        return None, "대상 게이트가 이미 끝났고 끝나지 않은 다음 게이트가 없어 GR 블로커를 켜지 못했습니다."
    return nxt, None


def _task_of(s: Session, issue: IsIssue) -> WbTask | None:
    return s.get(WbTask, issue.task_seq) if issue.task_seq is not None else None


def _set_blocker(s: Session, issue: IsIssue, on: bool, *, gate_seq: int | None = None, by: int | None = None, reason: str | None = None,
                 merge_key: str | None = None,
                 warnings: list[str] | None = None) -> bool:
    """GR 블로커를 켜거나 끈다. 바뀌었으면 True. 켤 때 대상 게이트를 정하지 못하면 켜지 않고 경고를 쌓는다. IS-05는 켜질 때 넣는다."""
    warnings = warnings if warnings is not None else []
    if on:
        g, warn = pick_gate(s, pjt_seq=issue.pjt_seq, task=_task_of(s, issue), is_ncr=q.ext_of(s, issue.src_cd) == "NCR", given=gate_seq)
        if g is None:
            warnings.append(warn or "대상 게이트를 정할 수 없습니다.")
            return False
        moved = not issue.is_gr_blocker or issue.blocker_gate_seq != g.gate_seq
        issue.is_gr_blocker, issue.blocker_gate_seq = True, g.gate_seq
        if moved:
            _hist(s, issue, "BLOCKER_ON", note=f"대상 게이트 {q.gate_label(g)}", by=by)
            _notify_blocker(s, issue, g, merge_key)
        return moved
    if issue.is_gr_blocker:
        issue.is_gr_blocker, issue.blocker_gate_seq = False, None
        _hist(s, issue, "BLOCKER_OFF", note=reason, by=by)
        return True
    return False


def _retarget_on_task_change(s: Session, issue: IsIssue, by: int | None, warnings: list[str]) -> None:
    """작업이 바뀌면 GR 블로커의 대상 게이트를 다시 정한다(7.5절)."""
    if issue.is_gr_blocker:
        g, warn = pick_gate(s, pjt_seq=issue.pjt_seq, task=_task_of(s, issue), is_ncr=q.ext_of(s, issue.src_cd) == "NCR")
        if g is None:
            warnings.append(warn or "대상 게이트를 정할 수 없어 이전 대상 게이트를 그대로 둡니다.")
        elif g.gate_seq != issue.blocker_gate_seq:
            _set_blocker(s, issue, True, gate_seq=g.gate_seq, by=by)


# ---------------------------------------------------------------- 상태 바꾸기

def _move(s: Session, issue: IsIssue, to_name: str, action: str, *, note: str | None = None, by: int | None = None) -> None:
    """상태를 바꾸고 이력을 남긴다. 리스크에서 전환한 이슈의 종료·취소는 리스크 상태를 맞춘다(7.6절)."""
    frm = issue.status_cd
    issue.status_cd = _st(s, to_name)
    s.flush()
    _hist(s, issue, action, frm, issue.status_cd, note, by)
    if to_name in ("종료", "취소"):
        from . import risk

        risk.on_issue_closed(s, issue, cancelled=(to_name == "취소"), by=by)


def find_latest(s: Session, *, src_cd: str | None, src_key: str | None, issue_seq: int | None) -> IsIssue | None:
    if issue_seq is not None:
        return s.get(IsIssue, issue_seq)
    if src_cd is None or src_key is None:
        return None
    return s.scalars(select(IsIssue).where(IsIssue.src_cd == q.cd(s, "4014", src_cd), IsIssue.src_key == str(src_key))
                     .order_by(IsIssue.issue_seq.desc())).first()


# ---------------------------------------------------------------- 7.7 이슈 생성 처리


def _refresh_open(s: Session, issue: IsIssue, *, delay_days: int | None, severity_cd: str | None, by: int | None = None,
                  touch_content: bool = False) -> bool:
    """같은 원천의 열린 이슈를 갱신한다: 지연일수, 심각도(올리기만), 내용 끝 한 줄(7.7절). 바뀐 것이 있으면 True(이력 `DELAY_UPD`)."""
    today = clock.today()
    changed: list[str] = []
    if delay_days is not None and issue.delay_days != delay_days:
        issue.delay_days = delay_days
        changed.append(f"지연 {delay_days}일")
    rank = max(_sev_rank(s, issue.severity_cd), _sev_rank(s, severity_cd))
    if delay_days is not None and q.ext_of(s, issue.src_cd) in ("WK_DELAY", "GR_DELAY") and delay_days >= config("is.delay_high_days", 14, session=s):
        rank = max(rank, 3)
    raised = False
    if rank > _sev_rank(s, issue.severity_cd):
        raised = _sev_rank(s, issue.severity_cd) < 3 <= rank
        issue.severity_cd = _sev_by_rank(s, rank)
        changed.append(f"심각도 {code_name(issue.severity_cd, session=s)}")
    if touch_content and delay_days is not None:
        line = f"{today.isoformat()} 지연 {delay_days}일"
        body = _DELAY_LINE.sub("", issue.content or "")  # 이전의 갱신 줄은 새 줄로 바꾼다(내용이 하루 한 줄씩 늘지 않게)
        new = (body + "\n" if body else "") + line
        if new != (issue.content or ""):
            issue.content = new
            changed.append("내용")
    if not changed:
        return False
    s.flush()
    _hist(s, issue, "DELAY_UPD", note=", ".join(changed), by=by)
    if raised and issue.status_cd not in _closed_cds(s):
        _notify_severity(s, issue)
    return True


def create(s: Session, *, pjt_seq: int, title: str, type_cd: str, severity_cd: str | None = None, content: str | None = None,
           task_seq: int | None = None, task_key: str | None = None, unit_seq: int | None = None, raised_by: int | None = None,
           action_user_seq: int | None = None, want_date: date | None = None, src_cd: str = "MANUAL", src_key: str | None = None,
           delay_days: int | None = None, is_gr_blocker: bool | None = None, blocker_gate_seq: int | None = None,
           sec_grade: str | None = None, data_origin: str | None = None, merge_key: str | None = None) -> dict:
    """이슈 생성 처리의 본문(`services.issue_create`). 입력·출력은 그 독스트링이 정답이다."""
    today = clock.today()
    p = q.project(s, pjt_seq)
    t = q.task_by(s, task_seq=task_seq, task_key=task_key)
    if t is not None and t.pjt_seq != pjt_seq:
        raise Invalid("다른 프로젝트의 작업입니다.")
    src = q.cd(s, "4014", src_cd or "MANUAL")
    ext = q.ext_of(s, src)
    typ = q.cd(s, "4012", type_cd)
    if typ is None:
        raise Invalid("이슈 구분을 정하십시오.")
    sev = q.cd(s, "4013", severity_cd) or code("4013", "중요", session=s)
    title = _strip_prefix(s, title)
    if not title:
        raise Invalid("제목을 넣으십시오.")
    key = None if src_key is None or str(src_key).strip() == "" else str(src_key).strip()[:50]

    # 같은 원천의 열린 이슈가 있으면 새로 만들지 않고 갱신한다(7.7절). 직접 등록·리스크 전환은 늘 새로 만든다.
    if ext not in ("MANUAL", "RISK") and key is not None:
        found = s.scalars(select(IsIssue).where(IsIssue.pjt_seq == pjt_seq, IsIssue.src_cd == src, IsIssue.src_key == key,
                                                IsIssue.is_src_open == True).order_by(IsIssue.issue_seq.desc())).first()  # noqa: E712
        if found is not None:
            _refresh_open(s, found, delay_days=delay_days, severity_cd=q.cd(s, "4013", severity_cd), by=None, touch_content=True)
            return {"issue_seq": found.issue_seq, "issue_no": found.issue_no, "created": 0, "warnings": []}

    sysu = system_user("시스템", session=s)
    raised = raised_by or sysu
    human = raised not in q.system_ids(s)
    action_user = action_user_seq or (q.main_assignee(s, t.task_seq) if t is not None else None) or p.pm_user_seq
    want = want_date or today + timedelta(days=int(config("is.want_days", 7, session=s)))
    unit = t.unit_seq if (t is not None and t.unit_seq is not None) else unit_seq
    if ext in ("WK_DELAY", "GR_DELAY") and delay_days is not None and delay_days >= config("is.delay_high_days", 14, session=s):
        sev = _sev_by_rank(s, max(_sev_rank(s, sev), 3))
    grade = q.cd(s, "1008", sec_grade)
    if grade is None or grade_level(grade, session=s) < grade_level(p.sec_grade_cd, session=s):
        grade = p.sec_grade_cd  # 프로젝트 값 이상(7.10절)
    origin = q.cd(s, "1009", data_origin) or p.data_origin_cd
    issue_no = (s.scalar(select(func.max(IsIssue.issue_no)).where(IsIssue.pjt_seq == pjt_seq)) or 0) + 1
    issue = IsIssue(
        pjt_seq=pjt_seq, issue_no=issue_no, task_seq=t.task_seq if t is not None else None, unit_seq=unit, type_cd=typ, severity_cd=sev,
        title=title, content=content or "", raised_by=raised, raised_on=today, act_dept_seq=dept_of(raised, today, session=s) if human else None,
        status_cd=_st(s, "오픈"), action_user_seq=action_user, want_date=want, src_cd=src, src_key=key,
        is_src_open=ext not in ("MANUAL", "RISK"), delay_days=delay_days if delay_days is not None else 0, is_gr_blocker=False, sec_grade=grade, data_origin=origin,
        created_by=raised if human else None)
    s.add(issue)
    s.flush()
    warnings: list[str] = []
    _hist(s, issue, "CREATE", to=issue.status_cd, note=None, by=raised if human else None)
    # 원천이 NCR이면 부른 쪽이 `merge_key`를 비워도 `NCR:{부적합번호}`로 채운다(구현 안내 7절). 알림 합치기에만 쓴다(저장하지 않는다)
    mk = (merge_key or merge_key_of(s, issue)) if ext == "NCR" else None
    if is_gr_blocker:
        _set_blocker(s, issue, True, gate_seq=blocker_gate_seq, by=raised if human else None, merge_key=mk, warnings=warnings)
    if action_user and not (human and action_user == raised):  # 자기 자신을 조치자로 두면 알리지 않는다
        _notify(s, "IS-01", issue, [action_user], dedup=f"{issue.issue_seq}:{action_user}", merge_key=mk)
    if _sev_rank(s, issue.severity_cd) == 3:
        _notify_severity(s, issue, mk)
    return {"issue_seq": issue.issue_seq, "issue_no": issue.issue_no, "created": 1, "warnings": warnings}


# ---------------------------------------------------------------- 7.7 이슈 고치기·종료·다시 열기 (원천 문서가 부른다)


def update(s: Session, *, src_cd: str | None = None, src_key: str | None = None, issue_seq: int | None = None,
           changes: dict[str, Any] | None = None, acted_by: int | None = None) -> dict:
    """이슈 고치기 처리의 본문. 같은 원천의 가장 최근 이슈에 넘어온 칸만 바꾼다. 종료·취소된 이슈는 고치지 않는다(`closed = True`)."""
    issue = find_latest(s, src_cd=src_cd, src_key=src_key, issue_seq=issue_seq)
    if issue is None:
        return {"issue_seq": None, "changed": [], "closed": False, "warnings": []}
    if issue.status_cd in _closed_cds(s):
        return {"issue_seq": issue.issue_seq, "changed": [], "closed": True, "warnings": []}
    ch = dict(changes or {})
    changed: list[str] = []
    warnings: list[str] = []
    old_action, old_sev = issue.action_user_seq, issue.severity_cd
    if "title" in ch and ch["title"] is not None:
        v = _strip_prefix(s, ch["title"])
        if v and v != issue.title:
            issue.title = v
            changed.append("title")
    for f in ("content", "want_date", "delay_days"):
        if f in ch and ch[f] != getattr(issue, f):
            setattr(issue, f, ch[f])
            changed.append(f)
    if "severity_cd" in ch and ch["severity_cd"]:
        v = q.cd(s, "4013", ch["severity_cd"])
        if v != issue.severity_cd:
            issue.severity_cd = v  # 원천 문서가 넘기면 내릴 수도 있다(7.7절)
            changed.append("severity_cd")
    if "action_user_seq" in ch and ch["action_user_seq"] and ch["action_user_seq"] != issue.action_user_seq:
        issue.action_user_seq = ch["action_user_seq"]
        changed.append("action_user_seq")
    task_changed = False
    if "task_seq" in ch and ch["task_seq"] != issue.task_seq:
        t = q.task_by(s, task_seq=ch["task_seq"])
        if t is not None and t.pjt_seq != issue.pjt_seq:
            raise Invalid("다른 프로젝트의 작업입니다.")
        issue.task_seq = t.task_seq if t is not None else None
        issue.unit_seq = t.unit_seq if t is not None else issue.unit_seq
        changed.append("task_seq")
        task_changed = True
    if "unit_seq" in ch and "task_seq" not in ch and ch["unit_seq"] != issue.unit_seq:
        issue.unit_seq = ch["unit_seq"]
        changed.append("unit_seq")
    s.flush()
    if "is_gr_blocker" in ch and bool(ch["is_gr_blocker"]) != bool(issue.is_gr_blocker):
        if _set_blocker(s, issue, bool(ch["is_gr_blocker"]), gate_seq=ch.get("blocker_gate_seq"), by=acted_by,
                        reason="원천 문서가 끔", warnings=warnings):
            changed.append("is_gr_blocker")
    elif task_changed:
        before = issue.blocker_gate_seq
        _retarget_on_task_change(s, issue, acted_by, warnings)
        if issue.blocker_gate_seq != before:
            changed.append("blocker_gate_seq")
    if changed:
        _hist(s, issue, "SRC_UPDATE", note=", ".join(FIELD_LABEL.get(c, c) for c in changed), by=acted_by)
        if "action_user_seq" in changed and issue.action_user_seq != old_action:
            _notify(s, "IS-01", issue, [issue.action_user_seq], dedup=f"{issue.issue_seq}:{issue.action_user_seq}")
        if "severity_cd" in changed and _sev_rank(s, issue.severity_cd) == 3 and _sev_rank(s, old_sev) < 3:
            _notify_severity(s, issue)
    return {"issue_seq": issue.issue_seq, "changed": changed, "closed": False, "warnings": warnings}


def close(s: Session, *, src_cd: str | None = None, src_key: str | None = None, issue_seq: int | None = None, reason: str = "",
          acted_by: int | None = None) -> list[dict]:
    """이슈 종료 처리의 본문. 원천이 풀렸다: `is_src_open = 0`으로 두고, 오픈·진행이면 `종료`(`AUTO_CLOSE`), 조치완료·홀드면 `SRC_CLEAR`만,
    종료·취소면 원천 열림만 끈다."""
    if issue_seq is not None:
        found = [i for i in [s.get(IsIssue, issue_seq)] if i is not None]
    elif src_cd is not None and src_key is not None:
        found = list(s.scalars(select(IsIssue).where(IsIssue.src_cd == q.cd(s, "4014", src_cd), IsIssue.src_key == str(src_key),
                                                     IsIssue.is_src_open == True).order_by(IsIssue.issue_seq)))  # noqa: E712
    else:
        found = []
    out = []
    working = {_st(s, "오픈"), _st(s, "진행")}
    done_or_hold = {_st(s, "조치완료"), _st(s, "홀드")}
    for issue in found:
        issue.is_src_open = False
        if issue.status_cd in working:
            issue.closed_on, issue.close_reason = clock.today(), (reason or None) and reason[:1000]
            _move(s, issue, "종료", "AUTO_CLOSE", note=reason, by=acted_by)
            out.append({"issue_seq": issue.issue_seq, "result": "종료함"})
        elif issue.status_cd in done_or_hold:
            s.flush()
            _hist(s, issue, "SRC_CLEAR", issue.status_cd, issue.status_cd, reason, acted_by)
            out.append({"issue_seq": issue.issue_seq, "result": "원천 해소만"})
        else:
            s.flush()
            out.append({"issue_seq": issue.issue_seq, "result": "이미 닫힘"})
    return out


def reopen(s: Session, *, src_cd: str, src_key: str, reason: str = "", acted_by: int | None = None) -> dict:
    """이슈 다시 열기 처리의 본문. 같은 원천의 가장 최근 이슈를 `is_src_open = 1`로, 종료면 `오픈`으로(`SRC_REOPEN`).
    취소된 이슈면 다시 열지 않고 같은 내용으로 새 이슈를 만든다."""
    issue = find_latest(s, src_cd=src_cd, src_key=src_key, issue_seq=None)
    if issue is None:
        return {"issue_seq": None, "reopened": False, "created_new": False}
    if issue.status_cd == _st(s, "취소"):
        issue.is_src_open = False  # 취소된 이슈는 더 이상 이 원천의 열린 이슈가 아니다(새 이슈가 같은 원천으로 만들어져야 한다)
        r = create(s, pjt_seq=issue.pjt_seq, title=issue.title, type_cd=issue.type_cd, severity_cd=issue.severity_cd, content=issue.content,
                   task_seq=issue.task_seq, unit_seq=issue.unit_seq, raised_by=issue.raised_by, action_user_seq=issue.action_user_seq,
                   src_cd=issue.src_cd, src_key=issue.src_key, is_gr_blocker=issue.is_gr_blocker,
                   blocker_gate_seq=issue.blocker_gate_seq if issue.is_gr_blocker else None, sec_grade=issue.sec_grade,
                   data_origin=issue.data_origin)
        return {"issue_seq": r["issue_seq"], "reopened": False, "created_new": True}
    changed = not issue.is_src_open
    issue.is_src_open = True
    frm = issue.status_cd
    if issue.status_cd == _st(s, "종료"):
        issue.closed_on = issue.close_reason = None
        issue.status_cd = _st(s, "오픈")
        changed = True
    s.flush()
    if changed:
        _hist(s, issue, "SRC_REOPEN", frm, issue.status_cd, reason, acted_by)
    return {"issue_seq": issue.issue_seq, "reopened": changed, "created_new": False}


# ---------------------------------------------------------------- 사람이 하는 처리 (04-09)


def _perm(s: Session, issue: IsIssue, user_seq: int) -> dict:
    roles = q.roles_of(s, user_seq, issue.pjt_seq)
    return {"pm": "PM" in roles, "pmo": "PMO" in roles, "raiser": issue.raised_by == user_seq, "actor": issue.action_user_seq == user_seq,
            "partner": roles == {"협력업체"}}


def can_actions(s: Session, issue: IsIssue, user_seq: int) -> list[str]:
    """사용자가 이 이슈에서 할 수 있는 버튼(5.8절 버튼 표). 화면이 이 목록으로 버튼을 보인다. 실행할 때 서버가 다시 검사한다."""
    pm = _perm(s, issue, user_seq)
    st = code_name(issue.status_cd, session=s)
    auto = is_auto(s, issue)
    out: list[str] = []
    if st not in ("종료", "취소") and (pm["pm"] or pm["pmo"] or (pm["raiser"] and st == "오픈") or pm["actor"]):
        out.append("save")
    if st == "오픈" and (pm["actor"] or pm["pm"]):
        out.append("start")
    if st in ("오픈", "진행") and (pm["actor"] or pm["pm"]):
        out.append("done")
    if (st == "조치완료" and (pm["raiser"] or pm["pm"])) or (st in ("오픈", "진행") and pm["pm"]):
        out.append("close")
    if st == "조치완료" and (pm["raiser"] or pm["pm"]):
        out.append("redo")
    if st in ("오픈", "진행") and not auto and (pm["raiser"] or pm["pm"]):
        out.append("cancel")
    if st in ("오픈", "진행") and pm["pm"]:
        out.append("hold")
    if st == "홀드" and pm["pm"]:
        out.append("release")
    if st == "오픈" and not auto and (pm["raiser"] or pm["pm"]) and _only_created(s, issue):
        out.append("delete")
    return out


def _only_created(s: Session, issue: IsIssue) -> bool:
    return not s.scalars(select(IsHist.hist_seq).where(IsHist.issue_seq == issue.issue_seq, IsHist.action != "CREATE")).first()


def _load(s: Session, issue_seq: int) -> IsIssue:
    issue = s.get(IsIssue, issue_seq)
    if issue is None:
        raise NotFound("이슈를 찾을 수 없습니다.")
    return issue


def register(s: Session, *, user_seq: int, pjt_seq: int, values: dict) -> dict:
    """[이슈 등록](5.8절): 사람이 만든다(원천 `직접 등록`). 협력업체는 자기 담당 작업의 이슈만(8.3절). GR 블로커는 PM·PMO만 켠다.

    `values` 키: `type_cd`, `severity_cd`, `title`, `content`, `task_seq`, `unit_seq`, `action_user_seq`, `want_date`, `sec_grade`, `data_origin`,
    `is_gr_blocker`, `blocker_gate_seq`. 출력은 `create`와 같다.
    """
    roles = q.roles_of(s, user_seq, pjt_seq)
    if roles == {"협력업체"} and not q.is_assignee(s, values.get("task_seq"), user_seq):
        raise Forbidden("협력업체는 자기가 담당한 작업의 이슈만 등록할 수 있습니다.")
    if values.get("is_gr_blocker") and not ({"PM", "PMO"} & roles):
        raise Forbidden("GR 블로커는 PM·PMO만 지정할 수 있습니다.")
    for f in ("type_cd", "title", "content"):
        if values.get(f) in (None, ""):
            raise Invalid(f"{FIELD_LABEL[f]}은(는) 필수 항목입니다.")
    q.require_team_member(s, pjt_seq, values.get("action_user_seq"), "조치자")  # 5.8절 "조치자: 프로젝트 팀원"(권한 점검 8)
    # 조치자·조치희망일을 비우면 기본값(작업 담당자 → PM, 등록일 + `is.want_days`)을 쓴다(5.8절)
    return create(s, pjt_seq=pjt_seq, title=values["title"], type_cd=values["type_cd"], severity_cd=values.get("severity_cd"),
                  content=values.get("content"), task_seq=values.get("task_seq"), unit_seq=values.get("unit_seq"), raised_by=user_seq,
                  action_user_seq=values.get("action_user_seq"), want_date=values.get("want_date"), src_cd="MANUAL",
                  is_gr_blocker=bool(values.get("is_gr_blocker")), blocker_gate_seq=values.get("blocker_gate_seq"),
                  sec_grade=values.get("sec_grade"), data_origin=values.get("data_origin"))


def _norm(v: Any) -> Any:
    return None if v is None or (isinstance(v, str) and v.strip() == "") else (v.strip() if isinstance(v, str) else v)


def edit(s: Session, *, issue_seq: int, user_seq: int, values: dict, blocker_off_reason: str | None = None) -> dict:
    """[저장](5.8절). 바뀐 칸만 판정한다: 등록 칸(구분·제목·내용·작업·호기)은 제기자(오픈일 때)·PM이고 자동 이슈는 못 고친다, 심각도·등급·출처는
    제기자·PM, 처리 칸(조치자·조치희망일·조치계획·조치내용·조치완료일)은 조치자도, GR 블로커는 PM·PMO만(끌 때 사유 필수 `BLOCKER_OFF`).
    조치계획을 처음 저장하면 오픈 → 진행. 조치자가 바뀌면 IS-01, 심각도가 H가 되면 IS-02, 블로커가 켜지면 IS-05.
    """
    issue = _load(s, issue_seq)
    st = code_name(issue.status_cd, session=s)
    if st in ("종료", "취소"):
        raise Conflict("종료·취소된 이슈는 고칠 수 없습니다.")
    pm = _perm(s, issue, user_seq)
    full = pm["pm"] or (pm["raiser"] and st == "오픈")
    proc = full or pm["actor"]
    if not (full or pm["actor"] or pm["pmo"]):  # PMO는 GR 블로커만 고칠 수 있다(아래 칸별 검사)
        raise Forbidden("이 이슈를 고칠 권한이 없습니다.")
    auto = is_auto(s, issue)
    diff: dict[str, Any] = {}
    for f in REG_FIELDS + ADJ_FIELDS + PROC_FIELDS + BLOCKER_FIELDS:
        if f not in values:
            continue
        new, old = _norm(values[f]), _norm(getattr(issue, f))
        if f == "is_gr_blocker":
            new, old = bool(values[f]), bool(issue.is_gr_blocker)
        if new != old:
            diff[f] = values[f]
    for f in diff:
        if f in REG_FIELDS and auto:
            raise Conflict(f"자동 이슈는 {FIELD_LABEL[f]}을(를) 고칠 수 없습니다. 원천 문서에서 바뀝니다.")
        if (f in REG_FIELDS or f in ADJ_FIELDS) and not full:
            raise Forbidden(f"{FIELD_LABEL[f]}을(를) 고칠 권한이 없습니다.")
        if f in PROC_FIELDS and not proc:
            raise Forbidden(f"{FIELD_LABEL[f]}을(를) 고칠 권한이 없습니다.")
        if f in BLOCKER_FIELDS and not (pm["pm"] or pm["pmo"]):
            raise Forbidden("GR 블로커는 PM·PMO만 고칠 수 있습니다.")
    if "action_user_seq" in diff and diff["action_user_seq"] in (None, ""):
        raise Invalid("조치자를 정하십시오.")
    if "action_user_seq" in diff:  # 바뀐 값만 대조한다(5.8절 "조치자: 프로젝트 팀원", 권한 점검 8)
        q.require_team_member(s, issue.pjt_seq, diff["action_user_seq"], "조치자")
    if "want_date" in diff and diff["want_date"] in (None, ""):
        raise Invalid("조치희망일을 정하십시오.")
    for f, label in (("title", "제목"), ("content", "이슈 내용")):
        if f in diff and _norm(diff[f]) is None:
            raise Invalid(f"{label}은(는) 필수 항목입니다.")
    if "type_cd" in diff:
        diff["type_cd"] = q.cd(s, "4012", diff["type_cd"])
    if "severity_cd" in diff:
        diff["severity_cd"] = q.cd(s, "4013", diff["severity_cd"])
    if "sec_grade" in diff:
        new = q.cd(s, "1008", diff["sec_grade"])
        if grade_level(new, session=s) < grade_level(issue.sec_grade, session=s):
            raise Invalid("등급은 낮출 수 없습니다.")
        diff["sec_grade"] = new
    if "data_origin" in diff:
        diff["data_origin"] = q.cd(s, "1009", diff["data_origin"])
    if "is_gr_blocker" in diff and not diff["is_gr_blocker"]:
        if not (blocker_off_reason or "").strip():
            raise Invalid("GR 블로커를 끄려면 사유를 넣으십시오.")
    if "title" in diff:
        diff["title"] = _strip_prefix(s, diff["title"])
    old_action, old_sev = issue.action_user_seq, issue.severity_cd
    warnings: list[str] = []
    changed: list[str] = []
    task_changed = False
    for f in ("type_cd", "title", "content", "severity_cd", "sec_grade", "data_origin", "want_date", "action_plan", "action_done_on", "action_text",
              "action_user_seq"):
        if f in diff:
            setattr(issue, f, _norm(diff[f]) if f not in ("title", "content") else diff[f])
            changed.append(f)
    if "task_seq" in diff:
        t = q.task_by(s, task_seq=_norm(diff["task_seq"]))
        if t is not None and t.pjt_seq != issue.pjt_seq:
            raise Invalid("다른 프로젝트의 작업입니다.")
        issue.task_seq = t.task_seq if t is not None else None
        issue.unit_seq = t.unit_seq if (t is not None and t.unit_seq is not None) else _norm(values.get("unit_seq", issue.unit_seq))
        changed.append("task_seq")
        task_changed = True
    elif "unit_seq" in diff:
        if issue.task_seq is not None:
            raise Invalid("작업이 있으면 호기는 작업의 호기입니다.")
        issue.unit_seq = _norm(diff["unit_seq"])
        changed.append("unit_seq")
    s.flush()
    if "is_gr_blocker" in diff:
        if _set_blocker(s, issue, bool(diff["is_gr_blocker"]), gate_seq=_norm(values.get("blocker_gate_seq")), by=user_seq,
                        reason=blocker_off_reason, warnings=warnings):
            changed.append("is_gr_blocker")
    elif "blocker_gate_seq" in diff and issue.is_gr_blocker:
        if _set_blocker(s, issue, True, gate_seq=_norm(diff["blocker_gate_seq"]), by=user_seq, warnings=warnings):
            changed.append("blocker_gate_seq")
    elif task_changed:
        before = issue.blocker_gate_seq
        _retarget_on_task_change(s, issue, user_seq, warnings)
        if issue.blocker_gate_seq != before:
            changed.append("blocker_gate_seq")
    non_blocker = [c for c in changed if c not in BLOCKER_FIELDS]
    if non_blocker:
        _hist(s, issue, "UPDATE", note=", ".join(FIELD_LABEL.get(c, c) for c in non_blocker), by=user_seq)
    if "action_user_seq" in changed and issue.action_user_seq != old_action:
        _hist(s, issue, "ASSIGN", note=f"{q.user_name(s, old_action)} → {q.user_name(s, issue.action_user_seq)}", by=user_seq)
        if issue.action_user_seq != user_seq:
            _notify(s, "IS-01", issue, [issue.action_user_seq], dedup=f"{issue.issue_seq}:{issue.action_user_seq}")
    if "severity_cd" in changed and _sev_rank(s, issue.severity_cd) == 3 and _sev_rank(s, old_sev) < 3:
        _notify_severity(s, issue)
    if st == "오픈" and "action_plan" in changed and _norm(issue.action_plan) is not None:
        _move(s, issue, "진행", "START", note="조치계획 저장", by=user_seq)
    return {"issue_seq": issue.issue_seq, "changed": changed, "warnings": warnings}


def act(s: Session, *, issue_seq: int, action: str, user_seq: int, params: dict | None = None) -> dict:
    """상태 버튼(5.8절): `start`·`done`·`close`·`redo`·`cancel`·`hold`·`release`. 권한·상태·필수 값은 여기서 검사한다. 출력 `{issue_seq, status_cd}`."""
    params = params or {}
    issue = _load(s, issue_seq)
    if action not in ("start", "done", "close", "redo", "cancel", "hold", "release"):
        raise NotFound("없는 처리입니다.")
    st = code_name(issue.status_cd, session=s)
    allowed = can_actions(s, issue, user_seq)
    if action not in allowed:
        who_ok = {"start": "조치자·PM", "done": "조치자·PM", "close": "제기자·PM", "redo": "제기자·PM", "cancel": "제기자·PM", "hold": "PM", "release": "PM"}[action]
        valid_state = {"start": ("오픈",), "done": ("오픈", "진행"), "close": ("조치완료", "오픈", "진행"), "redo": ("조치완료",),
                       "cancel": ("오픈", "진행"), "hold": ("오픈", "진행"), "release": ("홀드",)}[action]
        label = {"start": "조치 시작", "done": "조치완료", "close": "종료", "redo": "재조치 요청", "cancel": "취소", "hold": "홀드", "release": "홀드 해제"}[action]
        if st not in valid_state:
            raise Conflict(f"'{st}' 상태에서는 {label}을(를) 할 수 없습니다.")
        if action == "cancel" and is_auto(s, issue):
            raise Conflict("자동 이슈는 취소할 수 없습니다. 원천이 풀리면 자동으로 종료됩니다.")
        raise Forbidden(f"{label}은(는) {who_ok}만 할 수 있습니다.")
    note = (params.get("reason") or params.get("opinion") or "").strip() or None
    if action == "start":
        _move(s, issue, "진행", "START", by=user_seq)
    elif action == "done":
        text, done_on = _norm(params.get("action_text")), params.get("action_done_on")
        if not text:
            raise Invalid("조치내용을 넣으십시오.")
        if not done_on:
            raise Invalid("조치완료일을 넣으십시오.")
        issue.action_text, issue.action_done_on = text, done_on
        issue.action_dept_seq = dept_of(issue.action_user_seq, done_on, session=s) if issue.action_user_seq else None
        _move(s, issue, "조치완료", "DONE", note=text, by=user_seq)
        n = s.scalar(select(func.count()).select_from(IsHist).where(IsHist.issue_seq == issue.issue_seq, IsHist.action == "DONE")) or 1
        p = q.project(s, issue.pjt_seq)
        to = issue.raised_by if issue.raised_by not in q.system_ids(s) else p.pm_user_seq  # 시스템 이슈면 PM
        _notify(s, "IS-04", issue, [to], dedup=f"{issue.issue_seq}:{n}")
    elif action == "close":
        issue.closed_on, issue.close_reason = clock.today(), note
        _move(s, issue, "종료", "CLOSE", note=note, by=user_seq)
    elif action == "redo":
        if not note:
            raise Invalid("재조치 요청은 의견을 넣으십시오.")
        issue.action_done_on = issue.action_dept_seq = None
        _move(s, issue, "진행", "REOPEN", note=note, by=user_seq)
    elif action == "cancel":
        if not note:
            raise Invalid("취소는 사유를 넣으십시오.")
        issue.closed_on, issue.close_reason = clock.today(), note[:1000]
        issue.is_src_open = False
        _move(s, issue, "취소", "CANCEL", note=note, by=user_seq)
    elif action == "hold":
        if not note:
            raise Invalid("홀드는 사유를 넣으십시오.")
        issue.prev_status_cd = issue.status_cd
        _move(s, issue, "홀드", "HOLD", note=note, by=user_seq)
    elif action == "release":
        back = issue.prev_status_cd or _st(s, "오픈")
        issue.prev_status_cd = None
        _move(s, issue, code_name(back, session=s) or "오픈", "RELEASE", note=note, by=user_seq)
    return {"issue_seq": issue.issue_seq, "status_cd": issue.status_cd}


def remove(s: Session, *, issue_seq: int, user_seq: int) -> None:
    """[삭제](5.8절): 오픈이고 처리 이력이 등록뿐이며 자동 이슈가 아닌 이슈를 제기자·PM이 지운다. 리스크에서 전환한 이슈는 지울 수 없다(취소한다)."""
    issue = _load(s, issue_seq)
    if "delete" not in can_actions(s, issue, user_seq):
        if issue.status_cd != _st(s, "오픈") or not _only_created(s, issue):
            raise Conflict("처리가 시작된 이슈는 삭제할 수 없습니다. 취소하십시오.")
        if is_auto(s, issue):
            raise Conflict("자동 이슈는 삭제할 수 없습니다.")
        raise Forbidden("이 이슈를 삭제할 권한이 없습니다.")
    if s.scalars(select(RkRisk.risk_seq).where(RkRisk.issue_seq == issue.issue_seq)).first() is not None:
        raise Conflict("리스크에서 전환한 이슈는 삭제할 수 없습니다. 취소하십시오.")
    for h in s.scalars(select(IsHist).where(IsHist.issue_seq == issue.issue_seq)):
        s.delete(h)
    s.flush()
    s.delete(issue)
    s.flush()


# ---------------------------------------------------------------- 7.8 지연일수


def other_delay(issue: IsIssue, today: date, open_cds: set[str]) -> int:
    """그 밖의 이슈(직접 등록·리스크 전환·NCR·조건 기한경과): 상태가 오픈·진행·홀드이고 오늘 > 조치희망일이면 오늘 − 조치희망일, 아니면 0."""
    if issue.status_cd in open_cds and issue.want_date is not None and today > issue.want_date:
        return (today - issue.want_date).days
    return 0


def delays_for_display(s: Session, issues: list[IsIssue], today: date | None = None) -> dict[int, int]:
    """목록·상세의 `지연일수`(7.8절): 원천이 작업 지연이고 열려 있으면 03 `wk_task_state.delay_days`를 그대로, 그 밖에는 저장된 값."""
    today = today or clock.today()
    out = {i.issue_seq: i.delay_days or 0 for i in issues}
    live = [i for i in issues if q.ext_of(s, i.src_cd) == "WK_DELAY" and i.is_src_open and i.src_key and str(i.src_key).isdigit()]
    if live:
        for seq, d in wk_delay_days(s, [int(i.src_key) for i in live]).items():
            for i in live:
                if int(i.src_key) == seq:
                    out[i.issue_seq] = d
    return out


def wk_delay_days(s: Session, task_seqs: list[int]) -> dict[int, int]:
    """03 `wk_task_state.delay_days`(읽기). 03 표가 없으면 빈 딕셔너리."""
    if not task_seqs:
        return {}
    try:
        from ..wk.models import WkTaskState

        return {r[0]: int(r[1] or 0) for r in s.execute(select(WkTaskState.task_seq, WkTaskState.delay_days).where(WkTaskState.task_seq.in_(task_seqs)))}
    except Exception:
        return {}
