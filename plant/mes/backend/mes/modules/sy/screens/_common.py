"""01-07~01-14 화면이 함께 쓰는 칸·도우미와 코드도움 세 종류(`auth_group`, `auth_program`, `auth_target`).

코드도움 행의 칸 이름은 화면 틀의 기본 채움 규칙을 따른다(`{종류}_seq`, `{종류}_cd`, `{종류}_nm`, 화면 정의 규격 2.5절).
화면 칸 `group_seq` + 코드도움 `auth_group` → 화면 칸 `group_seq`, `group_cd`, `group_nm`이 채워진다.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.screen import F, HelpRequest, codehelp

from ..admin_services import user_names
from ..models import SyProgram, SyUserGroup
from ..services import code_name

TRUE = ("1", "true", "y", "yes")


def truth(v: Any) -> bool:
    return v is True or str(v).strip().lower() in TRUE


def audit_cols() -> list:
    """입력 화면의 시트 끝 열: 테이블의 `updated_by`·`updated_at`을 `최종작업자`·`최종작업일시`로 회색에 보인다(5절 머리말)."""
    return [F("updated_by_nm", "최종작업자", readonly=True, width=90),
            F("updated_at", "최종작업일시", "datetime", readonly=True, width=140)]


def fill_audit(s: Session, rows: list[dict], objs: list) -> list[dict]:
    """`rows[i]`에 `objs[i]`의 최종작업자 이름과 최종작업일시를 채운다."""
    names = user_names(s, {getattr(o, "updated_by", None) for o in objs})
    for r, o in zip(rows, objs):
        r["updated_by_nm"] = names.get(getattr(o, "updated_by", None))
        r["updated_at"] = getattr(o, "updated_at", None)
    return rows


def kind_name(v: str | None) -> str | None:
    return code_name(v) if v else None


# ---------------------------------------------------------------- 코드도움


@codehelp("auth_group", columns=[("auth_group_cd", "그룹코드"), ("auth_group_nm", "그룹명")], value="auth_group_seq")
def auth_group_help(h: HelpRequest) -> list[dict]:
    """권한그룹(`sy_user_group`) — 그룹별권한등록의 조건, 데이터권한등록의 대상."""
    q = select(SyUserGroup).order_by(SyUserGroup.sort_order, SyUserGroup.group_cd)
    if h.q:
        q = q.where(SyUserGroup.group_cd.contains(h.q) | SyUserGroup.group_name.contains(h.q))
    return [{"auth_group_seq": g.group_seq, "auth_group_cd": g.group_cd, "auth_group_nm": g.group_name}
            for g in h.session.scalars(q.limit(h.limit))]


@codehelp("auth_program", columns=[("auth_program_cd", "화면ID"), ("auth_program_nm", "화면명")], value="auth_program_seq")
def auth_program_help(h: HelpRequest) -> list[dict]:
    """관리 화면(`sy_program`, POP 화면 제외) — 사용자 예외의 화면."""
    q = select(SyProgram).where(SyProgram.use_yn == True).order_by(SyProgram.program_id)  # noqa: E712
    if h.q:
        q = q.where(SyProgram.program_id.contains(h.q) | SyProgram.program_name.contains(h.q))
    out = []
    for p in h.session.scalars(q):
        if code_name(p.screen_kind, session=h.session) == "POP":
            continue
        out.append({"auth_program_seq": p.program_seq, "auth_program_cd": p.program_id, "auth_program_nm": p.program_name})
        if len(out) >= h.limit:
            break
    return out


@codehelp("auth_target", columns=[("auth_target_cd", "그룹코드·사번"), ("auth_target_nm", "그룹명·성명")],
          value="auth_target_seq")
def auth_target_help(h: HelpRequest) -> list[dict]:
    """데이터권한의 대상. 같은 행의 대상구분(`target_kind` = `group`·`worker`)이 무엇을 찾을지 정한다."""
    from ...md.models import MdWorker

    kind = h.ctx.get("target_kind")
    if kind == "worker":
        q = select(MdWorker).where(MdWorker.erp_deleted == False).order_by(MdWorker.emp_no)  # noqa: E712
        if h.q:
            q = q.where(MdWorker.emp_no.contains(h.q) | MdWorker.worker_name.contains(h.q))
        return [{"auth_target_seq": w.worker_seq, "auth_target_cd": w.emp_no, "auth_target_nm": w.worker_name}
                for w in h.session.scalars(q.limit(h.limit))]
    q = select(SyUserGroup).order_by(SyUserGroup.sort_order, SyUserGroup.group_cd)
    if h.q:
        q = q.where(SyUserGroup.group_cd.contains(h.q) | SyUserGroup.group_name.contains(h.q))
    return [{"auth_target_seq": g.group_seq, "auth_target_cd": g.group_cd, "auth_target_nm": g.group_name}
            for g in h.session.scalars(q.limit(h.limit))]
