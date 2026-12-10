"""02 테스트 도우미: 프로젝트·작업 행을 직접 만들고, 상대 모듈(03~06)의 처리를 가짜로 끼운다."""

from __future__ import annotations

import sys
import types
import uuid
from datetime import date, datetime

from plant_common.codes import code

from pms.modules.pj.models import PjProject, WbTask


def project(s, no: str, **kw) -> PjProject:
    base = dict(pjt_guid=str(uuid.uuid4()), erp_pjt_no=no, pjt_name=f"시험 {no}", kind_cd=code("2003", "국내 수주", session=s),
                mgmt_status_cd=code("2002", "진행", session=s), status_cd=code("2001", "시작전", session=s),
                sec_grade_cd=code("1008", "사내", session=s), data_origin_cd=code("1009", "자사", session=s))
    base.update(kw)
    p = PjProject(**base)
    s.add(p)
    s.flush()
    return p


def task(s, pjt_seq: int, name: str | None, *, typ: str = "TASK", flag: str | None = None, proc: str | None = None, parent=None,
         plan: tuple[date, date] | None = None, disp_id: int | None = None, **kw) -> WbTask:
    t = WbTask(task_key=str(uuid.uuid4()), pjt_seq=pjt_seq, parent_seq=parent.task_seq if parent else None, sort_no=disp_id or 1,
               depth=0 if parent is None else 1, disp_id=disp_id, task_name=name, task_type_cd=code("2004", typ, session=s),
               task_flag_cd=code("2005", flag, session=s) if flag else None, proc_cd=code("2006", proc, session=s) if proc else None,
               plan_from=plan[0] if plan else None, plan_to=plan[1] if plan else None, **kw)
    s.add(t)
    s.flush()
    return t


def fake_service(monkeypatch, pkg: str, **funcs) -> None:
    """`pms.modules.{pkg}.services`를 가짜로 끼운다(상대 모듈이 아직 없어도 있어도 된다). 처리는 `funcs`."""
    root = types.ModuleType(f"pms.modules.{pkg}")
    root.__path__ = []
    svc = types.ModuleType(f"pms.modules.{pkg}.services")
    for k, v in funcs.items():
        setattr(svc, k, v)
    root.services = svc
    monkeypatch.setitem(sys.modules, root.__name__, root)
    monkeypatch.setitem(sys.modules, svc.__name__, svc)


def no_service(monkeypatch, pkg: str) -> None:
    """상대 모듈이 없는 것처럼 만든다(import가 ImportError)."""
    monkeypatch.setitem(sys.modules, f"pms.modules.{pkg}", None)
    monkeypatch.setitem(sys.modules, f"pms.modules.{pkg}.services", None)


NOW = datetime(2027, 1, 18, 9, 0)


# ---------------------------------------------------------------- 02 처리 시험용 (본문 구현 뒤)

import importlib
from decimal import Decimal

from sqlalchemy import func, select

from pms.modules.pj.models import PjTeam, PjTeamRole, WbDep, WbStage, WbTaskAssign


def patch(monkeypatch, pkg: str, **funcs) -> None:
    """실제 `pms.modules.{pkg}.services`의 처리 몇 개만 가짜로 바꾼다(`fake_service`와 달리 나머지는 그대로 둔다)."""
    mod = importlib.import_module(f"pms.modules.{pkg}.services")
    for k, v in funcs.items():
        monkeypatch.setattr(mod, k, v, raising=False)


def stage_seq_of(s, name: str) -> int:
    return s.scalar(select(WbStage.stage_seq).where(WbStage.stage_name == name))


def root(s, pjt_seq: int, name: str = "시험 프로젝트", **kw) -> WbTask:
    t = task(s, pjt_seq, name, typ="PROJECT", disp_id=1, **kw)
    t.depth, t.sort_no = 0, 1
    t.wbs_no = "0"
    return t


def mk(s, pjt_seq: int, name: str | None, parent: WbTask, *, typ: str = "TASK", frm: date | None = None, to: date | None = None,
       ms: bool = False, rate: int = 0, act: tuple[date | None, date | None] = (None, None), flag: str | None = None,
       proc: str | None = None, stage: str | None = None, days: int | None = None, **kw) -> WbTask:
    """부모 아래 행 하나. 말단이면 기간·가중치를 채운다(7.2절). `stage`는 표준 STAGE 이름(STAGE 행)."""
    days = 0 if ms else ((to - frm).days + 1 if frm and to else days)
    t = task(s, pjt_seq, name, typ=typ, flag=flag, proc=proc, parent=parent, plan=(frm, to) if frm else None,
             stage_seq=stage_seq_of(s, stage) if stage else None, is_milestone=ms, plan_days=days,
             weight_days=days if typ == "TASK" else None, done_rate=Decimal(rate), act_from=act[0], act_to=act[1], **kw)
    t.depth = (parent.depth or 0) + 1
    t.sort_no = s.scalar(select(func.count()).select_from(WbTask).where(WbTask.parent_seq == parent.task_seq))
    return t


def dep(s, pred: WbTask, succ: WbTask, lag: int = 0) -> WbDep:
    d = WbDep(pred_task_seq=pred.task_seq, succ_task_seq=succ.task_seq, pjt_seq=pred.pjt_seq, dep_type_cd=code("2007", "FS", session=s),
              lag_days=lag)
    s.add(d)
    s.flush()
    return d


def team(s, pjt_seq: int, user_seq: int, *roles: str, join_to: date | None = None, active: bool = True) -> PjTeam:
    m = PjTeam(pjt_seq=pjt_seq, user_seq=user_seq, join_from=date(2026, 1, 1), join_to=join_to, source_cd="화면", is_active=active)
    s.add(m)
    s.flush()
    for r in roles:
        s.add(PjTeamRole(team_seq=m.team_seq, role_cd=code("1010", r, session=s)))
    s.flush()
    return m


def assign(s, t: WbTask, user_seq: int, pct: int = 100, main: bool = True) -> None:
    s.add(WbTaskAssign(task_seq=t.task_seq, user_seq=user_seq, unit_pct=pct, is_main=main))
    s.flush()


def by_name(s, pjt_seq: int) -> dict[str, WbTask]:
    return {t.task_name: t for t in s.scalars(select(WbTask).where(WbTask.pjt_seq == pjt_seq)) if t.task_name}


def edit_project(s, no: str, pm_user: int, *, auto: bool = True, root_name: str = "시험 프로젝트"):
    """편집 시험용 프로젝트: PM 지정, PROJECT 행, 팀 구성(PM), 그 PM의 편집 잠금까지. `(p, root)`."""
    from pms.modules.pj import lock

    p = project(s, no, pm_user_seq=pm_user, auto_schedule_yn=auto)
    r = root(s, p.pjt_seq, root_name)
    team(s, p.pjt_seq, pm_user, "PM")
    lock.acquire_lock(s, pjt_seq=p.pjt_seq, user_seq=pm_user, session_id="W1")
    return p, r


def srow(s, name: str, ref: str | None = None, **kw) -> dict:
    return {"ref": ref or name, "parent": None, "task_type": "STAGE", "stage_seq": stage_seq_of(s, name), **kw}


def trow(ref: str, name: str, parent: str, frm=None, to=None, **kw) -> dict:
    return {"ref": ref, "parent": parent, "task_type": "TASK", "task_name": name, "plan_from": frm, "plan_to": to, **kw}


def tree_rows(s, p) -> list[dict]:
    """지금 저장된 표를 `save_tasks`가 받는 전체 행 목록으로(고쳐서 다시 보내는 시험용)."""
    from pms.modules.pj.wbs import get_wbs

    out = []
    for r in get_wbs(s, pjt_seq=p.pjt_seq)[1:]:
        row = {"task_key": r["task_key"], "parent": r["parent_key"] if r["depth"] > 1 else None, "task_type": r["task_type"]}
        if r["task_type"] == "STAGE":
            row["stage_seq"] = r["stage_seq"]
        out.append(row)
    return out
