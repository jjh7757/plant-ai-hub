"""04 이슈·리스크·댓글 처리가 같이 쓰는 작은 도우미 (`issue.py`·`risk.py`·`comment.py`·화면).

`services.py`는 이 파일을 가져오지 않는다(`services` → `issue` → `qutil` 한 방향). 다른 모듈(02·05)의 표는 읽기만 한다.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.codes import code, code_name
from plant_common.errors import Invalid, NotFound

from ..pj.models import PjProject, PjTeam, WbTask, WbTaskAssign
from ..sy.models import SyCode, SyUser
from ..sy.services import system_user

ISSUE_OPEN_NAMES = ("오픈", "진행", "조치완료", "홀드")  # 미결(4.3절): 종료·취소가 아니다
ENDED_GATE_NAMES = ("통과", "조건부통과", "스킵")  # 끝난 게이트(7.5절)
AUTO_SRC = ("WK_DELAY", "GR_DELAY", "GR_COND", "NCR")  # 자동 이슈의 원천(4.3절). 리스크 전환은 사람이 만든다


def cd(s: Session, major: str, value: str | None) -> str | None:
    """코드값·이름·약어(`ext_cd`) 어느 것이든 코드값으로. 비면 None, 없으면 `Invalid`."""
    if value is None or str(value).strip() == "":
        return None
    v = str(value).strip()
    if len(v) == 7 and v.isdigit():
        found = s.get(SyCode, v)
        if found is None or found.major_cd != major:
            raise Invalid(f"코드 {major}에 '{v}' 값이 없습니다.")
        return v
    row = s.scalars(select(SyCode.code_cd).where(SyCode.major_cd == major, (SyCode.code_name == v) | (SyCode.ext_cd == v))).first()
    if row is None:
        raise Invalid(f"코드 {major}에 '{v}' 값이 없습니다.")
    return row


def ext_of(s: Session, code_cd: str | None) -> str | None:
    """코드의 약어(`ext_cd`). 4013 `H`·`M`·`L`, 4014 `MANUAL` 등."""
    if not code_cd:
        return None
    return s.scalar(select(SyCode.ext_cd).where(SyCode.code_cd == code_cd))


def issue_label(issue_no: int) -> str:
    return f"I-{issue_no:03d}"


def risk_label(risk_no: int) -> str:
    return f"R-{risk_no:03d}"


def project(s: Session, pjt_seq: int) -> PjProject:
    p = s.get(PjProject, pjt_seq) if pjt_seq is not None else None
    if p is None:
        raise NotFound("프로젝트를 찾을 수 없습니다.")
    return p


def task_by(s: Session, *, task_seq: int | None = None, task_key: str | None = None) -> WbTask | None:
    """작업 행(`wb_task`). 둘 다 비면 None. 있는데 못 찾으면 `Invalid`."""
    if task_seq is None and not task_key:
        return None
    t = s.get(WbTask, task_seq) if task_seq is not None else s.scalars(select(WbTask).where(WbTask.task_key == task_key)).first()
    if t is None:
        raise Invalid("작업을 찾을 수 없습니다.")
    return t


def stage_of(s: Session, task: WbTask | None) -> int | None:
    """작업이 속한 STAGE(`wb_stage.stage_seq`). 작업 행에 없으면 부모를 따라 올라간다."""
    seen = 0
    while task is not None and seen < 10:
        if task.stage_seq is not None:
            return task.stage_seq
        task = s.get(WbTask, task.parent_seq) if task.parent_seq is not None else None
        seen += 1
    return None


def task_label(t: WbTask | None) -> str | None:
    """작업순서 + 작업명(5.6절 `작업` 열)."""
    if t is None:
        return None
    name = t.task_name or ""
    return f"{t.disp_id} {name}".strip() if t.disp_id is not None else name or None


def main_assignee(s: Session, task_seq: int) -> int | None:
    """작업 대표 담당자(`is_main`, 없으면 첫 담당자)."""
    rows = list(s.scalars(select(WbTaskAssign).where(WbTaskAssign.task_seq == task_seq).order_by(WbTaskAssign.is_main.desc(), WbTaskAssign.user_seq)))
    return rows[0].user_seq if rows else None


def is_assignee(s: Session, task_seq: int | None, user_seq: int) -> bool:
    return task_seq is not None and s.get(WbTaskAssign, (task_seq, user_seq)) is not None


def system_ids(s: Session) -> set[int]:
    out = set()
    for k in ("시스템", "시스템(ERP)"):
        try:
            out.add(system_user(k, session=s))
        except LookupError:
            pass
    return out


def require_team_member(s: Session, pjt_seq: int, user_seq, label: str) -> None:
    """`user_seq`가 그 프로젝트의 활성 팀원(또는 프로젝트 행에 지정된 PM·PMO)이 아니면 `Invalid`(권한 점검 8). 사람이 고르는 값에만 건다."""
    if user_seq in (None, ""):
        return
    uid = int(user_seq)
    p = s.get(PjProject, pjt_seq)
    if p is not None and uid in (p.pm_user_seq, p.pmo_user_seq):
        return
    if s.scalars(select(PjTeam.team_seq).where(PjTeam.pjt_seq == pjt_seq, PjTeam.user_seq == uid, PjTeam.is_active == True)).first() is None:  # noqa: E712
        raise Invalid(f"{label}은(는) 이 프로젝트의 팀원이어야 합니다.")


def user_name(s: Session, user_seq: int | None, *, system_label: str = "시스템") -> str | None:
    if user_seq is None:
        return system_label
    u = s.get(SyUser, user_seq)
    if u is None:
        return None
    if user_seq in system_ids(s):
        return system_label if u.login_id == "SYSTEM" else "시스템(ERP)"
    return u.user_name


def roles_of(s: Session, user_seq: int, pjt_seq: int) -> set[str]:
    """프로젝트 안의 역할 이름(01 `project_access`의 `roles`) + 프로젝트 행의 PM·PMO 지정."""
    from ..sy.access import project_access

    roles = set(project_access(s, user_seq, pjt_seq)["roles"])
    p = s.get(PjProject, pjt_seq)
    if p is not None:
        if p.pm_user_seq == user_seq:
            roles.add("PM")
        if p.pmo_user_seq == user_seq:
            roles.add("PMO")
    return roles


def gate_label(g) -> str:
    return f"{g.gate_code} {g.gate_name}"


def status_cd(s: Session, name: str) -> str:
    return code("4011", name, session=s)


def pjt_params(p: PjProject) -> dict:
    """알림 틀 값(`{pjt_no}`·`{pjt_name}`·`{pjt_seq}`)."""
    return {"pjt_no": p.erp_pjt_no, "pjt_name": p.pjt_name, "pjt_seq": p.pjt_seq}


def today_str(d: date | None) -> str:
    return d.isoformat() if d else ""


def name_of(cd_: str | None) -> str | None:
    return code_name(cd_)
