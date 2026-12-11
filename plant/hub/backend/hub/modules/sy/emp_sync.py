"""사원 동기화 `SY.EMP.SYNC` (AI 01 2.1절, 02 2.5절): ERP IF-AI-03으로 사원을 받아 허브 사용자 원장을 맞춘다.

| ERP 재직구분 | 허브 |
|---|---|
| 재직 | 사용자가 없으면 만든다(사용자 ID = 사번, 상태 사용). 설정 링크를 ERP에 등록된 메일로 보낸다. 내부사원은 `EMP`, 외부사원은 `EXT` |
| 재직(동기화가 중지시켰던 사용자) | 다시 사용(복직) |
| 휴직·퇴직·읽지 못함 | 중지. 세션·열린 대화·위임 토큰을 끊는다 |

- 보내는 계정은 계정 ID `hub-to-erp`로 고른다(`find_account`, 01 5.3절·AI 00 4절).
- 기본은 지난번에 받은 가장 늦은 `changed_at`(ERP 시계) 이후만 받는다(`SY_EMP_SYNC_MARK`). `full=True`면 전체.
- `IT-OPS`는 동기화가 자동으로 정하지 않는다. 시연 seed가 환경설정 `SY_ITOPS_EMP_NOS`(서동민 120015)에 넣은 사번만
  사용자를 처음 만들 때 넣는다. 그 밖은 IT-OPS가 사용자·그룹 화면(H11, 다음 단계)에서 지정한다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code_name, code_or_none
from plant_common.integration.ai_read import parse_time
from plant_common.settings import env_value

from ..tl import peers
from .models import SyEnv, SyEmp, SyUser
from .services import (
    EMP, EXT, IT_OPS, ST_ACTIVE, ST_STOPPED, add_member, issue_setup_link, remove_member, revoke_sessions, status_code,
    status_name, user_by_emp,
)

ACCOUNT = "hub-to-erp"
PATH = "/if/v1/erp/ai/employees"
MARK_KEY = "SY_EMP_SYNC_MARK"
MAX_PAGES = 200


class SyncFailed(Exception):
    pass


@dataclass
class SyncSummary:
    received: int = 0
    created: int = 0
    updated: int = 0
    stopped: int = 0
    restored: int = 0
    links_sent: int = 0
    warnings: list[str] = field(default_factory=list)

    def text(self) -> str:
        return (f"받음 {self.received}, 새 사용자 {self.created}, 고침 {self.updated}, 중지 {self.stopped}, "
                f"복직 {self.restored}, 설정 링크 {self.links_sent}")


def _itops_emp_nos(s: Session) -> set[str]:
    raw = env_value("SY_ITOPS_EMP_NOS", "", session=s) or ""
    return {x.strip() for x in raw.replace(";", ",").split(",") if x.strip()}


def _set_mark(s: Session, value: datetime) -> None:
    row = s.scalars(select(SyEnv).where(SyEnv.env_key == MARK_KEY)).first()
    if row is None:
        row = SyEnv(env_key=MARK_KEY, env_name="사원 동기화 기준 시각(ERP changed_at)", value_type="text")
        s.add(row)
    row.env_value = value.isoformat()


def stop_user(s: Session, u: SyUser, *, by_sync: bool) -> None:
    """사용자를 중지하고 세션·열린 대화·위임 토큰을 끊는다(01 2.1절)."""
    from ..ag.services import end_user_conversations

    u.login_status = status_code(ST_STOPPED, s)
    u.stopped_by_sync = by_sync
    revoke_sessions(s, u.user_seq, kind="강제")
    end_user_conversations(s, u.user_seq, kind="중지")


def apply_row(s: Session, row: dict[str, Any], summary: SyncSummary, itops: set[str]) -> None:
    emp_no = str(row.get("emp_no") or "").strip()
    if not emp_no:
        summary.warnings.append("사번 없는 행을 건너뛰었습니다.")
        return
    e = s.get(SyEmp, emp_no)
    fresh = e is None
    if fresh:
        e = SyEmp(emp_no=emp_no, emp_name=str(row.get("emp_name") or emp_no)[:50])
        s.add(e)
    e.emp_name = str(row.get("emp_name") or e.emp_name)[:50]
    e.dept_cd = row.get("dept_cd")
    e.dept_name = row.get("dept_name")
    e.employ_type = row.get("employ_type")
    e.emp_kind = code_or_none("2001", row.get("emp_kind"), session=s)
    e.work_status = code_or_none("2003", row.get("work_status"), session=s)  # 모르는 이름은 비움 → 재직이 아니다(닫힌 쪽)
    e.email = row.get("email") or None
    try:
        e.src_changed_at = parse_time(row.get("changed_at"), "changed_at")
    except Exception:  # noqa: BLE001
        e.src_changed_at = None
    e.synced_at = clock.now()
    s.flush()
    active = code_name(e.work_status) == "재직"
    ext = code_name(e.emp_kind) == "외부사원"
    u = user_by_emp(s, emp_no)
    if active:
        if u is None:
            u = SyUser(user_id=emp_no, emp_no=emp_no, login_status=status_code(ST_ACTIVE, s), fail_count=0)
            s.add(u)
            s.flush()
            summary.created += 1
            if emp_no in itops:
                add_member(s, u.user_seq, IT_OPS)
            if issue_setup_link(s, u):
                summary.links_sent += 1
            else:
                summary.warnings.append(f"{emp_no}: ERP에 메일이 없어 설정 링크를 보내지 못했습니다.")
        elif status_name(u) == ST_STOPPED and u.stopped_by_sync:
            u.login_status = status_code(ST_ACTIVE, s)
            u.stopped_by_sync = False
            summary.restored += 1
        elif not fresh:
            summary.updated += 1
        add_member(s, u.user_seq, EXT if ext else EMP, auto=True)
        remove_member(s, u.user_seq, EMP if ext else EXT, only_auto=True)
    elif u is not None and status_name(u) != ST_STOPPED:
        stop_user(s, u, by_sync=True)
        summary.stopped += 1
    elif not fresh:
        summary.updated += 1


def sync_employees(s: Session, *, full: bool = False) -> SyncSummary:
    summary = SyncSummary()
    mark = None if full else env_value(MARK_KEY, None, session=s)
    itops = _itops_emp_nos(s)
    newest: datetime | None = None
    page = 1
    while page <= MAX_PAGES:
        params: dict[str, Any] = {"page": page}
        if mark:
            params["changed_since"] = mark
        try:
            resp = peers.call(s, ACCOUNT, "IF-AI-03", "GET", PATH, params=params, if_key=f"p{page}")
        except peers.PeerUnavailable as e:
            raise SyncFailed(f"{ACCOUNT}: {e.reason}") from None
        if not resp.ok or not isinstance(resp.body, dict):
            raise SyncFailed(f"IF-AI-03 실패(HTTP {resp.status}): "
                             f"{(resp.body or {}).get('message') if isinstance(resp.body, dict) else resp.error or ''}")
        items = resp.body.get("items") or []
        for row in items:
            if not isinstance(row, dict):
                continue
            summary.received += 1
            apply_row(s, row, summary, itops)
            try:
                t = parse_time(row.get("changed_at"), "changed_at")
            except Exception:  # noqa: BLE001
                t = None
            if t and (newest is None or t > newest):
                newest = t
        if not resp.body.get("has_more"):
            break
        page += 1
    if newest is not None:
        _set_mark(s, newest)
    return summary
