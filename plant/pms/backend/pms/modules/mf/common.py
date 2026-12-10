"""05 제조확장의 공통 도우미: 코드 찾기, 02 작업 표 읽기(`TaskIndex`), 모듈 번호 형식, 사람 이름.

02·03·04의 테이블은 읽기만 한다. 02가 없어도 이 모듈이 import되도록 02 모델은 함수 안에서 늦게 읽는다.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name

from .models import MfModule

UNIT_HEAD = re.compile(r"^\s*\[\s*\d+\s*호기\s*\]\s*")  # 02 호기 펼침이 작업명 앞에 붙이는 `[2호기] `(7.2절 6)
DEFAULT_NO_FMT = "MOD-{nn}"


def cd(s: Session, major: str, name: str) -> str:
    return code(major, name, session=s)


def today() -> date:
    return clock.today()


def strip_unit_head(name: str | None) -> str:
    """05-01처럼 호기 줄 아래에 놓을 때는 `[2호기] ` 머리를 뗀다(7.2절 6)."""
    return UNIT_HEAD.sub("", name or "").strip()


def fmt_module_no(fmt: str, n: int) -> str:
    return (fmt or DEFAULT_NO_FMT).replace("{nn}", f"{n:02d}")


def parse_module_no(no: str) -> int:
    """`MOD-07` → 7. 끝자리 숫자를 읽는다(형식 설정이 바뀌어도 이미 붙은 번호의 순번을 잃지 않는다)."""
    m = re.search(r"(\d+)\s*$", no or "")
    return int(m.group(1)) if m else 0


def task_label(t) -> str | None:
    """작업순서 + 작업명(5.4절 `작업` 열)."""
    if t is None:
        return None
    name = t.task_name or ""
    return f"{t.disp_id} {name}".strip() if t.disp_id is not None else name or None


def user_names(s: Session, user_seqs) -> dict[int, str]:
    from ..sy.models import SyUser

    ids = {u for u in user_seqs if u}
    if not ids:
        return {}
    return {u.user_seq: u.user_name for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_(ids)))}


def project_of(s: Session, pjt_seq: int):
    from ..pj.models import PjProject

    return s.get(PjProject, pjt_seq)


def projects_by_seq(s: Session, pjt_seqs) -> dict[int, Any]:
    from ..pj.models import PjProject

    ids = {p for p in pjt_seqs if p is not None}
    if not ids:
        return {}
    return {p.pjt_seq: p for p in s.scalars(select(PjProject).where(PjProject.pjt_seq.in_(ids)))}


class TaskIndex:
    """프로젝트들의 02 작업 행을 한 번에 읽어 둔다(트리 위아래를 따라가는 계산용). 행마다 쿼리하지 않는다."""

    def __init__(self, s: Session, pjt_seqs) -> None:
        from ..pj.models import WbTask

        ids = [p for p in dict.fromkeys(pjt_seqs) if p is not None]
        self.s = s
        self.rows: list = list(s.scalars(select(WbTask).where(WbTask.pjt_seq.in_(ids)))) if ids else []
        self.by_seq = {t.task_seq: t for t in self.rows}
        self.by_key = {t.task_key: t for t in self.rows}
        self.children: dict[int, list] = {}
        for t in self.rows:
            if t.parent_seq is not None:
                self.children.setdefault(t.parent_seq, []).append(t)
        for lst in self.children.values():
            lst.sort(key=lambda x: (x.disp_id if x.disp_id is not None else 10**9, x.sort_no or 0, x.task_seq))
        mods = list(s.scalars(select(MfModule).where(MfModule.pjt_seq.in_(ids), MfModule.is_deleted.is_(False)))) if ids else []
        self.module_by_task_seq = {m.task_seq: m for m in mods}
        self.module_by_seq = {m.module_seq: m for m in mods}

    def get(self, task_key: str | None):
        return self.by_key.get(task_key) if task_key else None

    def module_of(self, task) -> MfModule | None:
        """작업에서 위로 올라가 처음 만나는 모듈 작업의 `mf_module`(7.3절 2). 그 작업 자신이 모듈이어도 그 모듈이다."""
        seen = 0
        while task is not None and seen < 12:
            m = self.module_by_task_seq.get(task.task_seq)
            if m is not None:
                return m
            task = self.by_seq.get(task.parent_seq) if task.parent_seq is not None else None
            seen += 1
        return None

    def stage_of(self, task) -> int | None:
        seen = 0
        while task is not None and seen < 12:
            if task.stage_seq is not None:
                return task.stage_seq
            task = self.by_seq.get(task.parent_seq) if task.parent_seq is not None else None
            seen += 1
        return None

    def descendants(self, task) -> list:
        """아래 모든 작업(자기 자신은 뺀다)."""
        out, stack = [], list(self.children.get(task.task_seq, []))
        while stack:
            t = stack.pop(0)
            out.append(t)
            stack = list(self.children.get(t.task_seq, [])) + stack
        return out

    def leaves_under(self, task) -> list:
        """말단 작업(하위가 없는 작업). 자기 아래만 센다(자기 자신은 뺀다)."""
        return [t for t in self.descendants(task) if t.task_seq not in self.children]

    def subtree_keys(self, task) -> list[str]:
        """자기 자신과 아래 모든 작업의 키."""
        return [task.task_key] + [t.task_key for t in self.descendants(task)]


def status_name(s: Session, status_cd: str | None, raw: str | None) -> str | None:
    """5004 코드가 있으면 그 이름, 없으면 받은 글(7.1절 "맞는 코드가 없으면 원문을 그대로 보인다")."""
    return code_name(status_cd, session=s) if status_cd else raw
